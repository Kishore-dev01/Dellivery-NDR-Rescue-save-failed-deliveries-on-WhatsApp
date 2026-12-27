"""Runtime configuration, read once from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()

def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def _float(name: str, default: float) -> float:
    v = os.getenv(name)
    return float(v) if v not in (None, "") else default


def _int(name: str, default: int) -> int:
    v = os.getenv(name)
    return int(v) if v not in (None, "") else default


def _on_vercel() -> bool:
    # Vercel functions have a read-only filesystem (except /tmp) and no long-lived background loops.
    return bool(os.getenv("VERCEL"))


@dataclass
class Settings:
    # storage
    db_path: str = field(default_factory=lambda: os.getenv("DB_PATH") or ("/tmp/ndr_rescue.db" if _on_vercel() else "data/ndr_rescue.db"))

    # TMS
    tms_base_url: str = field(default_factory=lambda: os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net").rstrip("/"))
    tms_api_key: str = field(default_factory=lambda: os.getenv("TMS_API_KEY", ""))
    tms_fake: bool = field(default_factory=lambda: _bool("TMS_FAKE", False))
    tms_rate_per_min: float = field(default_factory=lambda: _float("TMS_RATE_PER_MIN", 28))
    tms_burst: int = field(default_factory=lambda: _int("TMS_BURST", 5))
    tms_max_retries: int = field(default_factory=lambda: _int("TMS_MAX_RETRIES", 6))
    tms_backoff_base: float = field(default_factory=lambda: _float("TMS_BACKOFF_BASE", 0.5))
    tms_backoff_cap: float = field(default_factory=lambda: _float("TMS_BACKOFF_CAP", 8.0))
    tms_timeout: float = field(default_factory=lambda: _float("TMS_TIMEOUT", 10.0))
    tms_check_shipment_optout: bool = field(default_factory=lambda: _bool("TMS_CHECK_SHIPMENT_OPTOUT", True))

    # ingestion
    poll_enabled: bool = field(default_factory=lambda: _bool("POLL_ENABLED", False))
    poll_interval_s: int = field(default_factory=lambda: _int("POLL_INTERVAL_S", 300))
    poll_max_pages: int = field(default_factory=lambda: _int("POLL_MAX_PAGES", 40))
    auto_contact: bool = field(default_factory=lambda: _bool("AUTO_CONTACT", True))
    public_base_url: str = field(default_factory=lambda: os.getenv("PUBLIC_BASE_URL", "").rstrip("/"))
    register_webhook: bool = field(default_factory=lambda: _bool("REGISTER_WEBHOOK", False))

    # conversation timing
    reminder_after_s: int = field(default_factory=lambda: _int("REMINDER_AFTER_S", 3600))
    handoff_after_s: int = field(default_factory=lambda: _int("HANDOFF_AFTER_S", 3600))
    scheduler_interval_s: int = field(default_factory=lambda: _int("SCHEDULER_INTERVAL_S", 15))
    quiet_hours: str = field(default_factory=lambda: os.getenv("QUIET_HOURS", "21-8"))  # IST, reminders only
    max_redirects: int = field(default_factory=lambda: _int("MAX_REDIRECTS", 3))

    # opt-out scope: "customer" (phone, per tenant) or "shipment" (AWB). Sandbox/eval deployments default to
    # "shipment" because POST /v1/sandbox/ndr stamps every synthetic NDR with the same phone number.
    opt_out_scope: str = field(default_factory=lambda: os.getenv("OPT_OUT_SCOPE") or ("shipment" if _bool("EVAL_HOOKS_ENABLED", False) else "customer"))

    # LLM (optional, OpenAI-compatible chat completions)
    llm_base_url: str = field(default_factory=lambda: os.getenv("LLM_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/"))
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", "") or os.getenv("OPENROUTER_API_KEY", "") or os.getenv("OPENAI_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "openrouter/free"))
    llm_usd_per_m_input: float = field(default_factory=lambda: _float("LLM_USD_PER_M_INPUT", 0.0))
    llm_usd_per_m_output: float = field(default_factory=lambda: _float("LLM_USD_PER_M_OUTPUT", 0.0))
    llm_max_tokens: int = field(default_factory=lambda: _int("LLM_MAX_TOKENS", 1500))
    llm_timeout_s: float = field(default_factory=lambda: _float("LLM_TIMEOUT_S", 20.0))
    usd_inr: float = field(default_factory=lambda: _float("USD_INR", 86.0))
    # Cost of one outbound WhatsApp utility message (INR). Web chat is free, so this models the real channel.
    msg_cost_inr: float = field(default_factory=lambda: _float("MSG_COST_INR", 0.115))

    # features / security
    eval_hooks_enabled: bool = field(default_factory=lambda: _bool("EVAL_HOOKS_ENABLED", False))
    ops_token: str = field(default_factory=lambda: os.getenv("OPS_TOKEN", ""))
    ops_contact: str = field(default_factory=lambda: os.getenv("OPS_CONTACT", "Dellivery support, 1800-266-0000"))
    background_tasks: bool = field(default_factory=lambda: _bool("BACKGROUND_TASKS", not _on_vercel()))
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_api_key)


settings = Settings()


def reload_settings() -> Settings:
    """Re-read env vars in place so modules holding a reference see the new values."""
    fresh = Settings()
    settings.__dict__.update(fresh.__dict__)
    return settings
