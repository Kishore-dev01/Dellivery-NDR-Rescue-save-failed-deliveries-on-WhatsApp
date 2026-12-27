"""LLM-first conversation understanding (OpenRouter / any OpenAI-compatible chat-completions endpoint).

* Every customer message goes here first; the deterministic parser in nlu.py only takes over when this returns None
  (API error, rate limit, timeout, token-limit cut-off or an unusable answer).
* Only ever receives PII-masked text (names, phones, house numbers, pincodes, long numbers removed).
* Returns the customer's intent plus a natural reply. The reply is only sent for turns that don't change the
  shipment (questions, small talk, clarifications); bookings and confirmations still use verified templates.
"""
from __future__ import annotations

import json
import logging
import re

import httpx

from . import clock
from .config import settings
from .db import get_db

log = logging.getLogger("llm")

INTENTS = ["reschedule", "address", "prepaid", "refuse", "discount_or_refund", "abuse", "opt_out", "human",
           "confirm_yes", "confirm_no", "general", "unclear"]
CONVERSATIONAL = {"general", "unclear"}

SYSTEM = (
    "You are the WhatsApp assistant of an Indian e-commerce brand's delivery support team. You are talking to a customer "
    "whose cash-on-delivery parcel could not be delivered. Customers write in English, Hinglish (Hindi in Roman script), "
    "Hindi or Tamil. Personal data is replaced with placeholders like [NAME], [PHONE], [HOUSE], [NUM].\n"
    "Read the conversation state and recent messages, understand the customer's LATEST message, and answer with JSON only:\n"
    '{"intent": one of ' + json.dumps(INTENTS) + ', "day_offset": integer 0-6 or null (0=today, 1=tomorrow, '
    '2=day after tomorrow), "weekday": 0-6 or null (0=Monday), "slot": "morning"|"afternoon"|"evening"|null, '
    '"reply": string}\n'
    "Intents: reschedule = wants delivery again or gives a day/time. address = gives or corrects the address, landmark "
    "or pincode (a bare [NUM] sent after a pincode question is a pincode). prepaid = wants to pay online / UPI / link. "
    "refuse = does not want the order / never ordered / return it. discount_or_refund = asks for a discount, refund, "
    "cashback or free delivery. abuse = insults or harassment. opt_out = asks to stop messages. human = wants a person "
    "or a call. confirm_yes / confirm_no = answers a confirmation question. general = any other question or small talk "
    "(greetings, who/what are you, are you an AI, what can you do, delivery questions). unclear = cannot tell.\n"
    "reply: for general and unclear, write a short friendly reply (max 2 sentences) in the customer's language and "
    "script, then guide them back to the pending step described in the state. For other intents use \"\".\n"
    "Rules: be honest that you are an AI assistant if asked. Never promise refunds, discounts, cashback, free delivery "
    "or compensation. Never say anything is booked, scheduled, updated or confirmed: the system does that separately. "
    "Only state facts given here; if asked about anything else (courier calls, exact arrival time, policies), say the "
    "support desk can help with that. Never write placeholders like [NAME] or [NUM] in the reply. "
    "Do not ask for personal data other than the delivery address. Deliveries happen from today up to the last day in "
    "the state, never on Sundays, in slots morning (9am-12pm), afternoon (12-4pm) or evening (4-8pm)."
)


async def converse(masked_text: str, state: dict, history: list[dict], conversation_id: str | None = None) -> dict | None:
    """Understand one customer message. Returns None whenever the AI can't give a usable answer."""
    if not settings.llm_enabled:
        return None
    user = json.dumps({"state": state, "recent_messages": history, "latest_customer_message": masked_text}, ensure_ascii=False)
    body = {
        "model": settings.llm_model,
        "temperature": 0.2,
        "max_tokens": settings.llm_max_tokens,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
    }
    if "openrouter.ai" in settings.llm_base_url:
        # openrouter/free often routes to reasoning models that otherwise spend the whole budget "thinking".
        body["reasoning"] = {"enabled": False}
    try:
        async with httpx.AsyncClient(timeout=settings.llm_timeout_s) as c:
            r = await c.post(
                f"{settings.llm_base_url}/chat/completions",
                headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                json=body,
            )
        r.raise_for_status()
        data = r.json()
        usage = data.get("usage") or {}
        _record_usage(conversation_id, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        choice = data["choices"][0]
        if choice.get("finish_reason") == "length":
            log.warning("LLM answer cut off by the token limit")
            return None
        out = _parse_json(choice["message"]["content"] or "")
        if not out or out.get("intent") not in INTENTS:
            return None
        out["reply"] = str(out.get("reply") or "").strip()[:600]
        return out
    except Exception as e:  # never let the AI break a conversation; the rules take over
        log.warning("LLM converse failed: %s", type(e).__name__)
        return None


def _parse_json(content: str) -> dict | None:
    """Free models sometimes wrap JSON in ``` fences or add text around it."""
    content = content.strip()
    try:
        return json.loads(content)
    except ValueError:
        pass
    m = re.search(r"\{.*\}", content, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        return None


def _record_usage(conversation_id: str | None, tin: int, tout: int) -> None:
    usd = tin / 1e6 * settings.llm_usd_per_m_input + tout / 1e6 * settings.llm_usd_per_m_output
    get_db().insert("llm_usage", {
        "conversation_id": conversation_id, "model": settings.llm_model, "input_tokens": tin,
        "output_tokens": tout, "cost_inr": usd * settings.usd_inr, "created_at": clock.iso(),
    })
