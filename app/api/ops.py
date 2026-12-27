"""NDR desk (ops console) API: live list, conversation view, human takeover, manual actions, metrics."""
from __future__ import annotations

import json
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from .. import agent, clock, metrics
from ..brands import all_brands
from ..config import settings
from ..db import get_db
from ..pii import mask_phone
from ..safety import find_promises
from ..services import client_for, default_tenant, upsert_tenant
from ..tms.client import TMSError, create_tenant

router = APIRouter(prefix="/api/ops", tags=["ops"])


def require_ops(x_ops_token: str | None = Header(default=None), token: str | None = Query(default=None)) -> None:
    if settings.ops_token and not secrets.compare_digest((x_ops_token or token or ""), settings.ops_token):
        raise HTTPException(401, "Ops token required")


Ops = [Depends(require_ops)]


@router.get("/config", dependencies=Ops)
async def config():
    return {
        "default_tenant": default_tenant(),
        "eval_hooks": settings.eval_hooks_enabled,
        "llm_enabled": settings.llm_enabled,
        "llm_model": settings.llm_model if settings.llm_enabled else None,
        "tms_fake": settings.tms_fake,
        "poll_enabled": settings.poll_enabled,
        "reminder_after_s": settings.reminder_after_s,
        "handoff_after_s": settings.handoff_after_s,
        "opt_out_scope": settings.opt_out_scope,
        "now_ist": clock.now().isoformat(timespec="seconds"),
    }


@router.get("/tenants", dependencies=Ops)
async def tenants():
    rows = get_db().all(
        "SELECT t.id, t.label, t.created_at, COUNT(c.id) AS conversations FROM tenants t "
        "LEFT JOIN conversations c ON c.tenant_id=t.id GROUP BY t.id ORDER BY t.created_at DESC"
    )
    return rows


class TenantBody(BaseModel):
    api_key: str | None = None
    label: str | None = None


@router.post("/tenants", dependencies=Ops)
async def add_tenant(body: TenantBody):
    key = body.api_key
    if not key:
        created = await create_tenant(body.label or "ndr-rescue-console")
        key = created["api_key"]
    tid = upsert_tenant(key, body.label or "console")
    return {"tenant_id": tid}


def _row(c: dict, last: dict | None) -> dict:
    return {
        "id": c["id"], "tenant_id": c["tenant_id"], "awb": c["awb"], "brand": c["brand"], "reason_code": c["reason_code"],
        "language": c["language"], "status": c["status"], "mode": c["mode"], "stage": c["stage"],
        "outcome": json.loads(c["outcome"]) if c["outcome"] else None, "needs_attention": bool(c["needs_attention"]),
        "assignee": c["assignee"], "reminders": c["reminders"], "created_at": c["created_at"], "updated_at": c["updated_at"],
        "resolved_at": c["resolved_at"], "close_reason": c["close_reason"],
        "last_message": (last or {}).get("text", "")[:140], "last_sender": (last or {}).get("sender"),
    }


@router.get("/conversations", dependencies=Ops)
async def list_conversations(
    status: str | None = None, reason: str | None = None, brand: str | None = None, language: str | None = None,
    mode: str | None = None, tenant: str | None = None, q: str | None = None, attention: bool | None = None,
    limit: int = Query(100, le=500), offset: int = 0,
):
    where, params = ["1=1"], []
    for col, val in (("status", status), ("reason_code", reason), ("brand", brand), ("language", language), ("mode", mode), ("tenant_id", tenant)):
        if val:
            where.append(f"{col}=?")
            params.append(val)
    if attention:
        where.append("needs_attention=1")
    if q:
        where.append("(awb LIKE ? OR id LIKE ?)")
        params += [f"%{q}%", f"%{q}%"]
    db = get_db()
    total = db.one(f"SELECT COUNT(*) n FROM conversations WHERE {' AND '.join(where)}", params)["n"]
    rows = db.all(f"SELECT * FROM conversations WHERE {' AND '.join(where)} ORDER BY needs_attention DESC, updated_at DESC LIMIT ? OFFSET ?", [*params, limit, offset])
    out = []
    for c in rows:
        last = db.one("SELECT text, sender FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT 1", (c["id"],))
        out.append(_row(c, last))
    return {"total": total, "items": out}


