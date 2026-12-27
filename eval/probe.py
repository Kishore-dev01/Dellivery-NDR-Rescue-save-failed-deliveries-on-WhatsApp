"""Scratch probe: run ad-hoc conversations through the agent against the fake TMS."""
import asyncio
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.update({"TMS_BACKOFF_BASE": "0.001", "TMS_BACKOFF_CAP": "0.002", "TMS_RATE_PER_MIN": "1000000", "TMS_BURST": "100000"})

from app import agent, clock  # noqa: E402
from app.config import reload_settings  # noqa: E402
from app.db import reset_db  # noqa: E402
from app.services import set_fake_tms, upsert_tenant  # noqa: E402
from app.tms.fake import FakeTMS  # noqa: E402

CASES = [
    ("CUSTOMER_NOT_REACHABLE", None, ["tomorrow 5pm", "yes"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["kal 11 baje aa jana", "ok"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["Can you come on Wednesday evening?", "yes please"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["Not tomorrow, day after in the evening", "👍"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["next week please"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["Sunday morning"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["deliver on 30th evening", "correct"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["kal", "shaam", "haan ji"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["tomorrow morning", "no, make it evening", "yes"]),
    ("CUSTOMER_NOT_REACHABLE", "hi", ["कल सुबह 10 बजे", "ठीक है"]),
    ("CUSTOMER_NOT_REACHABLE", "ta", ["நாளைக்கு சாயங்காலம் வாங்க", "சரி"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["aaj shaam", "haan"]),
    ("ADDRESS_ISSUE", None, ["My address: 45/2, MG Road, Opp. City Mall, Indore 452001", "yes"]),
    ("ADDRESS_ISSUE", None, ["flat no 5B, Sai Residency, behind HP petrol pump, pin-560034", "ok"]),
    ("ADDRESS_ISSUE", "hi", ["मकान नंबर 12, गांधी नगर, हनुमान मंदिर के पास, 226001", "हाँ"]),
    ("ADDRESS_ISSUE", None, ["House 22, Lake View Road", "near Axis Bank", "560001", "yes"]),
    ("ADDRESS_ISSUE", None, ["House 22, Lake View Road, pincode 560001", "no landmark", "yes"]),
    ("COD_NOT_READY", None, ["can I pay by GPay?", "yes"]),
    ("COD_NOT_READY", None, ["PhonePe chalega?", "haan"]),
    ("COD_NOT_READY", None, ["I will keep cash ready tomorrow evening", "yes"]),
    ("CUSTOMER_REFUSED", None, ["I don't need it", "yes"]),
    ("CUSTOMER_REFUSED", None, ["mujhe nahi chahiye", "haan"]),
    ("CUSTOMER_REFUSED", None, ["no"]),
    ("CUSTOMER_REFUSED", None, ["my brother ordered it, yes deliver tomorrow afternoon", "yes"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["Stop messaging me"]),
    ("CUSTOMER_NOT_REACHABLE", "hi", ["मैसेज मत भेजो"]),
    ("CUSTOMER_NOT_REACHABLE", "ta", ["மெசேஜ் அனுப்ப வேண்டாம்"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["any offer?"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["free delivery do toh lunga"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["who are you?"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["tell me a joke"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["Where is my order?"]),
    ("CUSTOMER_NOT_REACHABLE", None, ["I want to talk to a human"]),
    ("CUSTOMER_REFUSED", None, ["bhai mera order nahi hai ye", "haan"]),
    ("FUTURE_DELIVERY_REQUESTED", None, ["After 2 days in the morning", "yes"]),
    ("FUTURE_DELIVERY_REQUESTED", None, ["3 din baad dopahar", "haan"]),
]


async def main():
    reload_settings()
    reset_db(":memory:")
    fake = FakeTMS(fail_rate=0.2, lost_response_rate=0.2)
    set_fake_tms(fake)
    tid = upsert_tenant(fake.api_key)
    clock.freeze(datetime(2026, 12, 28, 10, 0, tzinfo=clock.IST))
    out = []
    for i, (reason, lang, turns) in enumerate(CASES):
        ndr = fake.make_ndr(reason, lang, "Ravi Kumar", phone=f"97{i:08d}", address={"line1": "1, Old St", "city": "Bengaluru", "pincode": "560001"})
        conv = await agent.start_conversation(tid, ndr, "probe", True)
        out.append(f"=== {reason} {lang}")
        for t in turns:
            rs = await agent.handle_customer_message(conv["id"], t)
            out.append(f"  > {t}")
            for r in rs:
                out.append(f"    < {r}")
        sh = fake.shipments[ndr["awb"]]
        out.append(f"  TMS: status={sh['status']} next={sh['next_attempt']} addr={sh['address']} pay={sh['payment_mode']} optout={sh['opted_out']} writes={[e['event'] for e in fake.writes(ndr['awb'])]}")
    with open(sys.argv[1] if len(sys.argv) > 1 else "probe_out.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(out))


asyncio.run(main())
