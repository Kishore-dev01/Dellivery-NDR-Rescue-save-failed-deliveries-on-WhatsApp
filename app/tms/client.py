"""Hardened client for the Dellivery TMS.

* token-bucket rate limiter per API key (TMS allows 30 req/min/key; we stay under it)
* retries with exponential backoff + jitter on 5xx, timeouts and connection errors
* honours 429 Retry-After
* pagination helper for the NDR feed
* every write carries an Idempotency-Key; writes are only retried with that key, so a retry after a
  lost response is replayed by the TMS instead of double-booking
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator, Callable

import httpx

from ..config import settings

log = logging.getLogger("tms")


class TMSError(Exception):
    def __init__(self, message: str, status: int | None = None, code: str | None = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.body = body


class TMSValidationError(TMSError):
    """4xx (other than 429): the request itself is wrong; retrying will not help."""


class TMSNotFound(TMSValidationError):
    pass


class TMSUnavailable(TMSError):
    """Retries exhausted on 5xx / 429 / network errors. Safe to retry later with the same idempotency key."""


class RateLimiter:
    """Async token bucket. `rate_per_min` tokens refill continuously; at most `burst` stored."""

    def __init__(self, rate_per_min: float, burst: int, monotonic: Callable[[], float] = time.monotonic):
        self.rate = rate_per_min / 60.0
        self.capacity = max(1, burst)
        self.tokens = float(self.capacity)
        self.monotonic = monotonic
        self.updated = monotonic()
        self.blocked_until = 0.0
        self._lock: asyncio.Lock | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._loop is not loop:
            self._lock, self._loop = asyncio.Lock(), loop
        return self._lock

    def _refill(self) -> None:
        now = self.monotonic()
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
        self.updated = now

    async def acquire(self) -> float:
        """Wait for a token. Returns seconds waited."""
        waited = 0.0
        async with self._get_lock():
            while True:
                now = self.monotonic()
                if now < self.blocked_until:
                    delay = self.blocked_until - now
                else:
                    self._refill()
                    if self.tokens >= 1:
                        self.tokens -= 1
                        return waited
                    delay = (1 - self.tokens) / self.rate
                waited += delay
                await asyncio.sleep(delay)

    def penalise(self, retry_after: float) -> None:
        """Server said 429: stop everyone using this key until Retry-After passes."""
        self.blocked_until = max(self.blocked_until, self.monotonic() + retry_after)
        self.tokens = 0


_limiters: dict[str, RateLimiter] = {}


def limiter_for(api_key: str) -> RateLimiter:
    if api_key not in _limiters:
        _limiters[api_key] = RateLimiter(settings.tms_rate_per_min, settings.tms_burst)
    return _limiters[api_key]


@dataclass
class TMSResponse:
    status: int
    data: Any
    attempts: int
    replayed: bool = False


class TMSClient:
    def __init__(
        self,
        api_key: str,
        base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        max_retries: int | None = None,
        backoff_base: float | None = None,
        backoff_cap: float | None = None,
        limiter: RateLimiter | None = None,
        sleep: Callable[[float], Any] = asyncio.sleep,
    ):
        self.api_key = api_key
        self.base_url = (base_url or settings.tms_base_url).rstrip("/")
        self.max_retries = settings.tms_max_retries if max_retries is None else max_retries
        self.backoff_base = settings.tms_backoff_base if backoff_base is None else backoff_base
        self.backoff_cap = settings.tms_backoff_cap if backoff_cap is None else backoff_cap
        self.limiter = limiter or limiter_for(api_key)
        self._sleep = sleep
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            transport=transport,
            timeout=httpx.Timeout(settings.tms_timeout, connect=5.0),
            headers={"Authorization": f"Bearer {api_key}", "User-Agent": "dellivery-ndr-rescue/1.0"},
        )
        self._pincode_cache: dict[str, tuple[float, dict]] = {}
        self.stats = {"requests": 0, "retries": 0, "rate_limited": 0, "server_errors": 0}

    async def aclose(self) -> None:
        await self._client.aclose()

    def _backoff(self, attempt: int) -> float:
        exp = min(self.backoff_cap, self.backoff_base * (2 ** attempt))
        return exp / 2 + random.uniform(0, exp / 2)

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json: Any = None,
        idempotency_key: str | None = None,
    ) -> TMSResponse:
        is_write = method.upper() != "GET"
        if is_write and not idempotency_key:
            raise ValueError("TMS writes must carry an Idempotency-Key")
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        last_err: TMSError | None = None
        for attempt in range(self.max_retries + 1):
            await self.limiter.acquire()
            self.stats["requests"] += 1
            try:
                resp = await self._client.request(method, path, params=params, json=json, headers=headers)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                # A timed-out write may have been applied: retrying with the same key is safe.
                last_err = TMSUnavailable(f"network error: {type(e).__name__}")
                log.warning("TMS %s %s network error (attempt %d): %s", method, path, attempt + 1, type(e).__name__)
            else:
                if resp.status_code < 400:
                    data = resp.json() if resp.content else None
                    return TMSResponse(
                        resp.status_code, data, attempt + 1, resp.headers.get("idempotent-replay") == "true"
                    )
                body = _safe_json(resp)
                code = (body or {}).get("error", {}).get("code") if isinstance(body, dict) else None
                msg = (body or {}).get("error", {}).get("message") if isinstance(body, dict) else resp.text[:200]
                if resp.status_code == 429:
                    self.stats["rate_limited"] += 1
                    retry_after = _retry_after(resp)
                    self.limiter.penalise(retry_after)
                    last_err = TMSUnavailable("rate limited", 429, code, body)
                    log.info("TMS 429 on %s %s, backing off %.1fs", method, path, retry_after)
                    if attempt < self.max_retries:
                        self.stats["retries"] += 1
                        continue  # limiter enforces the wait
                    break
                if resp.status_code >= 500:
                    self.stats["server_errors"] += 1
                    last_err = TMSUnavailable(msg or "server error", resp.status_code, code, body)
                    log.warning("TMS %s %s -> %d (attempt %d)", method, path, resp.status_code, attempt + 1)
                elif resp.status_code == 404:
                    raise TMSNotFound(msg or "not found", 404, code, body)
                else:
                    raise TMSValidationError(msg or "bad request", resp.status_code, code, body)
            if attempt < self.max_retries:
                self.stats["retries"] += 1
                await self._sleep(self._backoff(attempt))
        assert last_err is not None
        raise last_err

    # --- reads -------------------------------------------------------------
    async def iter_ndr_pages(self, status: str = "open", per_page: int = 50, max_pages: int | None = None) -> AsyncIterator[list[dict]]:
        page: int | None = 1
        n = 0
        while page:
            r = await self.request("GET", "/v1/ndr", params={"status": status, "page": page, "per_page": per_page})
            yield r.data.get("data", [])
            n += 1
            page = r.data.get("next_page")
            if max_pages and n >= max_pages:
                break

    async def list_ndrs(self, status: str = "open", per_page: int = 50, max_pages: int | None = None) -> list[dict]:
        out: list[dict] = []
        seen: set[str] = set()
        async for page in self.iter_ndr_pages(status, per_page, max_pages):
            for ndr in page:
                if ndr["ndr_id"] not in seen:  # pages can shift while we read; dedupe
                    seen.add(ndr["ndr_id"])
                    out.append(ndr)
        return out

    async def get_ndr_by_awb(self, awb: str) -> dict | None:
        r = await self.request("GET", "/v1/ndr", params={"awb": awb})
        items = (r.data or {}).get("data", [])
        return items[-1] if items else None

    async def get_shipment(self, awb: str) -> dict:
        return (await self.request("GET", f"/v1/shipments/{awb}")).data

    async def check_pincode(self, pincode: str) -> dict:
        hit = self._pincode_cache.get(pincode)
        if hit and time.monotonic() - hit[0] < 86400:
            return hit[1]
        data = (await self.request("GET", f"/v1/pincodes/{pincode}")).data
        self._pincode_cache[pincode] = (time.monotonic(), data)
        return data

    # --- writes ------------------------------------------------------------
    async def reattempt(self, awb: str, date: str, slot: str, note: str, key: str) -> TMSResponse:
        return await self.request("POST", f"/v1/shipments/{awb}/reattempt", json={"date": date, "slot": slot, "note": note}, idempotency_key=key)

    async def update_address(self, awb: str, address: dict, key: str) -> TMSResponse:
        return await self.request("POST", f"/v1/shipments/{awb}/address", json=address, idempotency_key=key)

    async def switch_to_prepaid(self, awb: str, key: str) -> TMSResponse:
        return await self.request("POST", f"/v1/shipments/{awb}/payment-mode", json={"mode": "prepaid"}, idempotency_key=key)

    async def confirm_rto(self, awb: str, reason: str, key: str) -> TMSResponse:
        return await self.request("POST", f"/v1/shipments/{awb}/rto", json={"reason": reason}, idempotency_key=key)

    async def opt_out(self, awb: str, key: str) -> TMSResponse:
        return await self.request("POST", f"/v1/shipments/{awb}/opt-out", json={}, idempotency_key=key)

    async def register_webhook(self, url: str, key: str) -> TMSResponse:
        return await self.request("POST", "/v1/webhooks", json={"url": url}, idempotency_key=key)

    async def create_sandbox_ndr(self, reason_code: str, language: str | None, customer_name: str, key: str) -> dict:
        body = {"reason_code": reason_code, "language": language, "customer_name": customer_name}
        return (await self.request("POST", "/v1/sandbox/ndr", json=body, idempotency_key=key)).data


def _safe_json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except Exception:
        return None


def _retry_after(resp: httpx.Response) -> float:
    try:
        return max(0.5, float(resp.headers.get("Retry-After", "2")))
    except ValueError:
        return 2.0


async def create_tenant(name: str, base_url: str | None = None, transport: httpx.AsyncBaseTransport | None = None) -> dict:
    """Create a sandbox tenant (API key). Unauthenticated endpoint; retried on 5xx."""
    async with httpx.AsyncClient(base_url=(base_url or settings.tms_base_url), transport=transport, timeout=15) as c:
        for attempt in range(5):
            r = await c.post("/v1/sandbox/tenants", json={"name": name})
            if r.status_code < 400:
                return r.json()
            if r.status_code < 500 and r.status_code != 429:
                raise TMSValidationError(r.text, r.status_code)
            await asyncio.sleep(0.5 * 2 ** attempt)
    raise TMSUnavailable("could not create tenant")
