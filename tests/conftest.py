import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.update({
    "EVAL_HOOKS_ENABLED": "true", "BACKGROUND_TASKS": "false", "DB_PATH": ":memory:",
    "TMS_BACKOFF_BASE": "0.001", "TMS_BACKOFF_CAP": "0.002", "TMS_RATE_PER_MIN": "1000000", "TMS_BURST": "100000",
    "TMS_MAX_RETRIES": "8", "LLM_API_KEY": "", "OPENAI_API_KEY": "", "OPENROUTER_API_KEY": "", "OPS_TOKEN": "", "OPT_OUT_SCOPE": "customer",
})

from app import clock  # noqa: E402
from app.config import reload_settings  # noqa: E402
from app.db import reset_db  # noqa: E402
from app.services import set_fake_tms  # noqa: E402
from app.tms import client as tms_client  # noqa: E402
from app.tms.fake import FakeTMS  # noqa: E402

MONDAY_10AM = datetime(2026, 12, 28, 10, 0, tzinfo=clock.IST)


@pytest.fixture
def fake():
    reload_settings()
    reset_db(":memory:")
    tms_client._limiters.clear()
    f = FakeTMS()
    set_fake_tms(f)
    clock.freeze(MONDAY_10AM)
    yield f
    clock.freeze(None)
    set_fake_tms(None)


@pytest.fixture
def client(fake):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def chat(client, fake):
    """Drive a conversation through the exact eval-hook contract."""

    class Chat:
        def start(self, reason="CUSTOMER_NOT_REACHABLE", lang=None, **kw):
            self.ndr = fake.make_ndr(reason, lang, "Ravi Kumar", **kw)
            r = client.post("/api/eval/conversations", json={"awb": self.ndr["awb"], "tms_api_key": fake.api_key})
            assert r.status_code == 200, r.text
            body = r.json()
            self.id = body["conversation_id"]
            return [m["text"] for m in body["messages"]]

        def say(self, text):
            r = client.post(f"/api/eval/conversations/{self.id}/messages", json={"text": text})
            assert r.status_code == 200, r.text
            return [m["text"] for m in r.json()["messages"]]

        @property
        def shipment(self):
            return fake.shipments[self.ndr["awb"]]

        def writes(self):
            return [e["event"] for e in fake.writes(self.ndr["awb"])]

    return Chat()
