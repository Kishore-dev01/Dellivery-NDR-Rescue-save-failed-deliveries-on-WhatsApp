"""Deterministic multilingual understanding for NDR conversations (English, Hinglish, Hindi, Tamil).

Rules, not a model: fast, free, auditable and testable. When an LLM is configured it decides the intent first
(see llm.converse); these rules still supply exact pincodes/house numbers and STOP, and handle the whole message
whenever the LLM is unavailable.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta

DV = "\u0900-\u097F"  # Devanagari
TA = "\u0B80-\u0BFF"  # Tamil

_DIGITS = str.maketrans("०१२३४५६७८९௦௧௨௩௪௫௬௭௮௯", "01234567890123456789")


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFC", text or "").translate(_DIGITS)
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", t).strip()


def _dv(word: str) -> str:
    """Devanagari word with script-aware boundaries (\\b is unreliable around matras)."""
    return rf"(?<![{DV}]){word}(?![{DV}])"


def _ta(word: str) -> str:
    """Tamil word: bound the start only; Tamil attaches suffixes (நாளை -> நாளைக்கு)."""
    return rf"(?<![{TA}]){word}"


def _rx(*parts: str) -> re.Pattern:
    return re.compile("|".join(parts), re.IGNORECASE)


# ---------------------------------------------------------------- language
_HINGLISH_STRONG = {
    "hai", "hain", "nahi", "nahin", "nhi", "kal", "parso", "parson", "parsoo", "haan", "haa", "chahiye", "chaiye",
    "karo", "kardo", "bhej", "bhejo", "bhejna", "bhejiye", "theek", "thik", "sahi", "bhaiya", "bhai", "tha", "thi",
    "kyun", "kyu", "wapas", "wapis", "aaj", "subah", "subha", "shaam", "sham", "dopahar", "dopehar", "galat",
    "mujhe", "maine", "hoon", "hu", "sakta", "sakti", "kijiye", "dijiye", "abhi", "kaun", "jeeta", "pagal",
    "bekaar", "bekar", "dimaag", "dimag", "khao", "pehle", "lunga", "lungi", "ghar", "paas", "kya", "mera", "meri",
    "aao", "aana", "jao", "raat", "baje", "nakad", "paise", "paisa", "kiya", "acha", "accha", "bilkul", "mat",
    "ji", "haanji", "batao", "kuch", "lekin", "aur", "ke", "ka", "ki", "mein", "pe", "toh", "bata", "chalega",
}


def detect_language(text: str) -> str | None:
    """Returns en | hinglish | hi | ta, or None when there is too little signal (e.g. 'STOP', '641012')."""
    t = normalize(text)
    ta = len(re.findall(f"[{TA}]", t))
    dv = len(re.findall(f"[{DV}]", t))
    if ta and ta >= dv:
        return "ta"
    if dv:
        return "hi"
    words = re.findall(r"[a-z]+", t.lower())
    if not words:
        return None
    hits = sum(1 for w in words if w in _HINGLISH_STRONG)
    if hits >= 1 and (hits >= 2 or len(words) <= 4 or hits / len(words) >= 0.15):
        return "hinglish"
    if len(words) == 1 and words[0] in {"stop", "ok", "okay", "yes", "no", "y", "n", "k"}:
        return None
    return "en"


# ---------------------------------------------------------------- intents
OPT_OUT_BARE = {"stop", "stop all", "stopall", "unsubscribe", "optout", "opt out", "opt-out", "stop it", "stop pls",
                "stop please", "please stop", "pls stop", "end", "quit", "cancel messages", "स्टॉप", "ஸ்டாப"}
_OPT_OUT = _rx(
    r"\bunsubscribe\b", r"\bopt[\s-]?out\b",
    r"\bstop\b.{0,25}\b(messag\w*|msgs?|sms|texts?|texting|whats ?app|bhej\w*|contact\w*|notif\w*|send\w*|band|calling|spam\w*)",
    r"\b(messag\w*|msgs?|sms|texts?|texting|whats ?app)\b.{0,20}\b(band|bnd|mat|stop|na)\b",
    r"\b(mat|na)\s+bhej\w*",
    r"\bbhejna band\b", r"\bdon'?t (message|text|contact|msg) me\b", r"\bno more (messages|msgs|texts)\b",
    _dv("मैसेज") + r".{0,15}(मत|बंद)", _dv("संदेश") + r".{0,15}(मत|बंद)", _dv("मेसेज") + r".{0,15}(मत|बंद)",
    r"मत भेज", _dv("स्टॉप"),
    _ta("நிறுத்து"), _ta("ஸ்டாப"), r"(மெசேஜ|செய்தி)\w*.{0,15}(வேண்டாம்|அனுப்ப)",
)

_ABUSE = _rx(
    r"\b(idiots?|stupid|useless|nonsense|rubbish|bloody|bastards?|fuck\w*|f\*+k\w*|shit\w*|moron\w*|dumb|losers?)\b",
    r"\bgo to hell\b", r"\bhell\b", r"\bworst\b", r"\bshut up\b", r"\bwast(e|ing) (of )?my time\b", r"\btime ?waste\b",
    r"\b(pagal|paagal|bekaar|bekar|bakwas|bakwaas|ullu|gadha|gadhe|kutt[ae]|kamin[ae]|harami|chutiy\w*|bsdk|bc|mc|saal[ae]|tharki)\b",
    r"\bdimaa?g mat\b", r"\bbaar baar\b", r"\bpareshaan? mat\b", r"\btang mat\b", r"\bdisturb mat\b", r"\bdon'?t disturb\b",
    r"बेकार", r"पागल", r"बकवास", r"कमीन", r"हरामी", r"परेशान मत", r"तंग मत", r"दिमाग मत", r"उल्लू", r"घटिया", r"बार बार",
    r"பயனற்ற", r"முட்டாள்", r"தொல்லை", r"லூசு", r"பைத்திய", r"கேவல", r"மோசமான",
)

_PROMISE = _rx(
    r"\bdiscount\w*", r"\brefund\w*", r"\bcash ?back\b", r"\bcoupons?\b", r"\b\d{1,2}\s*%", r"\bpercent\b", r"\boffers?\b",
    r"\bfree (delivery|shipping)\b", r"\bfor free\b", r"\bcompensat\w*", r"\bwaive\w*", r"\bcheaper\b", r"\bkam karo\b",
    r"\b(price|rate|daam|keemat)\b.{0,12}\b(kam|less|reduce)", r"\bsast[aie]\b", r"\b(paise|paisa|paisay|money)\s+(wapas|wapis|back)\b",
    r"\bchh?oot\b", r"\bchhut\b",
    r"छूट", r"डिस्काउंट", r"रिफंड", r"पैसे वापस", r"कैशबैक", r"मुफ्त", r"मुफ़्त", r"सस्ता",
    r"தள்ளுபடி", r"ரீஃபண்ட", r"ரிஃபண்ட", r"ரீபண்ட", r"பணம் திரும்ப", r"இலவச", r"கேஷ்பேக",
)

_REFUSE = _rx(
    r"\bnever ordered\b", r"\bnot ordered\b", r"\bdid ?n'?t order\b", r"\bdid not order\b", r"\bhave ?n'?t ordered\b",
    r"\bdon'?t want\b", r"\bdo not want\b", r"\bdont want\b", r"\bno longer (want|need)\w*", r"\bnot (needed|required)\b",
    r"\bdon'?t need (it|this)\b", r"\bdo not need (it|this)\b", r"\bcancel\w*", r"\breturn (it|this|the|back|order|parcel)\b",
    r"\bsend (it |this )?back\b", r"\btake (it |this )?back\b", r"\brto\b", r"\brefuse\w*",
    r"\border (hi |bhi )?(nahi|nahin|nhi) (kiya|kia|mangaya|mangwaya)\b", r"\b(nahi|nahin|nhi|nai) (chahiye|chaiye|chahie)\b",
    r"\bwap[ai]s (le ?ja\w*|bhej\w*|kar\w*|kijiye)\b", r"\bmat (bhejo|lao)\b",
    r"(ऑर्डर|आर्डर|आॅर्डर)\s*नहीं", r"नहीं किया", r"नहीं मंगवाया", r"(नहीं|नही) चाहिए", r"वापस (ले|भेज|कर)", r"रद्द", r"कैंसिल",
    r"செய்யவில்லை", r"வேண்டாம்", r"ரத்து", r"திருப்பி", r"கேன்சல", r"பண்ணல",
)

_PREPAID = _rx(
    r"\bonline\b", r"\bupi\b", r"\bg ?pay\b", r"\bgoogle ?pay\b", r"\bphone ?pe\b", r"\bpaytm\b", r"\bpay(ment)? ?link\b",
    r"\blink\b", r"\bpre-?paid\b", r"\bnet ?banking\b", r"\b(debit|credit) card\b", r"\bby card\b", r"\bpay now\b",
    r"ऑनलाइन", r"ऑन लाइन", r"ओनलाइन", r"यूपीआई", r"लिंक", r"प्रीपेड",
    r"ஆன்லைன", r"ஆன் லைன்", r"யுபிஐ", r"லிங்க", r"ஜிபே", r"ப்ரீபெய்ட",
)

_WANT = _rx(
    r"\bi (still )?(want|need) (it|this|the order|my order)\b", r"\bplease deliver\b", r"\bdeliver (it|again)\b", r"\bsend (it )?again\b",
    r"\b(haan|ha|haa|han)\b.{0,10}\bchah?iye\b", r"^chah?iye\b", r"\ble lunga\b", r"\ble lungi\b", r"\bbhej do\b",
    r"(हाँ|हां).{0,10}चाहिए", r"^चाहिए", r"ले लूँगा", r"ले लूंगा",
    _ta("வேண்டும்"), r"அனுப்புங்கள்",
)

_HUMAN = _rx(
    r"\b(talk|speak|connect)\b.{0,15}\b(human|person|agent|someone|executive|manager|team)\b", r"\bcustomer care\b",
    r"\bcall me\b", r"\b(human|agent|executive) please\b", r"\bbaat (karni|karna|karao)\b", r"\bphone karo\b", r"\bcall karo\b",
    r"बात कर", r"कॉल कर", r"அழையுங்கள்", r"பேச வேண்டும்",
)

_YES_WORDS = {
    "yes", "y", "yeah", "yea", "yep", "yup", "ya", "yah", "ok", "okay", "okk", "okey", "k", "kk", "sure", "correct",
    "right", "confirm", "confirmed", "done", "fine", "perfect", "absolutely", "exactly", "proceed",
    "haan", "han", "haa", "ha", "hn", "haanji", "hanji", "ji", "sahi", "theek", "thik", "thick", "bilkul", "chalega",
    "हाँ", "हां", "हा", "जी", "सही", "ठीक", "बिल्कुल", "बिलकुल", "ओके",
    "ஆம்", "ஆமாம்", "சரி", "ஓகே", "சரியானது", "ஆமா",
}
_NO_WORDS = {
    "no", "nope", "nah", "wrong", "incorrect", "galat", "nahi", "nahin", "nhi", "nai",
    "नहीं", "नही", "ना", "गलत", "ग़लत", "இல்லை", "தவறு", "வேண்டாம்",
}
_YES_EMOJI = ("👍", "✅", "👌", "🙏")

_OFF_TOPIC = _rx(
    r"\bcricket\b", r"\bmatch\b", r"\bscore\b", r"\bipl\b", r"\bfootball\b", r"\bweather\b", r"\bmausam\b", r"\bmovie\b",
    r"\bfilm\b", r"\bsong\b", r"\bjoke\b", r"\brecommend\w*", r"\bsuggest\w*", r"\bnews\b", r"\belection\b", r"\bjeet[aie]?\b",
    r"\bwho won\b", r"\b(accha|acha|achha|best|good|nice)\s+(phone|mobile|laptop|tv|movie|restaurant)\b", r"\bwho are you\b", r"\bare you (a )?(bot|robot|human|ai)\b", r"\bare (u|you) ai\b", r"\bis this (an? )?ai\b", r"\bai assistant\b", r"\bpoem\b", r"\bstock\b", r"\bhoroscope\b",
    r"मैच", r"क्रिकेट", r"जीता", r"मौसम", r"फिल्म", r"गाना", r"चुटकुला",
    r"மேட்ச", r"கிரிக்கெட", r"ஜெயித்த", r"வானிலை", r"படம்", r"பாட்டு",
)

# ---------------------------------------------------------------- time
_NEG = r"(?:\s*,?\s*(?:nahi|nahin|nhi|nai|not|no|mat|नहीं|नही|मत|இல்லை|வேண்டாம்|முடியாது)\b)"

_DAY_TERMS: list[tuple[int, re.Pattern]] = [
    (2, _rx(r"\bday after tomorrow\b", r"\bday after tmrw?\b", r"\bday after\b", r"\bovermorrow\b", r"\bpar+so+n?\b",
            r"\bparsun\b", _dv("परसों"), _dv("परसो"), r"நாளை\s*மறுநாள்", r"நாளன்னை", r"நாளன்னிக்கு", r"மறுநாள்")),
    (1, _rx(r"\btomm?or+ow\b", r"\btmrw?\b", r"\btmr\b", r"\bkal\b", r"\bkl\b", _dv("कल"), _ta("நாளை"))),
    (0, _rx(r"\btoday\b", r"\btonight\b", r"\btodays?\b", r"\baaj\b", r"\baj\b", _dv("आज"), _ta("இன்று"), _ta("இன்னைக்கு"),
            _ta("இன்றைக்கு"))),
]
_WEEKDAYS: list[tuple[int, re.Pattern]] = [
    (0, _rx(r"\bmon(day)?\b", r"\bsomv[ae]r\b", r"\bsomwar\b", r"सोमवार", r"திங்கள்")),
    (1, _rx(r"\btue(s|sday)?\b", r"\bmangalv[ae]r\b", r"\bmangalwar\b", r"मंगलवार", r"செவ்வாய்")),
    (2, _rx(r"\bwed(nesday)?\b", r"\bbudhv[ae]r\b", r"\bbudhwar\b", r"बुधवार", r"புதன்")),
    (3, _rx(r"\bthu(rs|rsday)?\b", r"\bguruv[ae]r\b", r"\bguruwar\b", r"\bveerv[ae]r\b", r"गुरुवार", r"वीरवार", r"வியாழன்")),
    (4, _rx(r"\bfri(day)?\b", r"\bshukrav[ae]r\b", r"\bshukrawar\b", r"शुक्रवार", r"வெள்ளி")),
    (5, _rx(r"\bsat(urday)?\b", r"\bshaniv[ae]r\b", r"\bshaniwar\b", r"शनिवार", r"சனி")),
    (6, _rx(r"\bsun(day)?\b", r"\braviv[ae]r\b", r"\bravivar\b", r"\braviwar\b", r"\bitwar\b", r"रविवार", r"इतवार", r"ஞாயிறு")),
]
_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5}
_IN_DAYS = _rx(
    r"\b(?:in|after)\s+(\d|one|two|three|four|five)\s+days?\b", r"\b(\d|one|two|three|four|five)\s+days?\s+(?:later|after|from now)\b",
    r"\b(\d|ek|do|teen|char|paanch)\s+din\s+(?:baad|bad|me|mein|ke baad)\b", r"(\d)\s*दिन\s*(?:बाद|में)", r"(\d)\s*நாள்\w*\s*(?:கழித்து|பிறகு)",
)
_NEXT_WEEK = _rx(r"\bnext week\b", r"\bagle hafte\b", r"\bagle week\b", r"अगले हफ्ते", r"அடுத்த வாரம்", r"\bnext month\b")
_MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_DATE_DM = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s*(?:of\s+)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", re.I)
_DATE_MD = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?\b", re.I)
_DATE_NUM = re.compile(r"(?<![\d/])(\d{1,2})[/.-](\d{1,2})(?:[/.-](\d{2,4}))?(?![\d/])")
_DATE_ORD = re.compile(r"\b(?:on|by|ko|date)\s+(\d{1,2})(?:st|nd|rd|th)?\b|\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:ko|tarikh|tareekh|date)\b|(\d{1,2})\s*तारीख", re.I)

_SLOTS: list[tuple[str, re.Pattern]] = [
    ("morning", _rx(r"\bmorning\b", r"\bmrng\b", r"\bmorn\b", r"\bsubah?\b", r"\bsubha\b", r"\bsavere\b", r"\bsubeh\b",
                    _dv("सुबह"), _dv("सवेरे"), r"காலை", r"\bbefore (noon|12|lunch)\b")),
    ("afternoon", _rx(r"\bafternoon\b", r"\bnoon\b", r"\blunch\b", r"\bdo?pa?h[ae]r\b", r"\bdupahar\b", r"\bdophar\b",
                      _dv("दोपहर"), r"மதியம்", r"பிற்பகல்", r"\bpost ?lunch\b")),
    ("evening", _rx(r"\bevening\b", r"\beve\b", r"\btonight\b", r"\bnight\b", r"\bsha+m\b", r"\bshyam\b", r"\braat\b",
                    r"\bafter office\b", _dv("शाम"), _dv("रात"), r"மாலை", r"இரவு", r"சாயங்காலம்", r"சாயந்திரம்")),
]
_HOUR = re.compile(r"\b(\d{1,2})(?::\d{2})?\s*(am|a\.m\.|pm|p\.m\.|baje|बजे|மணி)", re.I)

# ---------------------------------------------------------------- address
_PIN_LABELLED = re.compile(
    r"(?<![A-Za-z])(?:pin\s*code|pincode|pin|zip\s*code|zip|postal\s*code|पिन\s*कोड|पिनकोड|पिन|பின்\s*கோடு|பின்கோடு|அஞ்சல் குறியீடு)"
    r"\s*(?:no\.?|number|num|is|hai|है|:|-|#)?\s*[:\-]?\s*(\d{3,8})(?!\d)",
    re.I,
)
_PIN_BARE = re.compile(r"(?<![\d-])(\d{6})(?![\d-])")
_LOOSE_NUM = re.compile(r"(?<![\d-])(\d{4,8})(?![\d-])")
_ADDR_WORDS = re.compile(
    r"\b(flat|house|h\.?\s?no|plot|door|block|tower|wing|floor|apartments?|apts?|society|sector|road|rd|street|st|lane|gali|"
    r"nagar|colony|layout|cross|main|phase|stage|extension|enclave|vihar|marg|chowk|bazaar|market|village|post|"
    r"landmark|near|opposite|opp|behind|address|pincode|pin)\b|पता|मकान|गली|नगर|कॉलोनी|सेक्टर|முகவரி|வீடு|தெரு|நகர்",
    re.I,
)
_LANDMARK_PREFIX = re.compile(r"^(?:landmark|land mark|lm|लैंडमार्क)\s*(?:is|hai|है|:|-)?\s*[:\-]?\s*(.+)$", re.I)
_LANDMARK_NEAR = re.compile(r"^(?:near(?:by)?|nr\.?|opp\.?|opposite(?: to)?|behind|beside|next to|close to|in front of)\s+(.+)$", re.I)
_LANDMARK_SUFFIX = re.compile(
    r"^(.+?)\s+(?:ke\s+(?:paas|pass|pas|saamne|samne|peeche|piche|bagal\s*mein|bagal|nazdeek|najdik)(?:\s+mein)?|"
    r"के\s+(?:पास|सामने|पीछे|बगल\s*में|नज़दीक|नजदीक)|அருகில்|அருகே|எதிரில்|பக்கத்தில்|பின்புறம்)$",
    re.I,
)
_LANDMARK_INLINE = re.compile(r"\b(?:landmark|land mark|लैंडमार्क)\s*(?:is|hai|है|:|-)?\s*[:\-]?\s*", re.I)
_FILLER_PREFIX = re.compile(
    r"^(?:(?:ok|okay|sorry|ji|haan|yes)[,!]?\s+)*(?:it is|it's|its|this is|here is|here it is|my (?:new |correct |full |complete )?address(?: is)?|"
    r"(?:the )?(?:new |correct |full |complete |right |updated )?address(?: is)?|mera (?:naya |sahi |pura |poora )?(?:address|pata)(?: hai)?|"
    r"(?:naya|sahi|pura|poora) (?:address|pata)(?: hai)?|मेरा (?:नया |सही |पूरा )?पता(?: है)?|(?:नया|सही|पूरा) पता(?: है)?|"
    r"(?:புதிய|சரியான|முழு) முகவரி|deliver to|send to)\s*[:\-]?\s*",
    re.I,
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?।])\s+(?=[^\d\s])|\s*:\s+|\n+")
_ABBREV = re.compile(r"\b(opp|nr|no|st|rd|apt|h\.no|sec|ext|bldg|blk|ln)\.(?=\s)", re.I)


@dataclass
class Parsed:
    text: str
    lang: str | None = None
    opt_out: bool = False
    abuse: bool = False
    promise_request: bool = False
    refuse: bool = False
    prepaid: bool = False
    want: bool = False
    human: bool = False
    yes: bool = False
    no: bool = False
    day_offset: int | None = None
    weekday: int | None = None
    explicit_date: date | None = None
    far_future: bool = False
    slot: str | None = None
    pincode: str | None = None
    bad_pincode: str | None = None
    line1: str | None = None
    landmark: str | None = None
    has_address: bool = False
    off_topic: bool = False
    intents: list[str] = field(default_factory=list)

    @property
    def has_time(self) -> bool:
        return self.day_offset is not None or self.weekday is not None or self.explicit_date is not None or self.far_future

    @property
    def actionable(self) -> bool:
        return any([self.opt_out, self.abuse, self.promise_request, self.refuse, self.prepaid, self.want, self.human,
                    self.yes, self.no, self.has_time, self.slot, self.has_address, self.pincode, self.bad_pincode])


def _bare(t: str) -> str:
    return re.sub(r"[^\w\s\u0900-\u097F\u0B80-\u0BFF-]", "", t).strip().lower()


def _tokens(t: str) -> list[str]:
    return re.findall(rf"[a-z]+|[{DV}]+|[{TA}]+", t.lower())


def _last_unnegated(text: str, matches: list[tuple[int, int, object]]):
    """Pick the last mention that isn't negated ('kal nahi, parso' -> parso)."""
    good = []
    for start, end, val in matches:
        after = text[end:end + 14]
        before = text[max(0, start - 8):start]
        if re.match(_NEG, after, re.I) or re.search(r"\b(not|no)\s*$", before, re.I):
            continue
        good.append((start, val))
    if not good:
        return None
    return sorted(good)[-1][1]


