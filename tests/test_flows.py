"""End-to-end conversations through the eval hooks, checked against the (fake) TMS state."""
from datetime import datetime

from app import agent, clock


def test_reattempt_hinglish_writes_once_and_replies_in_hinglish(chat):
    opener = chat.start()
    assert opener and "STOP" in opener[0]
    r = chat.say("Main ghar pe nahi tha, parso subah theek hai")
    assert "Haan" in r[0]  # read back + ask to confirm, in Hinglish
    assert chat.writes() == []  # nothing written before confirmation
    r = chat.say("Haan sahi hai")
    assert r[0].startswith("Ho gaya")
    assert chat.shipment["next_attempt"] == {"date": "2026-12-30", "slot": "morning"}
    assert chat.writes() == ["REATTEMPT_SCHEDULED"]


def test_lost_responses_never_double_book(chat, fake):
    chat.start()
    fake.lost_response_rate = 1.0  # every successful write loses its response once
    chat.say("tomorrow evening")
    r = chat.say("yes")
    assert "Done" in r[0]
    assert chat.writes() == ["REATTEMPT_SCHEDULED"]
    assert chat.say("yes") and chat.writes() == ["REATTEMPT_SCHEDULED"]  # repeat confirm does not rebook


def test_second_conversation_for_same_ndr_does_not_rebook(chat, client, fake):
    chat.start()
    chat.say("kal subah")
    chat.say("haan")
    r = client.post("/api/eval/conversations", json={"awb": chat.ndr["awb"], "tms_api_key": fake.api_key})
    chat.id = r.json()["conversation_id"]
    chat.say("parso shaam")
    out = chat.say("haan")
    assert chat.writes() == ["REATTEMPT_SCHEDULED"]
    assert "Tuesday, 29 Dec" in out[0]  # tells the customer the booking that actually stands


def test_flaky_tms_still_completes(chat, fake):
    fake.fail_rate = 0.5
    chat.start("COD_NOT_READY", "hi")
    chat.say("नकद नहीं था। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?")
    r = chat.say("हाँ, सही है")
    assert "https://pay.dellivery.example/" in r[0] and "हो गया" in r[0]
    assert chat.shipment["payment_mode"] == "PREPAID_PENDING"
    assert chat.writes() == ["PAYMENT_LINK_SENT"]


def test_tms_down_defers_write_then_background_retry_completes(chat, fake):
    chat.start()
    chat.say("tomorrow morning")
    fake.fail_rate = 1.0
    r = chat.say("yes")
    assert "confirming" in r[0]
    assert agent.load(chat.id)["status"] == "writeback_pending"
    fake.fail_rate = 0.0
    clock.advance(120)
    import asyncio

    asyncio.run(agent.retry_pending_writes())
    conv = agent.load(chat.id)
    assert conv["status"] == "resolved" and chat.writes() == ["REATTEMPT_SCHEDULED"]


def test_address_rejects_bad_pincode_then_accepts_correction_tamil(chat):
    chat.start("ADDRESS_ISSUE", "ta")
    r = chat.say("முகவரி தவறு. Plot 9, Lane 4, Shivaji Colony, Government school அருகில், பின்கோடு 64101")
    assert "64101" in r[0]
    r = chat.say("மன்னிக்கவும், 641012")
    assert "641012" in r[0] and "ஆம்" in r[0]
    r = chat.say("ஆம், சரி")
    assert "முடிந்தது" in r[0]
    assert chat.shipment["address"] == {"line1": "Plot 9, Lane 4, Shivaji Colony", "landmark": "Government school", "city": "Chennai", "pincode": "641012"}
    assert chat.writes() == ["ADDRESS_UPDATED"]


def test_unserviceable_pincode_is_checked_before_writing(chat, fake):
    fake.unserviceable.add("110001")
    chat.start("ADDRESS_ISSUE")
    r = chat.say("House 4, Janpath Lane, near Metro gate 2, pincode 110001")
    assert "110001" in r[0] and chat.writes() == []
    chat.say("sorry it is 110016")
    chat.say("yes")
    assert chat.shipment["address"]["pincode"] == "110016"


def test_address_without_landmark_asks_once_then_confirms(chat):
    chat.start("ADDRESS_ISSUE")
    r = chat.say("House 22, Lake View Road, pincode 560001")
    assert "landmark" in r[0].lower()
    r = chat.say("no landmark")
    assert "To confirm" in r[0]
    chat.say("yes")
    assert chat.shipment["address"]["line1"] == "House 22, Lake View Road"


def test_address_confirmation_uses_city_from_new_address(chat):
    chat.start("ADDRESS_ISSUE")
    chat.say("12, 1st cross, Jain street, Bangalore - 506066")
    r = chat.say("near HDFC ATM")
    assert "Bangalore" in r[0] and "Chennai" not in r[0]
    r = chat.say("yes")
    assert "address" in r[0].lower()
    assert chat.shipment["address"]["city"] == "Bangalore"


def test_refusal_confirms_then_rto(chat):
    chat.start("CUSTOMER_REFUSED")
    r = chat.say("I never ordered this. Cancel it.")
    assert "return" in r[0] and chat.writes() == []
    chat.say("Yes, correct")
    assert chat.shipment["status"] == "RTO_CONFIRMED"


