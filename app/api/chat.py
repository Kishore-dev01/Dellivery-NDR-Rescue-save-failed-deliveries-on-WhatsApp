"""Customer channel: a WhatsApp-style web chat. Each conversation has a secret per-customer token."""
from __future__ import annotations

import os

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import agent
from ..brands import get_brand
from ..db import get_db

router = APIRouter(tags=["chat"])
STATIC = os.path.join(os.path.dirname(__file__), "..", "static")


class ChatMessage(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


def _auth(conv_id: str, token: str) -> dict:
    conv = agent.load(conv_id)
    if not conv or not token or token != conv["customer_token"]:
        raise HTTPException(404, "Conversation not found")
    return conv


@router.get("/chat/{conv_id}", include_in_schema=False)
async def chat_page(conv_id: str):
    return FileResponse(os.path.join(STATIC, "chat.html"))


@router.get("/api/chat/{conv_id}")
async def chat_state(conv_id: str, t: str, after: int = 0):
    conv = _auth(conv_id, t)
    msgs = get_db().all(
        "SELECT id, direction, sender, text, created_at FROM messages WHERE conversation_id=? AND id>? ORDER BY id",
        (conv_id, after),
    )
    return {
        "brand": get_brand(conv["brand"]).display_name,
        "awb": conv["awb"],
        "status": conv["status"],
        "messages": [{"id": m["id"], "from": "me" if m["direction"] == "in" else m["sender"], "text": m["text"], "at": m["created_at"]} for m in msgs],
    }


@router.post("/api/chat/{conv_id}/messages")
async def chat_send(conv_id: str, t: str, body: ChatMessage):
    _auth(conv_id, t)
    replies = await agent.handle_customer_message(conv_id, body.text)
    return {"messages": [{"text": r} for r in replies]}
