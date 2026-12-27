"""Tenants (one per TMS API key) and their TMS clients."""
from __future__ import annotations

import hashlib

import httpx

from . import clock
from .config import settings
from .db import get_db
from .tms.client import TMSClient
from .tms.fake import FakeTMS

_clients: dict[str, TMSClient] = {}
_fake: FakeTMS | None = None
_transport_override: httpx.AsyncBaseTransport | None = None


def tenant_id_for(api_key: str) -> str:
    return "t_" + hashlib.sha256(api_key.encode()).hexdigest()[:10]


def upsert_tenant(api_key: str, label: str | None = None) -> str:
    tid = tenant_id_for(api_key)
    db = get_db()
    if not db.one("SELECT id FROM tenants WHERE id=?", (tid,)):
        db.insert("tenants", {"id": tid, "api_key": api_key, "label": label or tid, "created_at": clock.iso()}, or_ignore=True)
    return tid


def api_key_for(tenant_id: str) -> str | None:
    row = get_db().one("SELECT api_key FROM tenants WHERE id=?", (tenant_id,))
    return row["api_key"] if row else None


def default_tenant() -> str | None:
    if settings.tms_api_key:
        return upsert_tenant(settings.tms_api_key, "default")
    if settings.tms_fake:
        return upsert_tenant(fake_tms().api_key, "fake")
    return None


def fake_tms() -> FakeTMS:
    global _fake
    if _fake is None:
        _fake = FakeTMS(fail_rate=0.1, lost_response_rate=0.1)
    return _fake


def set_fake_tms(fake: FakeTMS | None) -> None:
    """Tests/eval: route every TMS call to this in-process fake."""
    global _fake, _transport_override
    _fake = fake
    _transport_override = fake.transport() if fake else None
    _clients.clear()


def client_for(tenant_id: str) -> TMSClient:
    if tenant_id in _clients:
        return _clients[tenant_id]
    key = api_key_for(tenant_id)
    if not key:
        raise KeyError(f"unknown tenant {tenant_id}")
    transport = _transport_override
    if transport is None and settings.tms_fake:
        transport = fake_tms().transport()
    c = TMSClient(key, transport=transport)
    _clients[tenant_id] = c
    return c


def reset_clients() -> None:
    _clients.clear()