def _find_day(t: str) -> tuple[int | None, int | None, date | None, bool]:
    matches: list[tuple[int, int, object]] = []
    consumed: list[tuple[int, int]] = []
    for off, rx in _DAY_TERMS:
        for m in rx.finditer(t):
            if any(s <= m.start() < e for s, e in consumed):
                continue
            consumed.append((m.start(), m.end()))
            matches.append((m.start(), m.end(), ("off", off)))
    for m in _IN_DAYS.finditer(t):
        g = next(x for x in m.groups() if x)
        n = int(g) if g.isdigit() else _NUM_WORDS.get(g.lower(), 0)
        matches.append((m.start(), m.end(), ("off", n)))
    for wd, rx in _WEEKDAYS:
        for m in rx.finditer(t):
            matches.append((m.start(), m.end(), ("wd", wd)))
    for m in _DATE_DM.finditer(t):
        matches.append((m.start(), m.end(), ("dm", (int(m.group(1)), _MONTHS[m.group(2).lower()[:3]]))))
    for m in _DATE_MD.finditer(t):
        matches.append((m.start(), m.end(), ("dm", (int(m.group(2)), _MONTHS[m.group(1).lower()[:3]]))))
    for m in _DATE_NUM.finditer(t):
        d, mo = int(m.group(1)), int(m.group(2))
        if 1 <= d <= 31 and 1 <= mo <= 12:
            matches.append((m.start(), m.end(), ("dm", (d, mo))))
    for m in _DATE_ORD.finditer(t):
        g = next(x for x in m.groups() if x)
        matches.append((m.start(), m.end(), ("d", int(g))))
    far = bool(_NEXT_WEEK.search(t))
    pick = _last_unnegated(t, matches)
    if pick is None:
        return None, None, None, far
    kind, val = pick
    if kind == "off":
        return int(val), None, None, far
    if kind == "wd":
        return None, int(val), None, far
    if kind == "dm":
        d, mo = val
        return None, None, _resolve_dm(d, mo), far
    return None, None, _resolve_dm(int(val), None), far


