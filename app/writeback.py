"""Idempotent TMS write-back with a local ledger.

Every outcome maps to exactly one TMS write whose Idempotency-Key is derived from (AWB, NDR id, action).
The same key is reused for every retry, by the in-request retry loop and by the background retrier, so a
write whose response was lost is replayed by the TMS instead of being applied twice. The TMS scopes keys
per tenant (not per AWB), so the AWB is part of the key.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from . import clock
from .db import get_db
from .services import client_for
from .tms.client import TMSUnavailable, TMSValidationError

log = logging.getLogger("writeback")

ACTIONS = {"reattempt", "address_update", "prepaid", "rto", "opt_out"}


def idempotency_key(awb: str, ndr_id: str, action: str) -> str:
    return f"ndr-rescue:{awb}:{ndr_id}:{action}"


@dataclass
class WriteResult:
    ok: bool
    data: Any = None
    pending: bool = False
    error_code: str | None = None
    error: str | None = None
    replayed: bool = False


async def _call(tenant_id: str, awb: str, action: str, payload: dict, key: str):
    c = client_for(tenant_id)
    if action == "reattempt":
        return await c.reattempt(awb, payload["date"], payload["slot"], payload.get("note", ""), key)
    if action == "address_update":
        body = {k: payload.get(k) for k in ("line1", "landmark", "city", "pincode")}
        return await c.update_address(awb, body, key)
    if action == "prepaid":
        return await c.switch_to_prepaid(awb, key)
    if action == "rto":
        return await c.confirm_rto(awb, payload.get("reason", "Customer declined delivery"), key)
    if action == "opt_out":
        return await c.opt_out(awb, key)
    raise ValueError(action)


def existing(tenant_id: str, awb: str, ndr_id: str, action: str) -> dict | None:
    return get_db().one("SELECT * FROM tms_writes WHERE idempotency_key=? AND tenant_id=?", (idempotency_key(awb, ndr_id, action), tenant_id))


async def execute(tenant_id: str, awb: str, ndr_id: str, action: str, payload: dict, conversation_id: str | None = None) -> WriteResult:
    assert action in ACTIONS
    db = get_db()
    key = idempotency_key(awb, ndr_id, action)
    row = db.one("SELECT * FROM tms_writes WHERE idempotency_key=? AND tenant_id=?", (key, tenant_id))
    if row and row["status"] == "succeeded":
        return WriteResult(True, json.loads(row["response"] or "null"), replayed=True)
    now = clock.iso()
    if row:
        # a retry of a pending/failed write keeps the original payload: same key must mean same body
        payload = json.loads(row["request"])
    else:
        db.insert("tms_writes", {
            "idempotency_key": key, "tenant_id": tenant_id, "awb": awb, "conversation_id": conversation_id,
            "action": action, "request": json.dumps(payload, ensure_ascii=False), "status": "pending",
            "attempts": 0, "created_at": now, "updated_at": now,
        })
    db.add_event(tenant_id, awb, "TMS_WRITE_REQUESTED", {"action": action, "payload": _redact(action, payload), "idempotency_key": key}, conversation_id)
    attempts_before = (row or {}).get("attempts", 0)
    try:
        resp = await _call(tenant_id, awb, action, payload, key)
    except TMSValidationError as e:
        db.execute("UPDATE tms_writes SET status='rejected', attempts=?, error=?, updated_at=? WHERE idempotency_key=?",
                   (attempts_before + 1, f"{e.code}: {e}", clock.iso(), key))
        # a rejected request may be corrected and resubmitted with the same key
        db.execute("DELETE FROM tms_writes WHERE idempotency_key=? AND status='rejected'", (key,))
        db.add_event(tenant_id, awb, "TMS_WRITE_REJECTED", {"action": action, "code": e.code, "message": str(e)}, conversation_id)
        return WriteResult(False, error_code=e.code, error=str(e))
    except TMSUnavailable as e:
        db.execute("UPDATE tms_writes SET status='pending', attempts=attempts+1, error=?, updated_at=? WHERE idempotency_key=?",
                   (str(e), clock.iso(), key))
        db.add_event(tenant_id, awb, "TMS_WRITE_DEFERRED", {"action": action, "error": str(e), "will_retry": True}, conversation_id)
        return WriteResult(False, pending=True, error_code="UNAVAILABLE", error=str(e))
    db.execute("UPDATE tms_writes SET status='succeeded', attempts=?, response=?, error=NULL, updated_at=? WHERE idempotency_key=?",
               (attempts_before + resp.attempts, json.dumps(resp.data, ensure_ascii=False), clock.iso(), key))
    db.add_event(tenant_id, awb, "TMS_WRITE_SUCCEEDED", {
        "action": action, "attempts": resp.attempts, "idempotent_replay": resp.replayed,
        "status": (resp.data or {}).get("status"), "next_attempt": (resp.data or {}).get("next_attempt"),
    }, conversation_id)
    return WriteResult(True, resp.data, replayed=resp.replayed)


def pending_writes(limit: int = 50, min_idle_s: int = 30) -> list[dict]:
    cutoff = clock.iso(clock.now() - timedelta(seconds=min_idle_s))
    return get_db().all("SELECT * FROM tms_writes WHERE status='pending' AND updated_at <= ? ORDER BY updated_at LIMIT ?", (cutoff, limit))


def _redact(action: str, payload: dict) -> dict:
    if action == "address_update":
        return {"pincode": payload.get("pincode"), "has_landmark": bool(payload.get("landmark"))}
    return payload
