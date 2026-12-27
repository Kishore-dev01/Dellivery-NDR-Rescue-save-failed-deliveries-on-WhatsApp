"""TMS client: retries, backoff, Retry-After, pagination, idempotent writes under lost responses."""
import asyncio
import time

import pytest

from app.tms.client import RateLimiter, TMSClient, TMSNotFound, TMSUnavailable, TMSValidationError
from app.tms.fake import FakeTMS


def make_client(fake: FakeTMS, **kw) -> TMSClient:
    kw.setdefault("limiter", RateLimiter(100000, 1000))
    return TMSClient(fake.api_key, base_url="http://tms", transport=fake.transport(), backoff_base=0.001, backoff_cap=0.002, **kw)


def run(coro):
    return asyncio.run(coro)


def test_pagination_collects_every_page():
    fake = FakeTMS()
    for i in range(123):
        fake.make_ndr("CUSTOMER_NOT_REACHABLE", awb=f"AWB{i:04d}", ndr_id=f"N{i:04d}")
    ndrs = run(make_client(fake).list_ndrs(per_page=50))
    assert len(ndrs) == 123
    assert [c for c in fake.calls if c[1] == "/v1/ndr"] == [("GET", "/v1/ndr")] * 3


def test_retries_5xx_then_succeeds():
    fake = FakeTMS(fail_rate=0.6, seed=3)
    fake.make_ndr("ADDRESS_ISSUE", awb="AWB1")
    sh = run(make_client(fake, max_retries=12).get_shipment("AWB1"))
    assert sh["awb"] == "AWB1"
    assert len(fake.calls) > 1


def test_gives_up_after_max_retries():
    fake = FakeTMS(fail_rate=1.0)
    fake.make_ndr("ADDRESS_ISSUE", awb="AWB1")
    with pytest.raises(TMSUnavailable):
        run(make_client(fake, max_retries=2).get_shipment("AWB1"))
    assert len(fake.calls) == 3


def test_validation_errors_are_not_retried():
    fake = FakeTMS()
    fake.make_ndr("CUSTOMER_NOT_REACHABLE", awb="AWB1")
    c = make_client(fake)
    with pytest.raises(TMSValidationError) as e:
        run(c.reattempt("AWB1", "2026-12-27", "night", "", key="k1"))
    assert e.value.status == 422
    with pytest.raises(TMSNotFound):
        run(c.get_shipment("NOPE"))
    assert len(fake.calls) == 2


def test_lost_response_write_is_applied_exactly_once():
    """The TMS applies the write and then the response is lost; our retry must be replayed, not re-applied."""
    fake = FakeTMS(lost_response_rate=1.0)
    fake.make_ndr("CUSTOMER_NOT_REACHABLE", awb="AWB1")
    from app import clock

    d = clock.today()
    while d.weekday() == 6:
        d = d.replace(day=d.day + 1)
    r = run(make_client(fake).reattempt("AWB1", d.isoformat(), "evening", "x", key="ndr-rescue:AWB1:N1:reattempt"))
    assert r.replayed and r.attempts == 2
    assert len(fake.events("AWB1", "REATTEMPT_SCHEDULED")) == 1


def test_writes_require_an_idempotency_key():
    fake = FakeTMS()
    with pytest.raises(ValueError):
        run(make_client(fake).request("POST", "/v1/shipments/AWB1/rto", json={}))


def test_429_honours_retry_after():
    fake = FakeTMS(rate_limit_per_min=2, rate_window_s=0.6)
    fake.make_ndr("CUSTOMER_NOT_REACHABLE", awb="AWB1")
    c = make_client(fake)
    t0 = time.monotonic()

    async def burst():
        for _ in range(4):
            await c.get_shipment("AWB1")

    run(burst())
    assert c.stats["rate_limited"] >= 1
    assert time.monotonic() - t0 >= 0.5  # waited for Retry-After instead of hammering


def test_token_bucket_spaces_requests():
    lim = RateLimiter(rate_per_min=600, burst=2)  # 10/s after a burst of 2

    async def go():
        t0 = time.monotonic()
        for _ in range(4):
            await lim.acquire()
        return time.monotonic() - t0

    assert run(go()) >= 0.15