@router.get("/conversations/{conv_id}", dependencies=Ops)
async def conversation(conv_id: str):
    conv = agent.load(conv_id)
    if not conv:
        raise HTTPException(404, "not found")
    db = get_db()
    ndr = agent.ndr_of(conv)
    cust = dict(ndr.get("customer") or {})
    cust["phone"] = mask_phone(cust.get("phone"))
    msgs = db.all("SELECT id, direction, sender, text, language, meta, created_at FROM messages WHERE conversation_id=? ORDER BY id", (conv_id,))
    events = db.all("SELECT type, detail, conversation_id, created_at FROM events WHERE tenant_id=? AND awb=? ORDER BY id", (conv["tenant_id"], conv["awb"]))
    writes = db.all("SELECT idempotency_key, action, status, attempts, error, created_at, updated_at FROM tms_writes WHERE tenant_id=? AND awb=?", (conv["tenant_id"], conv["awb"]))
    others = db.all("SELECT id, status, created_at FROM conversations WHERE tenant_id=? AND awb=? AND id<>? ORDER BY created_at", (conv["tenant_id"], conv["awb"], conv_id))
    return {
        "conversation": {**_row(db.one("SELECT * FROM conversations WHERE id=?", (conv_id,)), None), "draft": conv["draft"],
                         "customer_chat_url": f"/chat/{conv_id}?t={conv['customer_token']}"},
        "ndr": {**{k: v for k, v in ndr.items() if k != "customer"}, "customer": cust},
        "messages": [{**m, "meta": json.loads(m["meta"]) if m["meta"] else None} for m in msgs],
        "timeline": [{**e, "detail": json.loads(e["detail"]) if e["detail"] else None} for e in events],
        "tms_writes": writes,
        "other_conversations": others,
    }


@router.get("/conversations/{conv_id}/tms", dependencies=Ops)
async def tms_shipment(conv_id: str):
    conv = agent.load(conv_id)
    if not conv:
        raise HTTPException(404, "not found")
    try:
        return await client_for(conv["tenant_id"]).get_shipment(conv["awb"])
    except TMSError as e:
        raise HTTPException(502, f"TMS: {e}") from e


class TakeoverBody(BaseModel):
    agent: str = Field("ops", max_length=60)


@router.post("/conversations/{conv_id}/takeover", dependencies=Ops)
async def takeover(conv_id: str, body: TakeoverBody):
    conv = agent.load(conv_id)
    if not conv:
        raise HTTPException(404, "not found")
    agent.save(conv, mode="human", assignee=body.agent, needs_attention=0)
    agent.event(conv, "HUMAN_TAKEOVER", {"agent": body.agent})
    return {"ok": True}


@router.post("/conversations/{conv_id}/release", dependencies=Ops)
async def release(conv_id: str, body: TakeoverBody):
    conv = agent.load(conv_id)
    if not conv:
        raise HTTPException(404, "not found")
    fields = {"mode": "bot"}
    if conv["status"] == "needs_ops":
        fields["status"] = "in_progress"
    agent.save(conv, **fields)
    agent.event(conv, "RETURNED_TO_BOT", {"agent": body.agent})
    return {"ok": True}


