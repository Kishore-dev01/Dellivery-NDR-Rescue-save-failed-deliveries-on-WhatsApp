"""Pilot metrics for the ops console and the eval report."""
from __future__ import annotations

import json
import statistics
from collections import Counter

from . import clock
from .config import settings
from .db import get_db

AVG_RTO_COST_INR = 175  # brief: INR 150-200 per return


def compute(tenant_id: str | None = None) -> dict:
    db = get_db()
    where, params = ("WHERE close_reason IS NOT 'superseded'", [])
    if tenant_id:
        where += " AND tenant_id=?"
        params.append(tenant_id)
    convs = db.all(f"SELECT * FROM conversations {where}", params)

    total = len(convs)
    contacted = [c for c in convs if c["last_bot_at"]]
    replied = [c for c in contacted if c["first_reply_at"]]
    resolved = [c for c in convs if c["status"] == "resolved"]
    outcomes = Counter((json.loads(c["outcome"]) or {}).get("action") for c in resolved if c["outcome"])
    rescued = sum(outcomes[a] for a in ("reattempt", "address_update", "prepaid"))
    status = Counter(c["status"] for c in convs)
    ttr = []
    for c in resolved:
        if c["resolved_at"]:
            ttr.append((clock.parse_iso(c["resolved_at"]) - clock.parse_iso(c["created_at"])).total_seconds() / 60)
    conv_filter = f"conversation_id IN (SELECT id FROM conversations {where})"
    bot_msgs = db.one(f"SELECT COUNT(*) n FROM messages WHERE direction='out' AND sender='bot' AND {conv_filter}", params)["n"]
    llm = db.one(f"SELECT COALESCE(SUM(cost_inr),0) c, COUNT(*) n FROM llm_usage WHERE {conv_filter}", params)
    reminders = sum(c["reminders"] for c in convs)
    msg_cost = bot_msgs * settings.msg_cost_inr
    total_cost = msg_cost + (llm["c"] or 0)
    by_reason: dict[str, dict] = {}
    for c in convs:
        r = by_reason.setdefault(c["reason_code"] or "?", {"contacted": 0, "rescued": 0, "rto": 0})
        r["contacted"] += 1 if c["last_bot_at"] else 0
        if c["status"] == "resolved" and c["outcome"]:
            a = (json.loads(c["outcome"]) or {}).get("action")
            if a in ("reattempt", "address_update", "prepaid"):
                r["rescued"] += 1
            elif a == "rto":
                r["rto"] += 1
    by_lang = Counter(c["language"] for c in convs)
    writes = db.one(
        "SELECT COUNT(*) n, SUM(status='succeeded') ok, SUM(status='pending') pending, COALESCE(SUM(attempts),0) attempts FROM tms_writes"
        + (" WHERE tenant_id=?" if tenant_id else ""), params[:1] if tenant_id else [])
    return {
        "conversations": total,
        "contacted": len(contacted),
        "replied": len(replied),
        "reply_rate_pct": _pct(len(replied), len(contacted)),
        "resolved": len(resolved),
        "rescued": rescued,
        "rescued_pct": _pct(rescued, len(contacted)),
        "rto_confirmed": outcomes["rto"],
        "outcomes": dict(outcomes),
        "opted_out": status["opted_out"],
        "closed_politely": status["closed"],
        "needs_ops": status["needs_ops"],
        "writeback_pending": status["writeback_pending"],
        "active": status["awaiting_customer"] + status["in_progress"] + status["awaiting_confirmation"],
        "human_takeovers": sum(1 for c in convs if c["mode"] == "human" or c["assignee"]),
        "reminders_sent": reminders,
        "median_minutes_to_resolve": round(statistics.median(ttr), 1) if ttr else None,
        "p90_minutes_to_resolve": round(sorted(ttr)[int(0.9 * (len(ttr) - 1))], 1) if ttr else None,
        "cost": {
            "bot_messages": bot_msgs,
            "message_cost_inr": round(msg_cost, 2),
            "llm_calls": llm["n"],
            "llm_cost_inr": round(llm["c"] or 0, 4),
            "total_inr": round(total_cost, 2),
            "per_rescued_inr": round(total_cost / rescued, 2) if rescued else None,
            "assumptions": f"WhatsApp utility message INR {settings.msg_cost_inr}; LLM {settings.llm_model} at USD {settings.llm_usd_per_m_input}/{settings.llm_usd_per_m_output} per 1M tokens",
        },
        "est_rto_cost_avoided_inr": rescued * AVG_RTO_COST_INR,
        "by_reason": by_reason,
        "by_language": dict(by_lang),
        "tms_writes": {k: (writes or {}).get(k) or 0 for k in ("n", "ok", "pending", "attempts")},
    }


def _pct(a: int, b: int) -> float | None:
    return round(100 * a / b, 1) if b else None