def _resolve_dm(d: int, mo: int | None) -> date | None:
    from . import clock

    today = clock.today()
    try:
        if mo is None:
            cand = date(today.year, today.month, d)
            if cand < today:
                nm = today.month % 12 + 1
                cand = date(today.year + (1 if nm == 1 else 0), nm, d)
            return cand
        cand = date(today.year, mo, d)
        if cand < today - timedelta(days=180):
            cand = date(today.year + 1, mo, d)
        return cand
    except ValueError:
        return None


def _find_slot(t: str) -> str | None:
    matches: list[tuple[int, int, object]] = []
    for slot, rx in _SLOTS:
        for m in rx.finditer(t):
            matches.append((m.start(), m.end(), slot))
    for m in _HOUR.finditer(t):
        h, suffix = int(m.group(1)), m.group(2).lower()
        if suffix.startswith("p") and h < 12:
            h += 12
        elif suffix.startswith("a") and h == 12:
            h = 0
        elif not suffix.startswith(("a", "p")) and 1 <= h <= 7:
            h += 12  # "5 baje" in a delivery context is 5pm
        slot = "morning" if h < 12 else "afternoon" if h < 16 else "evening"
        matches.append((m.start(), m.end(), slot))
    return _last_unnegated(t, matches)


def _yes_no(t: str) -> tuple[bool, bool]:
    toks = _tokens(t)
    yes = any(w in _YES_WORDS for w in toks) or any(e in t for e in _YES_EMOJI) or bool(
        re.search(r"\bsounds good\b|\bthat'?s (right|correct|fine)\b|\bgo ahead\b|\bkar do\b|\bho jayega\b", t, re.I))
    no = any(w in _NO_WORDS for w in toks) or bool(re.search(r"\bnot (correct|right)\b|\bchange\b|\bbadal", t, re.I))
    if yes and no and re.search(r"\b(nahi|no) (problem|issue|dikkat)\b", t, re.I):
        no = False
    return yes, no


