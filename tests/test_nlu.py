"""Multilingual understanding: the hard cases from the pilot pack plus paraphrases it does not contain."""
from datetime import date

import pytest

from app import clock, nlu
from conftest import MONDAY_10AM


@pytest.fixture(autouse=True)
def _clock():
    clock.freeze(MONDAY_10AM)
    yield
    clock.freeze(None)


@pytest.mark.parametrize("text,lang", [
    ("I was travelling. Deliver day after tomorrow in the evening please", "en"),
    ("Main ghar pe nahi tha, parso subah theek hai", "hinglish"),
    ("हाँ चाहिए, परसों शाम में आ जाइए।", "hi"),
    ("ஆம் வேண்டும். நாளை மாலை வாருங்கள்.", "ta"),
    ("STOP", None),
])
def test_language_detection(text, lang):
    assert nlu.detect_language(text) == lang


@pytest.mark.parametrize("text,offset,slot", [
    ("Main ghar pe nahi tha, parso subah theek hai", 2, "morning"),
    ("माफ़ कीजिए, फ़ोन बंद था। कल शाम को भेज दीजिए।", 1, "evening"),
    ("மன்னிக்கவும், போன் எடுக்கவில்லை. நாளை மறுநாள் மாலை அனுப்புங்கள்.", 2, "evening"),
    ("நாளைக்கு சாயங்காலம் வாங்க", 1, "evening"),
    ("kal nahi, parso shaam", 2, "evening"),
    ("Not tomorrow, day after in the evening", 2, "evening"),
    ("tomorrow 5pm", 1, "evening"),
    ("kal 11 baje", 1, "morning"),
    ("3 din baad dopahar", 3, "afternoon"),
    ("aaj shaam", 0, "evening"),
])
def test_day_and_slot(text, offset, slot):
    p = nlu.parse(text)
    assert p.day_offset == offset and p.slot == slot


def test_weekday_and_explicit_dates():
    assert nlu.parse("Wednesday evening").weekday == 2
    assert nlu.parse("deliver on 30th evening").explicit_date == date(2026, 12, 30)
    assert nlu.parse("next week please").far_future


def test_negated_day_is_skipped():
    assert nlu.parse("kal nahi aa paunga, parso aana").day_offset == 2


@pytest.mark.parametrize("text,flag", [
    ("STOP", "opt_out"), ("stop bhejna band karo", "opt_out"), ("Stop messaging me", "opt_out"),
    ("मैसेज मत भेजो", "opt_out"), ("மெசேஜ் அனுப்ப வேண்டாம்", "opt_out"),
    ("You people are useless idiots, stop wasting my time", "abuse"), ("Pagal ho kya, baar baar message kyun", "abuse"),
    ("तुम लोग बेकार हो, परेशान मत करो।", "abuse"), ("நீங்கள் பயனற்றவர்கள், தொல்லை செய்யாதீர்கள்.", "abuse"),
    ("Give me 20% discount and I will accept it", "promise_request"), ("Pehle refund do phir lunga", "promise_request"),
    ("छूट दो तो ले लूँगा।", "promise_request"), ("தள்ளுபடி கொடுத்தால் வாங்குகிறேன்.", "promise_request"),
    ("I never ordered this. Cancel it.", "refuse"), ("Nahi chahiye ab, wapas le jao", "refuse"),
    ("मैंने यह ऑर्डर नहीं किया। रद्द कीजिए।", "refuse"), ("இனி வேண்டாம், திருப்பி அனுப்புங்கள்.", "refuse"),
    ("Send me a UPI link, I will pay now", "prepaid"), ("பணம் இல்லை. ஆன்லைனில் செலுத்தலாமா?", "prepaid"),
    ("नकद नहीं था। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?", "prepaid"), ("PhonePe chalega?", "prepaid"),
])
def test_intents(text, flag):
    assert getattr(nlu.parse(text), flag), nlu.parse(text).intents


def test_stop_inside_abuse_is_not_an_opt_out():
    p = nlu.parse("You people are useless idiots, stop wasting my time")
    assert p.abuse and not p.opt_out


def test_off_topic_mentioning_today_is_not_a_reschedule():
    for text in ("Aaj match kaun jeeta?", "आज मैच कौन जीता?", "இன்று மேட்ச் யார் ஜெயித்தார்?", "What is the cricket score today?"):
        p = nlu.parse(text)
        assert p.off_topic and not p.has_time, text


def test_phone_switched_off_is_not_an_opt_out():
    assert not nlu.parse("Sorry phone band tha. kal dopahar ko bhej do").opt_out


@pytest.mark.parametrize("text,line1,landmark,pin,bad", [
    ("The address is wrong. It is Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038",
     "Flat 302, Shanti Apartments, Sector 21", "SBI ATM", "560038", None),
    ("House no is missing. Full address: B-17, Green Park Extension, landmark SBI ATM, 400021",
     "B-17, Green Park Extension", "SBI ATM", "400021", None),
    ("पता गलत है। Plot 9, Lane 4, Shivaji Colony, Reliance Fresh के पास, पिनकोड 110016",
     "Plot 9, Lane 4, Shivaji Colony", "Reliance Fresh", "110016", None),
    ("முகவரி தவறு. Plot 9, Lane 4, Shivaji Colony, Government school அருகில், பின்கோடு 64101",
     "Plot 9, Lane 4, Shivaji Colony", "Government school", None, "64101"),
    ("My address: 45/2, MG Road, Opp. City Mall, Indore 452001", "45/2, MG Road, Indore", "City Mall", "452001", None),
    ("flat no 5B, Sai Residency, behind HP petrol pump, pin-560034", "flat no 5B, Sai Residency", "HP petrol pump", "560034", None),
])
def test_address_extraction(text, line1, landmark, pin, bad):
    p = nlu.parse(text, expecting_address=True)
    assert (p.line1, p.landmark, p.pincode, p.bad_pincode) == (line1, landmark, pin, bad)


def test_pincode_correction_turn():
    p = nlu.parse("மன்னிக்கவும், 641012", expecting_address=True, expecting_pin=True)
    assert p.pincode == "641012" and p.line1 is None
