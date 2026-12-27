"""TMS webhook receiver (ndr.created). The webhook drops events, so the poller remains the source of truth."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from .. import agent
from ..db import get_db

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


@router.post("/tms/{tenant_id}")
async def tms_webhook(tenant_id: str, request: Request):
    if not get_db().one("SELECT 1 FROM tenants WHERE id=?", (tenant_id,)):
        raise HTTPException(404, "unknown tenant")
    try:
        body = await request.json()
    except ValueError as e:
        raise HTTPException(400, "invalid JSON") from e
    ndr = body.get("data") or body.get("ndr") or body
    if not isinstance(ndr, dict) or not ndr.get("ndr_id") or not ndr.get("awb"):
        return {"ok": True, "ignored": True}
    conv = await agent.ingest_event(tenant_id, ndr, "webhook")
    return {"ok": True, "conversation_id": conv["id"] if conv else None}
