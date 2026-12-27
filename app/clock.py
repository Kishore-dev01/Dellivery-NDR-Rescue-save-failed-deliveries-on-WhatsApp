"""Single source of time so tests and the eval harness can pin 'now'. All business dates are IST."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

_frozen: datetime | None = None


def now() -> datetime:
    return _frozen if _frozen is not None else datetime.now(IST)


def today() -> date:
    return now().astimezone(IST).date()


def iso(dt: datetime | None = None) -> str:
    return (dt or now()).astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def freeze(dt: datetime | None) -> None:
    """Pin the clock (tests/eval). Pass None to unfreeze."""
    global _frozen
    _frozen = dt


def advance(seconds: float) -> None:
    global _frozen
    base = _frozen or datetime.now(IST)
    _frozen = base + timedelta(seconds=seconds)
