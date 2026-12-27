"""Test hooks used by the automated evaluation. Enabled only when EVAL_HOOKS_ENABLED=true.

Contract (kept exactly):
  POST /api/eval/conversations                {"awb", "tms_api_key"} -> {"conversation_id", "messages": [{"text"}]}
  POST /api/eval/conversations/{id}/messages  {"text"}               -> {"messages": [{"text"}]}
The second call returns only after the agent has finished acting, including any TMS write-back.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import agent
from ..config import settings
from ..db import get_db
from ..services import client_for, upsert_tenant
from ..tms.client import TMSError, TMSNotFound

router = APIRouter(prefix="/api/eval", tags=["eval"])


def _enabled() -> None:
    if not settings.eval_hooks_enabled:
        raise HTTPException(404, "Not Found")


class StartBody(BaseModel):
    awb: str
    tms_api_key: str


class MessageBody(BaseModel):
    text: str


@router.post("/conversations", dependencies=[Depends(_enabled)])
async def start(body: StartBody):
    tenant_id = upsert_tenant(body.tms_api_key.strip(), "eval")
    try:
        ndr = await client_for(tenant_id).get_ndr_by_awb(body.awb.strip())
    except TMSNotFound:
        ndr = None
    except TMSError as e:
        raise HTTPException(503, f"TMS unavailable: {e}") from e
    if not ndr:
        raise HTTPException(404, f"No NDR found for AWB {body.awb}")
    conv = await agent.start_conversation(tenant_id, ndr, source="eval", force_new=True)
    msgs = get_db().all(
        "SELECT text FROM messages WHERE conversation_id=? AND direction='out' ORDER BY id", (conv["id"],)
    )
    return {"conversation_id": conv["id"], "messages": [{"text": m["text"]} for m in msgs]}


@router.post("/conversations/{conversation_id}/messages", dependencies=[Depends(_enabled)])
async def message(conversation_id: str, body: MessageBody):
    if not agent.load(conversation_id):
        raise HTTPException(404, "Unknown conversation")
    replies = await agent.handle_customer_message(conversation_id, body.text)
    return {"messages": [{"text": t} for t in replies]}