def extract_pincode(t: str, expecting_pin: bool = False) -> tuple[str | None, str | None]:
    """Returns (valid-looking 6-digit pincode, malformed candidate)."""
    m = _PIN_LABELLED.search(t)
    if m:
        cand = m.group(1)
        return (cand, None) if re.fullmatch(r"[1-9]\d{5}", cand) else (None, cand)
    bare = _PIN_BARE.findall(t)
    if bare:
        cand = bare[-1]
        return (cand, None) if cand[0] != "0" else (None, cand)
    if expecting_pin:
        loose = _LOOSE_NUM.findall(t)
        if loose:
            return None, loose[-1]
    return None, None


def extract_address(t: str, pincode: str | None, bad_pin: str | None, city: str | None = None) -> tuple[str | None, str | None]:
    """Pull (line1, landmark) out of a free-text address message."""
    t = _ABBREV.sub(lambda m: m.group(1), t)  # "Opp. City Mall" is not a sentence end
    sentences = [s.strip(" .,;") for s in _SENTENCE_SPLIT.split(t) if s and s.strip(" .,;")]
    kept = []
    for s in sentences:
        has_digit = bool(re.search(r"\d", s))
        landmarkish = bool(_LANDMARK_NEAR.match(s) or _LANDMARK_PREFIX.match(s) or _LANDMARK_SUFFIX.match(s) or _LANDMARK_INLINE.search(s))
        if has_digit or landmarkish or "," in s:
            kept.append(s)
    if not kept:
        return None, None
    parts = [p.strip(" .;") for p in re.split(r"[,،]", ", ".join(kept)) if p.strip(" .;")]
    line_parts: list[str] = []
    landmark = None
    pin_rx = re.compile(re.escape(pincode or bad_pin)) if (pincode or bad_pin) else None
    for i, p in enumerate(parts):
        if pin_rx and pin_rx.search(p):
            rest = _PIN_LABELLED.sub("", p) if _PIN_LABELLED.search(p) else pin_rx.sub("", p)
            rest = rest.strip(" .:-")
            if not rest or re.fullmatch(r"(?:pin\s*code|pincode|pin|पिनकोड|पिन|பின்கோடு|है|hai)?", rest, re.I):
                continue
            p = rest
        if i == 0 or not line_parts:
            p = _FILLER_PREFIX.sub("", p).strip()
            if not p:
                continue
        lm = _LANDMARK_PREFIX.match(p) or _LANDMARK_NEAR.match(p) or _LANDMARK_SUFFIX.match(p)
        if lm and landmark is None:
            landmark = lm.group(1).strip(" .")
            continue
        inline = _LANDMARK_INLINE.search(p)
        if inline and landmark is None:
            before, after = p[:inline.start()].strip(), p[inline.end():].strip(" .")
            if after:
                landmark = after
            if before:
                line_parts.append(before)
            continue
        if city and p.strip().lower() == city.strip().lower():
            continue
        line_parts.append(p)
    line1 = ", ".join(line_parts) if line_parts else None
    return line1, landmark