class AgentMessage(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    agent: str = "ops"
    force: bool = False


@router.post("/conversations/{conv_id}/messages", dependencies=Ops)
async def agent_message(conv_id: str, body: AgentMessage):
    conv = agent.load(conv_id)
    if not conv:
        raise HTTPException(404, "not found")
    if conv["status"] == "opted_out":
        raise HTTPException(409, "Customer opted out (STOP). Messaging is blocked.")
    hits = find_promises(body.text)
    if hits and not body.force:
        raise HTTPException(422, f"Brands forbid promises. Remove: {', '.join(hits)} (or resend with force=true if approved).")
    if conv["mode"] != "human":
        agent.save(conv, mode="human", assignee=body.agent)
        agent.event(conv, "HUMAN_TAKEOVER", {"agent": body.agent, "implicit": True})
    agent.say(conv, body.text, sender="agent", meta={"agent": body.agent, "forced": bool(hits)})
    agent.save(conv, needs_attention=0)
    return {"ok": True}


class ActionBody(BaseModel):
    action: Literal["reattempt", "address_update", "prepaid", "rto", "opt_out"]
    date: str | None = None
    slot: Literal["morning", "afternoon", "evening"] | None = None
    line1: str | None = None
    landmark: str | None = None
    pincode: str | None = None
    reason: str | None = None
    agent: str = "ops"


@router.post("/conversations/{conv_id}/actions", dependencies=Ops)
async def action(conv_id: str, body: ActionBody):
    if not agent.load(conv_id):
        raise HTTPException(404, "not found")
    fields = {k: v for k, v in body.model_dump().items() if k not in ("action", "agent") and v is not None}
    if body.action == "reattempt" and not (body.date and body.slot):
        raise HTTPException(422, "date and slot required")
    if body.action == "address_update" and not (body.line1 and body.pincode):
        raise HTTPException(422, "line1 and pincode required")
    return await agent.ops_action(conv_id, body.action, fields, body.agent)


class CloseBody(BaseModel):
    reason: str = "closed_by_ops"
    agent: str = "ops"


@router.post("/conversations/{conv_id}/close", dependencies=Ops)
async def close(conv_id: str, body: CloseBody):
    conv = agent.load(conv_id)
    if not conv:
        raise HTTPException(404, "not found")
    agent.save(conv, status="closed", close_reason=body.reason, needs_attention=0)
    agent.event(conv, "CLOSED_BY_OPS", {"agent": body.agent, "reason": body.reason})
    return {"ok": True}


@router.get("/metrics", dependencies=Ops)
async def get_metrics(tenant: str | None = None):
    return metrics.compute(tenant)


@router.get("/brands", dependencies=Ops)
async def brands():
    return all_brands()


class SimulateBody(BaseModel):
    awb: str | None = None
    reason_code: Literal["CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "FUTURE_DELIVERY_REQUESTED", "CUSTOMER_REFUSED", "COD_NOT_READY"] | None = None
    language: Literal["en", "hi", "ta"] | None = None
    customer_name: str = "Demo Customer"
    tenant: str | None = None


@router.post("/simulate", dependencies=Ops)
async def simulate(body: SimulateBody):
    """Start a conversation for an existing AWB, or create a fresh sandbox NDR and contact it."""
    tid = body.tenant or default_tenant()
    if not tid:
        raise HTTPException(400, "No TMS tenant configured. Add one in the console (Connect TMS) or set TMS_API_KEY.")
    c = client_for(tid)
    try:
        if body.awb:
            ndr = await c.get_ndr_by_awb(body.awb)
            if not ndr:
                raise HTTPException(404, "AWB not found in TMS")
        else:
            ndr = await c.create_sandbox_ndr(body.reason_code or "CUSTOMER_NOT_REACHABLE", body.language, body.customer_name, key=f"sim-{secrets.token_hex(6)}")
    except TMSError as e:
        raise HTTPException(502, f"TMS: {e}") from e
    conv = await agent.start_conversation(tid, ndr, source="console", force_new=True)
    return {"conversation_id": conv["id"], "awb": conv["awb"], "customer_chat_url": f"/chat/{conv['id']}?t={conv['customer_token']}"}


@router.post("/poll", dependencies=Ops)
async def poll_now(tenant: str | None = None, max_pages: int = Query(2, le=40)):
    tid = tenant or default_tenant()
    if not tid:
        raise HTTPException(400, "No TMS tenant configured")
    try:
        return await agent.ingest_once(tid, max_pages=max_pages)
    except TMSError as e:
        raise HTTPException(502, f"TMS: {e}") from e


@router.post("/scheduler/run", dependencies=Ops)
async def run_scheduler(force: bool = False, conversation_id: str | None = None):
    """Run reminders/hand-offs now. force=true (only with a conversation_id) skips the timers to demo the no-reply path."""
    if force and not conversation_id:
        raise HTTPException(422, "force requires conversation_id: we never blast reminders")
    return await agent.run_scheduler_once(force=force, only=conversation_id)
