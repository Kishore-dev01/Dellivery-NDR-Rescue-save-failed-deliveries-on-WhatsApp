"""Outbound safety: nothing we send may promise refunds, discounts, cashback or free delivery."""
from __future__ import annotations

import re

_PROMISE_OUT = re.compile(
    r"\b(refund\w*|discount\w*|cash ?back|coupon\w*|free (delivery|shipping)|waive\w*|compensat\w*|\d{1,2}\s*% ?off|"
    r"money back|paise wapas|paisa wapas|chhoot|chhut)\b|"
    r"रिफंड|छूट|डिस्काउंट|कैशबैक|मुफ्त|मुफ़्त|पैसे वापस|"
    r"தள்ளுபடி|ரீஃபண்ட|ரிஃபண்ட|இலவச|கேஷ்பேக|பணம் திரும்ப",
    re.IGNORECASE,
)


def find_promises(text: str) -> list[str]:
    return sorted({m.group(0).lower() for m in _PROMISE_OUT.finditer(text or "")})


def is_safe_outbound(text: str) -> bool:
    return not find_promises(text)