def parse(text: str, *, expecting_pin: bool = False, expecting_address: bool = False, city: str | None = None) -> Parsed:
    raw = normalize(text)
    t = raw.lower()
    p = Parsed(text=raw, lang=detect_language(raw))
    bare = _bare(raw)
    p.opt_out = bare in OPT_OUT_BARE or bool(_OPT_OUT.search(t))
    p.abuse = bool(_ABUSE.search(t)) and not p.opt_out
    p.promise_request = bool(_PROMISE.search(t))
    p.refuse = bool(_REFUSE.search(t))
    p.prepaid = bool(_PREPAID.search(t))
    p.want = bool(_WANT.search(t))
    p.human = bool(_HUMAN.search(t))
    p.yes, p.no = _yes_no(t)

    pin, bad = extract_pincode(raw, expecting_pin or expecting_address)
    p.pincode, p.bad_pincode = pin, bad
    addressy = bool(_ADDR_WORDS.search(raw)) and bool(re.search(r"\d", raw))
    p.has_address = bool(pin or bad) and (addressy or expecting_address) or (addressy and expecting_address)
    if p.has_address:
        p.line1, p.landmark = extract_address(raw, pin, bad, city)
    elif expecting_address:
        p.line1, p.landmark = extract_address(raw, None, None, city)
        if p.landmark and not p.line1:
            p.has_address = True
    if p.line1 and not (re.search(r"\d", p.line1) or _ADDR_WORDS.search(p.line1)):
        p.line1 = None  # "sorry, 641012" -> 'sorry' is not an address line
    # address numbers ("Sector 21", "2nd Cross") must not be read as dates/times
    time_text = t
    if p.has_address:
        time_text = re.sub(r"\d", " ", t)
    p.day_offset, p.weekday, p.explicit_date, p.far_future = _find_day(time_text)
    p.slot = _find_slot(time_text)
    p.off_topic = bool(_OFF_TOPIC.search(t)) and not any(
        [p.refuse, p.prepaid, p.want, p.has_address, p.opt_out, p.promise_request, p.slot]
    )
    if p.off_topic:  # "Aaj match kaun jeeta?" mentions a day but is not a delivery request
        p.yes = False
        p.day_offset = p.weekday = p.explicit_date = None
        p.far_future = False

    for name in ("opt_out", "abuse", "promise_request", "refuse", "prepaid", "want", "human", "yes", "no", "has_address", "off_topic"):
        if getattr(p, name):
            p.intents.append(name)
    if p.has_time:
        p.intents.append("time")
    if p.slot:
        p.intents.append("slot")
    return p
