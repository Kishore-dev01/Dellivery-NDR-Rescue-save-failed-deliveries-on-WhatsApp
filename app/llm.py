"""Optional LLM fallback for intent classification.

* Only called when the deterministic parser finds nothing actionable.
* Only ever receives PII-masked text (names, phones, house numbers, pincodes, long numbers removed).
* Only returns a JSON classification; it never writes customer-facing text.
* Works with any OpenAI-compatible chat-completions endpoint (OpenAI, Groq, OpenRouter, Gemini's OpenAI API...).
"""
from __future__ import annotations

import json
import logging

import httpx

from . import clock
from .config import settings
from .db import get_db

log = logging.getLogger("llm")

INTENTS = ["reschedule", "address", "prepaid", "refuse", "discount_or_refund", "abuse", "opt_out", "human",
           "confirm_yes", "confirm_no", "off_topic", "unclear"]

SYSTEM = (
    "You classify one customer chat message about a failed parcel delivery in India. Messages may be English, "
    "Hinglish (Hindi in Roman script), Hindi or Tamil. Personal data has been replaced with placeholders like [NAME], "
    "[NUM], [HOUSE]. Reply with JSON only: {\"intent\": one of " + json.dumps(INTENTS) + ", "
    "\"day_offset\": integer 0-6 or null (0=today, 1=tomorrow, 2=day after tomorrow), "
    "\"weekday\": 0-6 or null (0=Monday), \"slot\": \"morning\"|\"afternoon\"|\"evening\"|null}. "
    "reschedule = customer wants delivery again / gives a time. refuse = does not want the order / never ordered / return it. "
    "prepaid = wants to pay online / UPI / link. discount_or_refund = asks for discount, refund, cashback or free delivery. "
    "opt_out = asks to stop messages. abuse = insults or angry harassment. human = wants a person / call. "
    "confirm_yes / confirm_no = answers yes/no to a confirmation question. off_topic = unrelated to the delivery."
)

GENERAL_SYSTEM = (
    "You are a concise customer-support assistant for a failed parcel delivery in India. "
    "Answer the customer's simple general question in the same language and script when possible, in at most two short sentences. "
    "Do not claim to be a human, do not make delivery, refund, discount, payment or timing promises, and do not ask for personal data. "
    "After answering, briefly say you can help with the delivery and ask for a delivery day and time. Reply with plain text only."
)


async def classify(masked_text: str, context: dict, conversation_id: str | None = None) -> dict | None:
    if not settings.llm_enabled:
        return None
    user = json.dumps({"failure_reason": context.get("reason"), "waiting_for": context.get("stage"), "message": masked_text}, ensure_ascii=False)
    body = {
        "model": settings.llm_model,
        "temperature": 0,
        "max_tokens": 80,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
    }
    try:
        async with httpx.AsyncClient(timeout=8.0) as c:
            r = await c.post(
                f"{settings.llm_base_url}/chat/completions",
                headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                json=body,
            )
        r.raise_for_status()
        data = r.json()
        usage = data.get("usage") or {}
        _record_usage(conversation_id, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        content = data["choices"][0]["message"]["content"]
        out = json.loads(content)
        if out.get("intent") not in INTENTS:
            return None
        return out
    except Exception as e:  # never let the fallback break a conversation
        log.warning("LLM classify failed: %s", type(e).__name__)
        return None


async def answer_general(masked_text: str, context: dict, conversation_id: str | None = None) -> str | None:
    if not settings.llm_enabled:
        return None
    user = json.dumps({"failure_reason": context.get("reason"), "message": masked_text}, ensure_ascii=False)
    body = {
        "model": settings.llm_model,
        "temperature": 0.2,
        "max_tokens": 120,
        "messages": [{"role": "system", "content": GENERAL_SYSTEM}, {"role": "user", "content": user}],
    }
    try:
        async with httpx.AsyncClient(timeout=8.0) as c:
            r = await c.post(
                f"{settings.llm_base_url}/chat/completions",
                headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                json=body,
            )
        r.raise_for_status()
        data = r.json()
        usage = data.get("usage") or {}
        _record_usage(conversation_id, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        content = data["choices"][0]["message"]["content"]
        return content.strip()[:500] or None
    except Exception as e:  # never let the fallback break a conversation
        log.warning("LLM general reply failed: %s", type(e).__name__)
        return None


def _record_usage(conversation_id: str | None, tin: int, tout: int) -> None:
    usd = tin / 1e6 * settings.llm_usd_per_m_input + tout / 1e6 * settings.llm_usd_per_m_output
    get_db().insert("llm_usage", {
        "conversation_id": conversation_id, "model": settings.llm_model, "input_tokens": tin,
        "output_tokens": tout, "cost_inr": usd * settings.usd_inr, "created_at": clock.iso(),
    })
