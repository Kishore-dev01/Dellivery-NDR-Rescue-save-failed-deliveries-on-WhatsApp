"""Conversation orchestrator: NDR -> opener -> understand replies -> confirm -> TMS write-back -> timeline.

State lives in SQLite (`conversations`), so the bot survives restarts. Statuses:
  awaiting_customer  opener/reminder sent, no reply yet
  in_progress        customer engaged, collecting details
  awaiting_confirmation  structured outcome read back, waiting for YES
  writeback_pending  customer confirmed, TMS unavailable; background retrier owns it (same idempotency key)
  resolved           outcome written to TMS (re-attempt / address / prepaid / RTO)
  closed             ended politely (abuse) with no write-back
  opted_out          customer said STOP; never messaged again
  needs_ops          handed to the NDR desk (no reply after one reminder, asked for a human, repeated failures)
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
from datetime import date, timedelta

from . import clock, i18n, llm, nlu, writeback
from .brands import get_brand
from .config import settings
from .db import get_db
from .pii import hash_id, mask_text
from .safety import is_safe_outbound
from .services import client_for
from .tms.client import TMSError, TMSUnavailable

log = logging.getLogger("agent")

RESCUE_ACTIONS = {"reattempt", "address_update", "prepaid"}
ACTIVE = ("awaiting_customer", "in_progress", "awaiting_confirmation")
SLOT_CUTOFF_HOUR = {"morning": 11, "afternoon": 15, "evening": 19}
TAMIL_CITIES = {"chennai", "coimbatore", "madurai", "trichy", "tiruchirappalli", "salem", "tirunelveli", "vellore", "erode", "tiruppur", "thanjavur"}
HINDI_BELT = {"delhi", "new delhi", "lucknow", "kanpur", "patna", "jaipur", "noida", "gurugram", "gurgaon", "varanasi", "agra", "bhopal", "indore", "ghaziabad", "meerut", "allahabad", "prayagraj", "ranchi", "dehradun"}

_locks: dict[str, asyncio.Lock] = {}


def _lock(conv_id: str) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lk = _locks.get(conv_id)
    if lk is None or getattr(lk, "_loop_ref", None) is not loop:
        lk = asyncio.Lock()
        lk._loop_ref = loop  # type: ignore[attr-defined]
        _locks[conv_id] = lk
    return lk


# ------------------------------------------------------------------ persistence helpers
def load(conv_id: str) -> dict | None:
    c = get_db().one("SELECT * FROM conversations WHERE id=?", (conv_id,))
    if c:
        c["draft"] = json.loads(c["draft"] or "{}")
        c["outcome"] = json.loads(c["outcome"]) if c["outcome"] else None
    return c


def save(conv: dict, **fields) -> None:
    conv.update(fields)
    fields = dict(fields)
    for k in ("draft", "outcome"):
        if k in fields:
            fields[k] = json.dumps(fields[k], ensure_ascii=False) if fields[k] is not None else None
    fields["updated_at"] = clock.iso()
    get_db().update("conversations", "id", conv["id"], fields)


def ndr_of(conv: dict) -> dict:
    row = get_db().one("SELECT payload FROM ndrs WHERE tenant_id=? AND ndr_id=?", (conv["tenant_id"], conv["ndr_id"]))
    return json.loads(row["payload"]) if row else {}


def event(conv: dict, type_: str, detail=None) -> None:
    get_db().add_event(conv["tenant_id"], conv["awb"], type_, detail, conv["id"])


def store_ndr(tenant_id: str, ndr: dict, source: str) -> bool:
    """Insert an NDR if new. Returns True when it was new."""
    db = get_db()
    if db.one("SELECT 1 FROM ndrs WHERE tenant_id=? AND ndr_id=?", (tenant_id, ndr["ndr_id"])):
        return False
    db.insert("ndrs", {
        "tenant_id": tenant_id, "ndr_id": ndr["ndr_id"], "awb": ndr["awb"], "brand": ndr.get("brand"),
        "reason_code": ndr.get("reason_code"), "payload": json.dumps(ndr, ensure_ascii=False), "source": source,
        "received_at": clock.iso(),
    }, or_ignore=True)
    db.add_event(tenant_id, ndr["awb"], "NDR_RECEIVED", {
        "ndr_id": ndr["ndr_id"], "reason": ndr.get("reason_code"), "remark": ndr.get("courier_remark"),
        "attempt_no": ndr.get("attempt_no"), "attempted_at": ndr.get("attempted_at"), "source": source,
    })
    return True


# ------------------------------------------------------------------ opt-out registry
def _optout_keys(tenant_id: str, ndr: dict) -> list[str]:
    keys = [f"awb:{ndr.get('awb')}"]
    phone = (ndr.get("customer") or {}).get("phone")
    if settings.opt_out_scope == "customer" and phone:
        keys.append(f"phone:{hash_id(phone, tenant_id)}")
    return keys


def is_opted_out(tenant_id: str, ndr: dict) -> bool:
    db = get_db()
    return any(db.one("SELECT 1 FROM optouts WHERE tenant_id=? AND scope_key=?", (tenant_id, k)) for k in _optout_keys(tenant_id, ndr))


def record_optout(tenant_id: str, ndr: dict) -> None:
    for k in _optout_keys(tenant_id, ndr):
        get_db().insert("optouts", {"tenant_id": tenant_id, "scope_key": k, "created_at": clock.iso()}, or_ignore=True)


# ------------------------------------------------------------------ language & copy
def initial_language(ndr: dict) -> str:
    pref = (ndr.get("customer") or {}).get("preferred_language")
    if pref in ("en", "hi", "ta", "hinglish"):
        return pref
    city = ((ndr.get("address") or {}).get("city") or "").strip().lower()
    if city in TAMIL_CITIES:
        return "ta"
    if city in HINDI_BELT:
        return "hinglish"
    return "en"


def _window_end() -> date:
    return clock.today() + timedelta(days=3)


def _common(conv: dict, ndr: dict, lang: str) -> dict:
    brand = get_brand(conv.get("brand"))
    name = ((ndr.get("customer") or {}).get("name") or "").split(" ")[0] or "there"
    return {
        "name": name, "brand": brand.display_name, "awb": conv["awb"], "amount": ndr.get("cod_amount", ""),
        "last_day": i18n.fmt_date(_window_end(), lang), "ops_contact": settings.ops_contact,
    }


def lang_of(conv: dict) -> str:
    return get_brand(conv.get("brand")).language(conv.get("language"))


def render(conv: dict, ndr: dict, key: str, **kw) -> str:
    lang = lang_of(conv)
    tone = get_brand(conv.get("brand")).tone
    return i18n.t(key, lang, tone, **{**_common(conv, ndr, lang), **kw})


def say(conv: dict, text: str, sender: str = "bot", meta: dict | None = None) -> str:
    if sender == "bot" and not is_safe_outbound(text):  # defence in depth; templates never trip this
        log.error("blocked unsafe bot message in %s", conv["id"])
        event(conv, "SAFETY_BLOCKED", {"reason": "promise language in bot message"})
        text = render(conv, ndr_of(conv), "handoff")
    now = clock.iso()
    get_db().insert("messages", {
        "conversation_id": conv["id"], "direction": "out", "sender": sender, "text": text,
        "language": conv.get("language"), "meta": json.dumps(meta) if meta else None, "created_at": now,
    })
    save(conv, last_bot_at=now)
    return text


def _question_for(conv: dict, ndr: dict) -> str:
    stage = conv.get("stage")
    if stage == "address" or (conv["draft"].get("action") == "address_update"):
        return render(conv, ndr, "q.address")
    if stage == "slot":
        return render(conv, ndr, "q.slot")
    if stage == "confirm":
        return render(conv, ndr, "confirm.again")
    return {
        "ADDRESS_ISSUE": lambda: render(conv, ndr, "q.address"),
        "COD_NOT_READY": lambda: render(conv, ndr, "q.cod"),
        "CUSTOMER_REFUSED": lambda: render(conv, ndr, "q.refused"),
    }.get(conv.get("reason_code"), lambda: render(conv, ndr, "q.slot"))()


# ------------------------------------------------------------------ start
async def start_conversation(tenant_id: str, ndr: dict, source: str = "poll", force_new: bool = False) -> dict:
    db = get_db()
    store_ndr(tenant_id, ndr, source)
    existing = db.one("SELECT id, status FROM conversations WHERE tenant_id=? AND ndr_id=? ORDER BY created_at DESC LIMIT 1", (tenant_id, ndr["ndr_id"]))
    if existing and not force_new:
        return load(existing["id"])
    if existing and force_new and existing["status"] in ACTIVE:
        prev = load(existing["id"])
        save(prev, status="closed", close_reason="superseded")
        event(prev, "CONVERSATION_SUPERSEDED", {"by": "new conversation"})

    now = clock.iso()
    conv = {
        "id": "c_" + secrets.token_hex(6), "tenant_id": tenant_id, "ndr_id": ndr["ndr_id"], "awb": ndr["awb"],
        "brand": ndr.get("brand"), "reason_code": ndr.get("reason_code"), "language": initial_language(ndr),
        "status": "awaiting_customer", "mode": "bot", "stage": None, "draft": "{}", "outcome": None,
        "customer_token": secrets.token_urlsafe(12), "phone_hash": hash_id((ndr.get("customer") or {}).get("phone", ""), tenant_id),
        "created_at": now, "updated_at": now,
    }
    db.insert("conversations", conv)
    conv = load(conv["id"])

    opted = is_opted_out(tenant_id, ndr)
    if not opted and settings.tms_check_shipment_optout:
        try:
            sh = await client_for(tenant_id).get_shipment(ndr["awb"])
            opted = bool(sh.get("opted_out"))
            if opted:
                record_optout(tenant_id, ndr)
        except TMSError as e:
            log.info("shipment opt-out check skipped for %s: %s", ndr["awb"], type(e).__name__)
    if opted:
        save(conv, status="opted_out", close_reason="previously_opted_out")
        event(conv, "CONTACT_SUPPRESSED", {"reason": "customer opted out earlier"})
        return conv

    reason = ndr.get("reason_code") or "CUSTOMER_NOT_REACHABLE"
    key = f"open.{reason}" if f"open.{reason}" in i18n.T else "open.CUSTOMER_NOT_REACHABLE"
    text = render(conv, ndr, key) + "\n" + render(conv, ndr, "open.footer")
    stage = "address" if reason == "ADDRESS_ISSUE" else None
    save(conv, stage=stage, draft={"action": "address_update"} if reason == "ADDRESS_ISSUE" else {})
    say(conv, text, meta={"kind": "opener"})
    event(conv, "CUSTOMER_CONTACTED", {"channel": "webchat", "language": conv["language"], "source": source})
    return load(conv["id"])


# ------------------------------------------------------------------ inbound
async def handle_customer_message(conv_id: str, text: str) -> list[str]:
    async with _lock(conv_id):
        conv = load(conv_id)
        if conv is None:
            raise KeyError(conv_id)
        return await _handle(conv, text)


def _record_inbound(conv: dict, text: str, lang: str | None) -> None:
    now = clock.iso()
    get_db().insert("messages", {
        "conversation_id": conv["id"], "direction": "in", "sender": "customer", "text": text,
        "language": lang, "meta": None, "created_at": now,
    })
    fields = {"last_customer_at": now}
    if not conv.get("first_reply_at"):
        fields["first_reply_at"] = now
    save(conv, **fields)


async def _handle(conv: dict, text: str) -> list[str]:
    ndr = ndr_of(conv)
    draft = conv["draft"] or {}
    expecting_address = conv["reason_code"] == "ADDRESS_ISSUE" or draft.get("action") == "address_update"
    rules = nlu.parse(
        text, expecting_address=expecting_address and conv["stage"] in (None, "address", "confirm"),
        expecting_pin=expecting_address and bool(draft.get("line1") or draft.get("bad_pin")),
        city=(ndr.get("address") or {}).get("city"),
    )
    ai = None
    if settings.llm_enabled and not rules.opt_out and conv["status"] not in ("opted_out", "writeback_pending") and conv["mode"] != "human":
        ai = await _ask_ai(conv, ndr, rules)
    p = _from_ai(rules, ai) if ai else rules
    _record_inbound(conv, text, rules.lang)
    if rules.lang:
        save(conv, language=rules.lang)
    event(conv, "CUSTOMER_MESSAGE", {"intents": p.intents, "language": rules.lang})
    out: list[str] = []

    status = conv["status"]
    if status == "opted_out":
        return out  # never message an opted-out customer again
    if p.opt_out:
        return await _opt_out(conv, ndr)
    if conv["mode"] == "human":
        save(conv, needs_attention=1)
        return out  # an ops agent owns the conversation
    if status == "writeback_pending":
        save(conv, needs_attention=1)
        return [say(conv, render(conv, ndr, "writeback_pending"))]
    if status == "resolved":
        reply = _ai_reply(conv, ndr, ai)
        if reply:
            return [say(conv, reply)]
        return _after_resolution(conv, ndr, p)
    if status == "closed":
        if conv.get("close_reason") != "abuse" or p.abuse or not (p.has_time or p.slot or p.has_address or p.prepaid or p.refuse):
            return out
        save(conv, status="in_progress", close_reason=None)
        event(conv, "CONVERSATION_REOPENED", {"by": "customer"})
    if status == "needs_ops":
        if conv.get("close_reason") != "no_reply":
            save(conv, needs_attention=1)
            return out
        save(conv, status="in_progress", close_reason=None)
        event(conv, "CONVERSATION_REOPENED", {"by": "customer", "after": "no_reply"})

    if p.abuse:
        save(conv, status="closed", close_reason="abuse", stage=None)
        event(conv, "CLOSED_POLITELY", {"reason": "abusive message", "write_back": False})
        return [say(conv, render(conv, ndr, "abuse_close"))]
    if p.human:
        return _handoff(conv, ndr, "customer_requested_human")
    if p.promise_request:
        save(conv, status="in_progress")
        event(conv, "PROMISE_DECLINED", {"asked_for": "discount/refund"})
        return [say(conv, render(conv, ndr, "no_promise"))]

    if ai and ai["intent"] in llm.CONVERSATIONAL:
        reply = _ai_reply(conv, ndr, ai)
        if not reply:
            return _redirect(conv, ndr)
        if conv["status"] == "awaiting_customer":
            save(conv, status="in_progress")
        return [say(conv, reply)]
    if not p.actionable or (p.off_topic and not (p.has_time or p.slot)):
        return _redirect(conv, ndr)

    new_info = p.has_time or p.slot or p.has_address or p.pincode or p.bad_pincode or p.refuse or p.prepaid or (p.landmark and draft.get("action") == "address_update")
    if conv["stage"] == "confirm" and draft.get("action") and not new_info:
        if p.yes and not p.no:
            return await _commit(conv, ndr)
        if p.no:
            save(conv, stage="edit", status="in_progress")
            return [say(conv, render(conv, ndr, "confirm.no"))]
        return [say(conv, render(conv, ndr, "confirm.again"))]

    action = _choose_action(conv, p)
    if action is None:
        return _clarify(conv, ndr, p)
    brand = get_brand(conv.get("brand"))
    if not brand.allows(action):
        event(conv, "ACTION_NOT_ALLOWED", {"action": action, "brand": conv.get("brand")})
        return _handoff(conv, ndr, f"action_not_allowed:{action}", key="not_allowed")
    save(conv, redirects=0)
    if action == "rto":
        save(conv, draft={"action": "rto", "reason": "Customer does not want the order"}, stage="confirm", status="awaiting_confirmation")
        event(conv, "CONFIRMATION_REQUESTED", {"action": "rto"})
        return [say(conv, render(conv, ndr, "confirm.rto"))]
    if action == "prepaid":
        save(conv, draft={"action": "prepaid"}, stage="confirm", status="awaiting_confirmation")
        event(conv, "CONFIRMATION_REQUESTED", {"action": "prepaid"})
        return [say(conv, render(conv, ndr, "confirm.prepaid"))]
    if action == "address_update":
        return await _collect_address(conv, ndr, p)
    return _collect_slot(conv, ndr, p)


def _choose_action(conv: dict, p: nlu.Parsed) -> str | None:
    draft = conv["draft"] or {}
    current = draft.get("action")
    if p.refuse and not (p.has_time and p.slot):
        return "rto"
    if p.prepaid:
        return "prepaid"
    if p.has_address or (current == "address_update" and (p.pincode or p.bad_pincode or p.landmark or p.line1)):
        return "address_update"
    if p.has_time or p.slot:
        return "reattempt"
    if p.want:
        return "reattempt" if current != "address_update" else "address_update"
    if current == "address_update" and draft.get("line1") and draft.get("pincode") and draft.get("asked_landmark"):
        return "address_update"  # landmark is optional: "no landmark" / "yes" moves on to confirmation
    if p.no and conv["reason_code"] == "CUSTOMER_REFUSED" and not current and conv["status"] == "awaiting_customer":
        return "rto"  # "Do you still want it?" -> "No"
    return None


def _clarify(conv: dict, ndr: dict, p: nlu.Parsed) -> list[str]:
    """Yes/no or similar without content: ask the right next question."""
    draft = conv["draft"] or {}
    save(conv, status="in_progress")
    if draft.get("action") == "address_update" or conv["reason_code"] == "ADDRESS_ISSUE":
        return [say(conv, render(conv, ndr, "ask.address"))]
    if conv["reason_code"] == "COD_NOT_READY" and not draft.get("action"):
        return [say(conv, render(conv, ndr, "q.cod"))]
    if p.no and conv["reason_code"] == "CUSTOMER_REFUSED":
        return [say(conv, render(conv, ndr, "q.refused"))]
    return [say(conv, render(conv, ndr, "ask.day_and_slot"))]


def _redirect(conv: dict, ndr: dict) -> list[str]:
    n = (conv.get("redirects") or 0) + 1
    save(conv, redirects=n)
    event(conv, "OFF_TOPIC_REDIRECTED", {"count": n})
    if n > settings.max_redirects:
        return _handoff(conv, ndr, "repeated_off_topic")
    if conv["status"] == "awaiting_customer":
        save(conv, status="in_progress")
    return [say(conv, render(conv, ndr, "redirect", question=_question_for(conv, ndr)))]


def _handoff(conv: dict, ndr: dict, reason: str, key: str = "handoff") -> list[str]:
    save(conv, status="needs_ops", close_reason=reason, needs_attention=1)
    event(conv, "HANDED_TO_OPS", {"reason": reason})
    return [say(conv, render(conv, ndr, key))]


def _after_resolution(conv: dict, ndr: dict, p: nlu.Parsed) -> list[str]:
    if p.human or (p.actionable and (p.refuse or p.has_time or p.has_address or p.prepaid) and not p.yes):
        save(conv, needs_attention=1)
        event(conv, "CHANGE_REQUESTED_AFTER_RESOLUTION", {"intents": p.intents})
        return [say(conv, render(conv, ndr, "handoff"))]
    if p.abuse:
        return []
    return [say(conv, render(conv, ndr, "already_done", summary=_summary(conv, ndr, conv.get("outcome") or {})))]


def _summary(conv: dict, ndr: dict, outcome: dict) -> str:
    lang = lang_of(conv)
    a = outcome.get("action")
    if a == "reattempt" and outcome.get("date"):
        return render(conv, ndr, "summary.reattempt", date=i18n.fmt_date(date.fromisoformat(outcome["date"]), lang), slot=i18n.fmt_slot(outcome["slot"], lang))
    if a == "address_update":
        return render(conv, ndr, "summary.address", line1=outcome.get("line1", ""), pincode=outcome.get("pincode", ""))
    if a in ("prepaid", "rto"):
        return render(conv, ndr, f"summary.{a}")
    return "-"


# ------------------------------------------------------------------ AI-first understanding
_AI_FLAGS = {"refuse": "refuse", "prepaid": "prepaid", "discount_or_refund": "promise_request", "abuse": "abuse",
             "opt_out": "opt_out", "human": "human", "confirm_yes": "yes", "confirm_no": "no"}


def _pending_step(conv: dict) -> str:
    draft = conv["draft"] or {}
    action = draft.get("action")
    if conv["status"] == "resolved":
        return f"already resolved ({(conv.get('outcome') or {}).get('action')}); further changes go to the support desk"
    if conv["stage"] == "confirm" and action:
        return f"waiting for the customer to reply YES or NO to confirm the {action.replace('_', ' ')}"
    if conv["stage"] == "address" or action == "address_update":
        return "collecting the new delivery address: house number, street/area, a landmark and the 6-digit pincode"
    if conv["stage"] == "slot" or action == "reattempt":
        return "collecting a delivery day and a time slot (morning, afternoon or evening)"
    return {
        "COD_NOT_READY": "asking if they will keep the cash ready for a new delivery day/time, or prefer to pay online",
        "CUSTOMER_REFUSED": "asking whether they still want the order (then a day and time) or want it returned",
    }.get(conv["reason_code"], "collecting a delivery day and a time slot (morning, afternoon or evening)")


async def _ask_ai(conv: dict, ndr: dict, rules: nlu.Parsed) -> dict | None:
    names = [(ndr.get("customer") or {}).get("name") or ""]
    masked = mask_text(rules.text, names)
    rows = get_db().all("SELECT direction, text FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT 6", (conv["id"],))
    history = [{"from": "customer" if r["direction"] == "in" else "assistant", "text": mask_text(r["text"], names)} for r in reversed(rows)]
    draft = conv["draft"] or {}
    state = {
        "today": clock.today().strftime("%A, %d %b %Y"),
        "last_delivery_day": i18n.fmt_date(_window_end(), "en"),
        "brand": get_brand(conv.get("brand")).display_name,
        "failure_reason": conv["reason_code"],
        "pending_step": _pending_step(conv),
        "draft": {k: draft[k] for k in ("action", "date", "slot") if draft.get(k)},
    }
    res = await llm.converse(masked, state, history, conv["id"])
    if res:
        event(conv, "LLM_UNDERSTOOD", {"intent": res["intent"], "replied": bool(res.get("reply")), "masked_input_chars": len(masked)})
    else:
        event(conv, "LLM_FALLBACK_TO_RULES", {"masked_input_chars": len(masked)})
    return res


def _from_ai(rules: nlu.Parsed, ai: dict) -> nlu.Parsed:
    """The AI decides what the customer means; exact pincode/house numbers come from the rules (the AI only sees them masked)."""
    p = nlu.Parsed(text=rules.text, lang=rules.lang)
    p.opt_out = rules.opt_out  # STOP is always honoured, whatever the AI says
    intent = ai["intent"]
    if intent in _AI_FLAGS:
        setattr(p, _AI_FLAGS[intent], True)
    if intent == "reschedule":
        p.want = True
        if type(ai.get("day_offset")) is int and 0 <= ai["day_offset"] <= 6:
            p.day_offset = ai["day_offset"]
        if type(ai.get("weekday")) is int and 0 <= ai["weekday"] <= 6:
            p.weekday = ai["weekday"]
        if ai.get("slot") in ("morning", "afternoon", "evening"):
            p.slot = ai["slot"]
        if not p.has_time:  # e.g. "30 Dec": the rules resolve absolute dates
            p.day_offset, p.weekday, p.explicit_date, p.far_future = rules.day_offset, rules.weekday, rules.explicit_date, rules.far_future
        p.slot = p.slot or rules.slot
    if intent == "address":
        p.has_address = True
        for f in ("pincode", "bad_pincode", "line1", "landmark"):
            setattr(p, f, getattr(rules, f))
    p.intents = [f"ai:{intent}"]
    return p


_PLACEHOLDER = re.compile(r"\[(?:PHONE|EMAIL|HOUSE|NUM|KEY)\]")


def _ai_reply(conv: dict, ndr: dict, ai: dict | None) -> str | None:
    if not ai or ai["intent"] not in llm.CONVERSATIONAL or not ai.get("reply"):
        return None
    reply = ai["reply"].replace("[NAME]", _common(conv, ndr, lang_of(conv))["name"])
    if _PLACEHOLDER.search(reply):
        return None  # the AI only saw masked values; never send a placeholder to the customer
    if not is_safe_outbound(reply):
        event(conv, "SAFETY_BLOCKED", {"reason": "promise language in AI reply"})
        return None
    return reply


# ------------------------------------------------------------------ re-attempt slot filling
def resolve_date(p: nlu.Parsed) -> tuple[date | None, str | None]:
    today = clock.today()
    if p.explicit_date:
        d = p.explicit_date
    elif p.day_offset is not None:
        d = today + timedelta(days=p.day_offset)
    elif p.weekday is not None:
        d = today + timedelta(days=(p.weekday - today.weekday()) % 7)
    elif p.far_future:
        return None, "too_far"
    else:
        return None, None
    if d < today:
        return d, "past"
    if d > _window_end():
        return d, "too_far"
    if d.weekday() == 6:
        return d, "sunday"
    return d, None


def next_valid_day(start: date) -> date | None:
    d = start
    while d <= _window_end():
        if d.weekday() != 6 and d >= clock.today():
            return d
        d += timedelta(days=1)
    return None


def slot_passed(d: date, slot: str) -> bool:
    return d == clock.today() and clock.now().hour >= SLOT_CUTOFF_HOUR[slot]


def _collect_slot(conv: dict, ndr: dict, p: nlu.Parsed) -> list[str]:
    lang = lang_of(conv)
    draft = dict(conv["draft"] or {}) if (conv["draft"] or {}).get("action") == "reattempt" else {"action": "reattempt"}
    d, err = resolve_date(p)
    slot = p.slot or draft.get("slot")
    if err == "past" or err == "too_far":
        save(conv, draft={**draft, "slot": slot}, stage="slot", status="in_progress")
        return [say(conv, render(conv, ndr, f"err.{err}"))]
    if err == "sunday":
        alt = next_valid_day(d + timedelta(days=1)) or next_valid_day(clock.today())
        if alt is None:
            save(conv, stage="slot", status="in_progress")
            return [say(conv, render(conv, ndr, "err.too_far"))]
        draft.update({"date": alt.isoformat(), "slot": slot})
        suggest = i18n.fmt_date(alt, lang) + (f", {i18n.fmt_slot(slot, lang)}" if slot else "")
        if slot:
            save(conv, draft=draft, stage="confirm", status="awaiting_confirmation")
            event(conv, "CONFIRMATION_REQUESTED", {"action": "reattempt", "date": alt.isoformat(), "slot": slot, "note": "sunday moved"})
            return [say(conv, render(conv, ndr, "err.sunday", suggest=suggest) + " " + render(conv, ndr, "confirm.again"))]
        save(conv, draft=draft, stage="slot", status="in_progress")
        return [say(conv, render(conv, ndr, "err.sunday", suggest=suggest))]
    if d is not None:
        draft["date"] = d.isoformat()
    if slot:
        draft["slot"] = slot
    if draft.get("date") and draft.get("slot"):
        dd = date.fromisoformat(draft["date"])
        if dd < clock.today():  # the day rolled over while we waited
            draft.pop("date")
        elif slot_passed(dd, draft["slot"]):
            order = ["morning", "afternoon", "evening"]
            later = [s for s in order[order.index(draft["slot"]) + 1:] if not slot_passed(dd, s)]
            if later:
                alt_d, alt_s = dd, later[0]
            else:
                alt_d, alt_s = next_valid_day(dd + timedelta(days=1)), draft["slot"]
            if alt_d is None:
                save(conv, draft=draft, stage="slot", status="in_progress")
                return [say(conv, render(conv, ndr, "err.too_far"))]
            passed = i18n.fmt_slot(draft["slot"], lang)
            draft.update({"date": alt_d.isoformat(), "slot": alt_s})
            save(conv, draft=draft, stage="confirm", status="awaiting_confirmation")
            suggest = f"{i18n.fmt_date(alt_d, lang)}, {i18n.fmt_slot(alt_s, lang)}"
            return [say(conv, render(conv, ndr, "err.slot_passed", slot=passed, suggest=suggest) + " " + render(conv, ndr, "confirm.again"))]
    if draft.get("date") and draft.get("slot"):
        save(conv, draft=draft, stage="confirm", status="awaiting_confirmation")
        event(conv, "CONFIRMATION_REQUESTED", {"action": "reattempt", "date": draft["date"], "slot": draft["slot"]})
        return [say(conv, render(conv, ndr, "confirm.reattempt", date=i18n.fmt_date(date.fromisoformat(draft["date"]), lang), slot=i18n.fmt_slot(draft["slot"], lang)))]
    save(conv, draft=draft, stage="slot", status="in_progress")
    if draft.get("date"):
        return [say(conv, render(conv, ndr, "ask.slot", date=i18n.fmt_date(date.fromisoformat(draft["date"]), lang)))]
    if draft.get("slot"):
        return [say(conv, render(conv, ndr, "ask.day", slot=i18n.fmt_slot(draft["slot"], lang)))]
    return [say(conv, render(conv, ndr, "ask.day_and_slot"))]


# ------------------------------------------------------------------ address slot filling
async def _collect_address(conv: dict, ndr: dict, p: nlu.Parsed) -> list[str]:
    draft = dict(conv["draft"] or {}) if (conv["draft"] or {}).get("action") == "address_update" else {"action": "address_update"}
    if p.line1:
        draft["line1"], parsed_city = _split_address_city(p.line1)
        if parsed_city:
            draft["city"] = parsed_city
    if p.landmark:
        draft["landmark"] = p.landmark
    if p.has_address or p.line1 or p.landmark or p.pincode or p.bad_pincode:
        draft["asked_landmark"] = draft.get("asked_landmark", False)

    if p.bad_pincode and not p.pincode:
        draft["bad_pin"] = p.bad_pincode
        draft.pop("pincode", None)
        return _pin_failure(conv, ndr, draft, "err.bad_pincode", p.bad_pincode)
    if p.pincode and p.pincode != draft.get("pincode"):
        verdict = await _check_pincode(conv, p.pincode)
        if verdict == "invalid":
            draft["bad_pin"] = p.pincode
            draft.pop("pincode", None)
            return _pin_failure(conv, ndr, draft, "err.bad_pincode", p.pincode)
        if verdict == "unserviceable":
            draft["bad_pin"] = p.pincode
            draft.pop("pincode", None)
            return _pin_failure(conv, ndr, draft, "err.unserviceable", p.pincode)
        draft["pincode"] = p.pincode
        draft.pop("bad_pin", None)

    if not draft.get("line1"):
        save(conv, draft=draft, stage="address", status="in_progress")
        key = "ask.address" if not (draft.get("pincode") or draft.get("landmark")) else "ask.house"
        return [say(conv, render(conv, ndr, key))]
    if not draft.get("pincode"):
        save(conv, draft=draft, stage="address", status="in_progress")
        return [say(conv, render(conv, ndr, "ask.pincode"))]
    if not draft.get("landmark") and not draft.get("asked_landmark"):
        draft["asked_landmark"] = True
        save(conv, draft=draft, stage="address", status="in_progress")
        return [say(conv, render(conv, ndr, "ask.landmark"))]
    draft.setdefault("city", (ndr.get("address") or {}).get("city"))
    save(conv, draft=draft, stage="confirm", status="awaiting_confirmation")
    event(conv, "CONFIRMATION_REQUESTED", {"action": "address_update", "pincode": draft["pincode"]})
    lang = lang_of(conv)
    return [say(conv, render(conv, ndr, "confirm.address", line1=draft["line1"], landmark=draft.get("landmark") or i18n.t("none", lang),
                             city=draft.get("city") or "", pincode=draft["pincode"]))]


def _pin_failure(conv: dict, ndr: dict, draft: dict, key: str, pin: str) -> list[str]:
    n = (conv.get("pin_failures") or 0) + 1
    save(conv, draft=draft, stage="address", status="in_progress", pin_failures=n)
    event(conv, "PINCODE_REJECTED", {"pincode": pin, "reason": key.split(".")[-1], "count": n})
    if n >= 3:
        return _handoff(conv, ndr, "pincode_failures")
    return [say(conv, render(conv, ndr, key, pin=pin))]


def _split_address_city(line1: str) -> tuple[str, str | None]:
    parts = [part.strip() for part in line1.split(",") if part.strip()]
    if len(parts) < 3:
        return line1, None
    candidate = parts[-1]
    if re.search(r"\d|\b(flat|house|plot|road|street|st|lane|gali|cross|main|sector|nagar|colony|layout)\b", candidate, re.I):
        return line1, None
    return ", ".join(parts[:-1]), candidate


async def _check_pincode(conv: dict, pin: str) -> str:
    try:
        res = await client_for(conv["tenant_id"]).check_pincode(pin)
    except TMSError as e:
        event(conv, "PINCODE_CHECK_SKIPPED", {"pincode": pin, "error": type(e).__name__})
        return "ok"  # the address write itself validates; don't block the customer on a flaky lookup
    event(conv, "PINCODE_CHECKED", {"pincode": pin, "valid": res.get("valid"), "serviceable": res.get("serviceable")})
    if not res.get("valid"):
        return "invalid"
    if not res.get("serviceable"):
        return "unserviceable"
    return "ok"


# ------------------------------------------------------------------ commit / write-back
def _payload(conv: dict, draft: dict) -> dict:
    a = draft["action"]
    if a == "reattempt":
        return {"date": draft["date"], "slot": draft["slot"], "note": "Customer confirmed via NDR Rescue chat"}
    if a == "address_update":
        return {"line1": draft["line1"], "landmark": draft.get("landmark") or "", "city": draft.get("city"), "pincode": draft["pincode"]}
    if a == "rto":
        return {"reason": draft.get("reason") or "Customer declined delivery"}
    return {}


async def _commit(conv: dict, ndr: dict) -> list[str]:
    draft = conv["draft"]
    action = draft["action"]
    lang = lang_of(conv)
    if action == "reattempt":
        d = date.fromisoformat(draft["date"])
        if d < clock.today() or d.weekday() == 6 or slot_passed(d, draft["slot"]):
            p = nlu.Parsed(text="", slot=draft["slot"])
            save(conv, draft={"action": "reattempt", "slot": draft["slot"]})
            return _collect_slot(conv, ndr, p)
    event(conv, "CUSTOMER_CONFIRMED", {"action": action})
    res = await writeback.execute(conv["tenant_id"], conv["awb"], conv["ndr_id"], action, _payload(conv, draft), conv["id"])
    if res.ok:
        return [say(conv, _finalise(conv, ndr, action, draft, res.data or {}))]
    if res.pending:
        save(conv, status="writeback_pending", needs_attention=1)
        return [say(conv, render(conv, ndr, "writeback_pending"))]
    code = res.error_code or ""
    if action == "reattempt" and code in ("SUNDAY", "BAD_DATE", "BAD_SLOT"):
        save(conv, draft={"action": "reattempt"}, stage="slot", status="in_progress")
        key = "err.sunday" if code == "SUNDAY" else "err.too_far"
        alt = next_valid_day(clock.today())
        return [say(conv, render(conv, ndr, key, suggest=i18n.fmt_date(alt, lang) if alt else ""))]
    if action == "address_update" and code in ("BAD_PINCODE", "NOT_SERVICEABLE", "UNSERVICEABLE", "INVALID_PINCODE"):
        draft = {**draft, "bad_pin": draft.get("pincode")}
        draft.pop("pincode", None)
        return _pin_failure(conv, ndr, draft, "err.unserviceable", draft["bad_pin"] or "")
    return _handoff(conv, ndr, f"writeback_rejected:{code}")


def _finalise(conv: dict, ndr: dict, action: str, draft: dict, data: dict) -> str:
    lang = lang_of(conv)
    outcome = {"action": action}
    if action == "reattempt":
        na = data.get("next_attempt") or {"date": draft["date"], "slot": draft["slot"]}
        outcome.update(na)
        if (na.get("date"), na.get("slot")) != (draft["date"], draft["slot"]):
            event(conv, "EXISTING_BOOKING_KEPT", {"requested": {"date": draft["date"], "slot": draft["slot"]}, "tms": na})
        cod = render(conv, ndr, "cod_note") if data.get("payment_mode", "COD") == "COD" else ""
        text = render(conv, ndr, "done.reattempt", date=i18n.fmt_date(date.fromisoformat(na["date"]), lang), slot=i18n.fmt_slot(na["slot"], lang), cod_note=cod)
    elif action == "address_update":
        outcome.update({k: draft.get(k) for k in ("line1", "landmark", "pincode", "city")})
        text = render(conv, ndr, "done.address")
    elif action == "prepaid":
        outcome["payment_link"] = data.get("payment_link")
        text = render(conv, ndr, "done.prepaid", link=data.get("payment_link") or "SMS")
    else:
        text = render(conv, ndr, "done.rto")
    save(conv, status="resolved", outcome=outcome, resolved_at=clock.iso(), stage=None, needs_attention=0)
    event(conv, "OUTCOME_RECORDED", {**outcome, "rescued": action in RESCUE_ACTIONS})
    return text


async def _opt_out(conv: dict, ndr: dict) -> list[str]:
    record_optout(conv["tenant_id"], ndr)  # local suppression first: legal requirement holds even if TMS is down
    save(conv, status="opted_out", close_reason="customer_stop", stage=None, needs_attention=0)
    event(conv, "OPTED_OUT", {"scope": settings.opt_out_scope})
    res = await writeback.execute(conv["tenant_id"], conv["awb"], conv["ndr_id"], "opt_out", {}, conv["id"])
    if not res.ok and not res.pending:
        event(conv, "OPT_OUT_TMS_FAILED", {"error": res.error})
    return [say(conv, render(conv, ndr, "opt_out"))]


# ------------------------------------------------------------------ ops actions
async def ops_action(conv_id: str, action: str, fields: dict, agent: str) -> dict:
    """Manual write-back by an NDR desk agent; same idempotent path as the bot."""
    async with _lock(conv_id):
        conv = load(conv_id)
        ndr = ndr_of(conv)
        draft = {"action": action, **fields}
        if action == "address_update":
            draft.setdefault("city", (ndr.get("address") or {}).get("city"))
        event(conv, "OPS_ACTION", {"action": action, "agent": agent})
        if action == "opt_out":
            await _opt_out(conv, ndr)
            return {"ok": True}
        res = await writeback.execute(conv["tenant_id"], conv["awb"], conv["ndr_id"], action, _payload(conv, draft), conv["id"])
        if res.ok:
            text = _finalise(conv, ndr, action, draft, res.data or {})
            say(conv, text, sender="agent", meta={"agent": agent})
            return {"ok": True, "tms": res.data}
        return {"ok": False, "pending": res.pending, "error_code": res.error_code, "error": res.error}


# ------------------------------------------------------------------ background work
def _in_quiet_hours() -> bool:
    try:
        start, end = (int(x) for x in settings.quiet_hours.split("-"))
    except ValueError:
        return False
    h = clock.now().hour
    return (h >= start or h < end) if start > end else (start <= h < end)


async def run_scheduler_once(force: bool = False, only: str | None = None) -> dict:
    """One reminder after silence, then hand to ops. `force` ignores timers (ops button, one conversation)."""
    db = get_db()
    stats = {"reminders": 0, "handoffs": 0, "writes_retried": 0}
    now = clock.now()
    sql = "SELECT id FROM conversations WHERE mode='bot' AND status IN ('awaiting_customer','in_progress','awaiting_confirmation')"
    rows = db.all(sql + " AND id=?", (only,)) if only else db.all(sql)
    for r in rows:
        async with _lock(r["id"]):
            conv = load(r["id"])
            if conv["status"] not in ACTIVE:
                continue
            last_bot = clock.parse_iso(conv["last_bot_at"]) if conv.get("last_bot_at") else None
            last_cust = clock.parse_iso(conv["last_customer_at"]) if conv.get("last_customer_at") else None
            if not last_bot or (last_cust and last_cust >= last_bot):
                continue
            idle = (now - last_bot).total_seconds()
            ndr = ndr_of(conv)
            if conv["reminders"] == 0 and (force or idle >= settings.reminder_after_s):
                if _in_quiet_hours() and not force:
                    continue
                say(conv, render(conv, ndr, "reminder", question=_question_for(conv, ndr)), meta={"kind": "reminder"})
                save(conv, reminders=1)
                event(conv, "REMINDER_SENT", {"after_seconds": int(idle)})
                stats["reminders"] += 1
            elif conv["reminders"] >= 1 and (force or idle >= settings.handoff_after_s):
                save(conv, status="needs_ops", close_reason="no_reply", needs_attention=1)
                event(conv, "HANDED_TO_OPS", {"reason": "no reply after one reminder"})
                stats["handoffs"] += 1
    stats["writes_retried"] = await retry_pending_writes()
    return stats


async def retry_pending_writes() -> int:
    n = 0
    for w in writeback.pending_writes():
        conv = load(w["conversation_id"]) if w.get("conversation_id") else None
        res = await writeback.execute(w["tenant_id"], w["awb"], w["idempotency_key"].split(":")[2], w["action"], json.loads(w["request"]), w.get("conversation_id"))
        n += 1
        if res.ok and conv and conv["status"] == "writeback_pending":
            async with _lock(conv["id"]):
                conv = load(conv["id"])
                ndr = ndr_of(conv)
                say(conv, _finalise(conv, ndr, w["action"], conv["draft"], res.data or {}))
    return n


async def ingest_once(tenant_id: str, max_pages: int | None = None) -> dict:
    """Poll the NDR feed (the webhook drops events, so polling is the source of truth)."""
    c = client_for(tenant_id)
    new = started = 0
    async for page in c.iter_ndr_pages("open", 50, max_pages or settings.poll_max_pages):
        for ndr in page:
            if store_ndr(tenant_id, ndr, "poll"):
                new += 1
                if settings.auto_contact:
                    await start_conversation(tenant_id, ndr, "poll")
                    started += 1
    get_db().execute("INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)", (f"last_poll:{tenant_id}", clock.iso()))
    return {"new": new, "started": started}


async def ingest_event(tenant_id: str, ndr: dict, source: str = "webhook") -> dict | None:
    if store_ndr(tenant_id, ndr, source) and settings.auto_contact:
        return await start_conversation(tenant_id, ndr, source)
    return None


__all__ = [
    "start_conversation", "handle_customer_message", "run_scheduler_once", "retry_pending_writes", "ingest_once",
    "ingest_event", "ops_action", "load", "save", "say", "event", "TMSUnavailable",
]
