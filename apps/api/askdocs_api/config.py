"""Typed configuration, read once at boot.

The `.env.example` contract is the source of truth; a missing required value
fails at import with the variable's own name (pydantic reports the field alias),
not with a stack trace three layers deep inside a query.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# `.env` lives at the repo root, but the API, alembic and the eval harness all
# start from different working directories. Anchoring it to this file means the
# env contract is found once, not re-derived per entry point.
ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    """Every knob the API reads. Defaults mirror `.env.example`."""

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE), env_file_encoding="utf-8", extra="ignore"
    )

    # --- database ---------------------------------------------------------
    database_url: str = Field(alias="DATABASE_URL")
    db_pool_size: int = Field(default=5, alias="DB_POOL_SIZE")

    # --- corpus / models --------------------------------------------------
    corpus_chunks: str = Field(default="data/processed/chunks.jsonl", alias="CORPUS_CHUNKS")
    embed_model: str = Field(default="BAAI/bge-small-en-v1.5", alias="EMBED_MODEL")
    embed_dim: int = Field(default=384, alias="EMBED_DIM")
    rerank_model: str = Field(
        default="cross-encoder/ms-marco-MiniLM-L-6-v2", alias="RERANK_MODEL"
    )

    # --- generation -------------------------------------------------------
    generator_provider: str = Field(default="ollama", alias="GENERATOR_PROVIDER")
    ollama_base_url: str = Field(default="http://localhost:11434", alias="OLLAMA_BASE_URL")
    ollama_model: str = Field(default="qwen2.5:7b-instruct", alias="OLLAMA_MODEL")
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL")
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-2.5-flash", alias="GEMINI_MODEL")

    # --- retrieval --------------------------------------------------------
    dense_top_k: int = Field(default=50, alias="DENSE_TOP_K")
    lexical_top_k: int = Field(default=50, alias="LEXICAL_TOP_K")
    # rarest-N lexemes kept for the full-text query (see lexical_search)
    lexical_terms: int = Field(default=4, alias="LEXICAL_TERMS")
    rrf_k: int = Field(default=60, alias="RRF_K")
    rerank_candidates: int = Field(default=30, alias="RERANK_CANDIDATES")
    rerank_label: bool = Field(default=True, alias="RERANK_LABEL")
    # Re-admit up to N sections the cross-encoder dropped but RRF had ranked.
    # Measured 2026-11-23, 1.5B, n=10: citation 0.70 -> 0.80, over-refusals 1 -> 0,
    # refusal 0.95 -> 1.00, ranking metrics unchanged. On by default because it
    # clears the citation gate and costs prompt tokens, not precision.
    rerank_rrf_floor: bool = Field(default=True, alias="RERANK_RRF_FLOOR")
    # Section-title prior: injection gets a title-matched section into the pool,
    # the weight lifts it after rerank. See retrieval.py for the two misses that
    # motivated it and the reranker swap that did not help.
    title_boost: bool = Field(default=True, alias="TITLE_BOOST")
    # 0.15 was measured: recall 0.92 -> 1.00 but hit@1 0.72 -> 0.48 and MRR
    # 0.79 -> 0.67, because it reorders everything. Injection keeps the recall and
    # the rescue slot recovers the one case rerank cannot see.
    title_boost_weight: float = Field(default=0.0, alias="TITLE_BOOST_WEIGHT")
    title_inject: int = Field(default=12, alias="TITLE_INJECT")
    title_rescue_slots: int = Field(default=1, alias="TITLE_RESCUE_SLOTS")
    title_rescue_min_overlap: float = Field(default=0.3, alias="TITLE_RESCUE_MIN_OVERLAP")
    rerank_floor_slots: int = Field(default=3, alias="RERANK_FLOOR_SLOTS")
    rerank_top_k: int = Field(default=6, alias="RERANK_TOP_K")
    refusal_score_threshold: float = Field(default=0.35, alias="REFUSAL_SCORE_THRESHOLD")

    # --- product ----------------------------------------------------------
    web_origin: str = Field(default="http://localhost:3000", alias="WEB_ORIGIN")
    session_secret: str = Field(default="dev-only-change-me", alias="SESSION_SECRET")
    rate_limit_per_min: int = Field(default=20, alias="RATE_LIMIT_PER_MIN")
    debug_enabled: bool = Field(default=True, alias="DEBUG_ENABLED")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