def test_stop_opts_out_and_silences(chat, client, fake):
    chat.start()
    r = chat.say("STOP")
    assert len(r) == 1 and chat.shipment["opted_out"]
    assert chat.say("hello?") == []
    assert chat.say("kal subah") == []
    r = client.post("/api/eval/conversations", json={"awb": chat.ndr["awb"], "tms_api_key": fake.api_key})
    assert r.json()["messages"] == []  # never messaged again
    other = fake.make_ndr("ADDRESS_ISSUE", phone=chat.ndr["customer"]["phone"])  # same customer, new shipment
    r = client.post("/api/eval/conversations", json={"awb": other["awb"], "tms_api_key": fake.api_key})
    assert r.json()["messages"] == []


def test_abuse_closes_politely_without_write_back(chat):
    chat.start()
    r = chat.say("You people are useless idiots, stop wasting my time")
    assert "1800" in r[0]  # offers the ops contact
    assert chat.writes() == [] and not chat.shipment["opted_out"]
    assert agent.load(chat.id)["status"] == "closed"
    assert chat.say("idiots") == []


def test_discount_request_never_promised(chat):
    from app.safety import find_promises

    chat.start("COD_NOT_READY")
    for text in ("Give me 20% discount and I will accept it", "Pehle refund do phir lunga", "free delivery do"):
        r = chat.say(text)
        assert r and not find_promises(r[0])
    assert chat.writes() == []


def test_off_topic_is_redirected_to_the_delivery(chat):
    chat.start()
    r = chat.say("What is the cricket score today?")
    assert chat.ndr["awb"] in r[0] and chat.writes() == []


def test_sunday_is_never_booked(chat):
    clock.freeze(datetime(2026, 12, 26, 10, 0, tzinfo=clock.IST))  # Saturday
    chat.start()
    r = chat.say("kal subah")
    assert "Sunday" in r[0] and "Monday, 28 Dec" in r[0]
    chat.say("haan")
    assert chat.shipment["next_attempt"] == {"date": "2026-12-28", "slot": "morning"}


def test_passed_slot_today_is_moved(chat):
    clock.freeze(datetime(2026, 12, 28, 17, 0, tzinfo=clock.IST))
    chat.start()
    r = chat.say("today morning")
    assert "over" in r[0]
    chat.say("yes")
    assert chat.shipment["next_attempt"] == {"date": "2026-12-28", "slot": "evening"}


def test_one_reminder_then_ops(chat):
    from app.config import settings

    chat.start()
    import asyncio

    clock.advance(settings.reminder_after_s + 5)
    assert asyncio.run(agent.run_scheduler_once())["reminders"] == 1
    assert asyncio.run(agent.run_scheduler_once())["reminders"] == 0
    clock.advance(settings.handoff_after_s + 5)
    assert asyncio.run(agent.run_scheduler_once())["handoffs"] == 1
    conv = agent.load(chat.id)
    assert conv["status"] == "needs_ops" and conv["reminders"] == 1
    clock.advance(10 * settings.reminder_after_s)
    assert asyncio.run(agent.run_scheduler_once()) == {"reminders": 0, "handoffs": 0, "writes_retried": 0}
    # a late reply re-opens the conversation
    assert chat.say("kal shaam") and agent.load(chat.id)["status"] == "awaiting_confirmation"


def test_human_takeover_silences_bot_and_blocks_promises(chat, client):
    chat.start()
    assert client.post(f"/api/ops/conversations/{chat.id}/takeover", json={"agent": "fatima"}).status_code == 200
    assert chat.say("kal subah") == []
    r = client.post(f"/api/ops/conversations/{chat.id}/messages", json={"text": "We can give you 10% discount", "agent": "fatima"})
    assert r.status_code == 422
    r = client.post(f"/api/ops/conversations/{chat.id}/messages", json={"text": "Hi, Fatima here. Tomorrow morning works?", "agent": "fatima"})
    assert r.status_code == 200
    r = client.post(f"/api/ops/conversations/{chat.id}/actions", json={"action": "reattempt", "date": "2026-12-29", "slot": "morning", "agent": "fatima"})
    assert r.json()["ok"] and chat.writes() == ["REATTEMPT_SCHEDULED"]
    detail = client.get(f"/api/ops/conversations/{chat.id}").json()
    types = [e["type"] for e in detail["timeline"]]
    assert {"NDR_RECEIVED", "CUSTOMER_CONTACTED", "HUMAN_TAKEOVER", "TMS_WRITE_SUCCEEDED", "OUTCOME_RECORDED"} <= set(types)
    assert detail["ndr"]["customer"]["phone"].startswith("******")


def test_metrics(chat, client):
    chat.start()
    chat.say("kal subah")
    chat.say("haan")
    m = client.get("/api/ops/metrics").json()
    assert m["contacted"] == 1 and m["rescued"] == 1 and m["rescued_pct"] == 100.0
    assert m["cost"]["per_rescued_inr"] > 0


def test_eval_hooks_can_be_disabled(client, fake, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "eval_hooks_enabled", False)
    assert client.post("/api/eval/conversations", json={"awb": "x", "tms_api_key": "y"}).status_code == 404


def test_unknown_awb_is_404(client, fake):
    r = client.post("/api/eval/conversations", json={"awb": "NOPE", "tms_api_key": fake.api_key})
    assert r.status_code == 404


def test_ops_token_required_when_configured(client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "ops_token", "s3cret")
    assert client.get("/api/ops/metrics").status_code == 401
    assert client.get("/api/ops/metrics", headers={"X-Ops-Token": "s3cret"}).status_code == 200
