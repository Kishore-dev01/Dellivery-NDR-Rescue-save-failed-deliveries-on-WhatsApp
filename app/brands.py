"""Per-brand configuration (tone, allowed actions, languages)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache

_PATH = os.getenv("BRANDS_CONFIG", os.path.join(os.path.dirname(__file__), "..", "config", "brands.json"))


@dataclass(frozen=True)
class BrandConfig:
    name: str
    tone: str
    allowed_actions: tuple[str, ...]
    languages: tuple[str, ...]
    fallback_language: str
    display_name: str

    def allows(self, action: str) -> bool:
        return action in self.allowed_actions

    def language(self, lang: str | None) -> str:
        if lang in self.languages:
            return lang
        return self.fallback_language


@lru_cache(maxsize=1)
def _raw() -> dict:
    try:
        with open(_PATH, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"default": {}, "brands": {}}


def all_brands() -> dict:
    return _raw()


def get_brand(name: str | None) -> BrandConfig:
    raw = _raw()
    d = {
        "tone": "friendly",
        "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"],
        "languages": ["en", "hinglish", "hi", "ta"],
        "fallback_language": "en",
        "display_name": None,
        **raw.get("default", {}),
    }
    d.update(raw.get("brands", {}).get(name or "", {}))
    return BrandConfig(
        name=name or "",
        tone=d["tone"],
        allowed_actions=tuple(d["allowed_actions"]),
        languages=tuple(d["languages"]),
        fallback_language=d["fallback_language"],
        display_name=d.get("display_name") or name or "Dellivery",
    )
