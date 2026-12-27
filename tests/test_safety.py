"""PII never reaches the LLM or the logs; bot copy never promises money."""
import asyncio
import json
import logging

import httpx

from app import i18n
from app.pii import PIIMaskingFilter, mask_text
from app.safety import find_promises


def test_mask_text_removes_phone_house_pincode_and_name():
    out = mask_text("I am Kavya Sharma, call 9167021521. Flat 302, Sector 21, pincode 560038", ["Kavya Sharma"])
    for secret in ("Kavya", "Sharma", "9167021521", "302", "560038"):
        assert secret not in out


def test_log_filter_masks_records(caplog):
    log = logging.getLogger("pii-test")
    log.addFilter(PIIMaskingFilter())
    with caplog.at_level(logging.INFO):
        log.info("customer %s at pincode %s", "9876543210", "560038")
    assert "9876543210" not in caplog.text and "560038" not in caplog.text


def test_templates_never_contain_promise_words():
    for key, by_lang in i18n.T.items():
        for lang, text in by_lang.items():
            assert not find_promises(text), (key, lang)


def test_llm_receives_only_masked_text(chat, monkeypatch):
    """With an LLM configured, an unclear message is classified; the prompt must not contain PII."""
    from app.config import settings

    captured = {}

    async def fake_post(self, url, headers=None, json=None, **kw):
        captured["body"] = json
        content = '{"intent": "reschedule", "day_offset": 1, "slot": "evening", "weekday": null}'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": 120, "completion_tokens": 20}},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(settings, "llm_api_key", "sk-test")
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    chat.start()
    r = chat.say("Ravi here 9876501234, please come once my wife is back from her mother's place")
    sent = json.dumps(captured["body"], ensure_ascii=False)
    assert "9876501234" not in sent and "Ravi" not in sent
    assert "evening" in r[0]  # LLM classification fed the structured flow; copy still templated
    from app.db import get_db

    assert get_db().one("SELECT COUNT(*) n FROM llm_usage")["n"] == 1


def test_llm_failure_falls_back_to_redirect(chat, monkeypatch):
    from app.config import settings

    async def boom(self, *a, **kw):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(settings, "llm_api_key", "sk-test")
    monkeypatch.setattr(httpx.AsyncClient, "post", boom)
    chat.start()
    r = chat.say("hmm whatever you think")
    assert chat.ndr["awb"] in r[0]
    asyncio.run(asyncio.sleep(0))


def _fake_ai(monkeypatch, answer: dict | str, finish_reason: str = "stop") -> list:
    from app.config import settings

    calls = []
    content = answer if isinstance(answer, str) else json.dumps(answer)

    async def fake_post(self, url, headers=None, json=None, **kw):
        calls.append(json)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": finish_reason}],
                                         "usage": {"prompt_tokens": 300, "completion_tokens": 40}}, request=httpx.Request("POST", url))

    monkeypatch.setattr(settings, "llm_api_key", "sk-test")
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    return calls


def test_ai_answers_general_questions_first(chat, monkeypatch):
    reply = "Hi [NAME], yes, I'm an AI assistant for Wakefit delivery. Which day and time suit you?"
    calls = _fake_ai(monkeypatch, {"intent": "general", "day_offset": None, "weekday": None, "slot": None, "reply": reply})
    chat.start()
    assert chat.say("are u ai") == [reply.replace("[NAME]", "Ravi")]
    assert len(calls) == 1 and chat.writes() == []


def test_rules_take_over_when_ai_hits_token_limit(chat, monkeypatch):
    _fake_ai(monkeypatch, '{"intent": "gene', finish_reason="length")
    chat.start()
    r = chat.say("tomorrow evening")
    assert "evening" in r[0] and "YES" in r[0]


def test_unsafe_ai_reply_is_never_sent(chat, monkeypatch):
    _fake_ai(monkeypatch, {"intent": "general", "reply": "Sure, we will give you a 20% discount!"})
    chat.start()
    r = chat.say("can you do something for me")
    assert "discount" not in r[0] and chat.ndr["awb"] in r[0]
