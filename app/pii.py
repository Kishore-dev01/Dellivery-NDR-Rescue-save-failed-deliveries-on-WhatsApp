"""PII masking for anything that leaves our trust boundary (LLM prompts) or lands in logs."""
from __future__ import annotations

import hashlib
import logging
import re

_PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_LONG_NUM = re.compile(r"(?<![\w])\d{3,}(?![\w])")
_HOUSE = re.compile(
    r"\b(?:flat|house|h\.?\s?no\.?|plot|door|shop|room|block|apt|apartment|floor|no\.?)\s*[-#:]?\s*[A-Za-z]?-?\d+[A-Za-z]?\b",
    re.IGNORECASE,
)
_ALNUM_ID = re.compile(r"\b[A-Za-z]{1,3}-\d{1,5}\b")
_API_KEY = re.compile(r"\btms_[A-Za-z0-9]{8,}\b")


def mask_text(text: str, names: list[str] | None = None) -> str:
    """Replace phones, emails, house numbers, pincodes and known names with placeholders."""
    if not text:
        return text
    out = _API_KEY.sub("[KEY]", text)
    out = _EMAIL.sub("[EMAIL]", out)
    out = _PHONE.sub("[PHONE]", out)
    out = _HOUSE.sub("[HOUSE]", out)
    out = _ALNUM_ID.sub("[HOUSE]", out)
    out = _LONG_NUM.sub("[NUM]", out)
    for n in names or []:
        for part in {n, *n.split()}:
            if len(part) >= 3:
                out = re.sub(re.escape(part), "[NAME]", out, flags=re.IGNORECASE)
    return out


def mask_phone(phone: str | None) -> str:
    if not phone:
        return ""
    d = re.sub(r"\D", "", phone)
    return f"{'*' * max(0, len(d) - 4)}{d[-4:]}" if len(d) > 4 else "****"


def mask_name(name: str | None) -> str:
    if not name:
        return ""
    parts = name.split()
    return " ".join(p[0] + "." for p in parts[:-1]) + (" " if len(parts) > 1 else "") + parts[-1][0] + "***"


def hash_id(value: str, salt: str = "") -> str:
    return hashlib.sha256((salt + (value or "")).encode()).hexdigest()[:16]


class PIIMaskingFilter(logging.Filter):
    """Scrubs PII from every log record before it is emitted."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # pragma: no cover
            return True
        record.msg = mask_text(msg)
        record.args = ()
        return True


def install_log_masking() -> None:
    root = logging.getLogger()
    f = PIIMaskingFilter()
    for h in root.handlers:
        h.addFilter(f)
    root.addFilter(f)
