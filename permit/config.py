"""Settings. Reads environment variables, .env, or Streamlit secrets (for the deployed demo)."""
import os
from dataclasses import dataclass


def _get(name: str, default: str = "") -> str:
    v = os.getenv(name)
    if v:
        return v
    try:
        import streamlit as st
        return str(st.secrets.get(name, default))
    except Exception:
        return default


@dataclass
class Settings:
    groq_api_key: str = ""
    model: str = "openai/gpt-oss-20b"
    reasoning_effort: str = "low"
    max_tokens: int = 1024
    embedder: str = "fastembed"          # fastembed | hash (hash is for tests only, not semantic)
    embed_model: str = "BAAI/bge-small-en-v1.5"
    top_k: int = 3
    min_score: float = 0.55              # calibrate with: python -m experiments.score_check
    cache_threshold: float = 0.88
    cache_ttl: int = 3600
    mock_llm: bool = False
    audit_db: str = "audit.db"
    max_queries_per_session: int = 30
    daily_llm_cap: int = 400               # real-model calls per day; afterwards extractive answers
    rate_limit_per_hour: int = 120        # per IP address, protects the shared API key
    repo_url: str = "https://github.com/siddagnanacharishma/permit-rag"


def load_settings() -> Settings:
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    return Settings(
        groq_api_key=_get("GROQ_API_KEY"),
        model=_get("LLM_MODEL", "openai/gpt-oss-20b"),
        reasoning_effort=_get("REASONING_EFFORT", "low"),
        embedder=_get("EMBEDDER", "fastembed"),
        embed_model=_get("EMBED_MODEL", "BAAI/bge-small-en-v1.5"),
        min_score=float(_get("MIN_SCORE", "0.55")),
        cache_threshold=float(_get("CACHE_THRESHOLD", "0.88")),
        mock_llm=_get("MOCK_LLM", "0") == "1",
        audit_db=_get("AUDIT_DB", "audit.db"),
        daily_llm_cap=int(_get("DAILY_LLM_CAP", "400")),
        repo_url=_get("REPO_URL", "https://github.com/siddagnanacharishma/permit-rag"),
    )
