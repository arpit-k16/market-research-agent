"""Settings, read from .env locally or from Streamlit secrets in the cloud."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=True)


def _env(name: str, default: str | None = None) -> str | None:
    v = os.getenv(name)
    return v.strip() if v and v.strip() else default


@dataclass(frozen=True)
class Settings:
    groq_api_key: str | None = field(default_factory=lambda: _env("GROQ_API_KEY"))
    groq_base_url: str = field(default_factory=lambda: _env("GROQ_BASE_URL", "https://api.groq.com/openai/v1"))
    text_model: str = field(default_factory=lambda: _env("SYNTH_MODEL", "openai/gpt-oss-120b"))   # planning + synthesis
    profile_model: str = field(default_factory=lambda: _env("PROFILE_MODEL", "openai/gpt-oss-20b"))  # per-competitor
    reasoning_effort: str = field(default_factory=lambda: _env("REASONING_EFFORT", "low"))
    max_retries: int = field(default_factory=lambda: int(_env("MAX_RETRIES", "6")))
    max_competitors: int = field(default_factory=lambda: int(_env("MAX_COMPETITORS", "5")))
    search_results: int = field(default_factory=lambda: int(_env("SEARCH_RESULTS", "5")))
    page_chars: int = field(default_factory=lambda: int(_env("PAGE_CHARS", "3500")))
    workers: int = field(default_factory=lambda: int(_env("WORKERS", "3")))
    region: str = field(default_factory=lambda: _env("SEARCH_REGION", "in-en"))


settings = Settings()
