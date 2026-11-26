"""Application settings, read from environment variables.

Docker Compose loads `.env` into the container's environment (see `env_file` in
docker-compose.yml), and this module turns those strings into a typed `Settings`
object. Import the ready-made instance anywhere:

    from core.config import settings
    print(settings.embedding_dim)

To add a new setting: add a field here (lower-case name = upper-case env var)
and document it in `.env.example`.
"""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Ignore env vars we don't know about (e.g. POSTGRES_USER is only for the db container).
    model_config = SettingsConfigDict(extra="ignore")

    # --- Database ---
    database_url: str

    # --- Embeddings ---
    embedding_provider: str = "local"
    embedding_model: str = "BAAI/bge-base-en-v1.5"
    embedding_dim: int = 768
    # BGE models expect this instruction in front of *queries* (not passages).
    embedding_query_prefix: str = "Represent this sentence for searching relevant passages: "
    embedding_batch_size: int = 16
    # CPU threads for the embedding model; 0 = PyTorch default. On laptops with a few
    # performance cores plus many efficiency cores, fewer threads is often faster (D-029).
    embedding_threads: int = 0

    # --- Chunking (bge-base reads at most 512 tokens; leave room for the context header) ---
    chunk_target_tokens: int = 380
    chunk_max_tokens: int = 450

    # --- Ingestion ---
    hf_dataset: str = "overthelex/indian-court-decisions"
    hf_token: SecretStr | None = None
    sc_min_quality: float = 0.85  # share of dictionary words needed to keep an SC OCR row
    para_min_chain: int = 5  # numbered paragraphs 1..N must reach at least this N to be trusted
    ocr_enabled: bool = True
    ocr_lang: str = "eng"
    ocr_min_chars_per_page: int = 50
    # Chunks below/above these shares are marked as noise and never retrieved (D-031).
    noise_min_word_share: float = 0.55  # share of dictionary words
    noise_max_caps_share: float = 0.6  # share of ALL-CAPS words (party lists, appendices)

    # --- Retrieval ---
    retrieval_top_k: int = 40  # candidates from each of vector and keyword search
    rrf_k: int = 60  # Reciprocal Rank Fusion constant
    keyword_max_df_share: float = 0.03  # drop query words found in more than this share of chunks (D-034)
    keyword_max_terms: int = 12
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"  # D-032
    reranker_max_length: int = 512
    rerank_candidates: int = 40  # how many fused candidates the reranker scores
    rerank_top_n: int = 8
    max_chunks_per_case: int = 3
    low_confidence_threshold: float = 0.10  # best rerank score; calibrated on the golden set (D-041)

    # --- LLM (milestone 4) ---
    llm_provider: str = "gemini"  # gemini | anthropic (D-033)
    # SecretStr keeps keys out of logs and error messages.
    gemini_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    # Comma-separated lists, best first: if a model is busy or too slow, the next is tried (D-035).
    llm_query_model: str = "gemini-3.5-flash-lite,gemini-3.1-flash-lite"
    llm_answer_model: str = "gemini-3-flash-preview,gemini-3.5-flash-lite,gemini-3.5-flash"  # D-035
    llm_metadata_model: str = "gemini-3.5-flash-lite,gemini-3.1-flash-lite"
    llm_judge_model: str = "gemini-3-flash-preview,gemini-3.5-flash"
    llm_query_thinking: str = "minimal"  # minimal | low | medium | high
    llm_answer_thinking: str = "low"
    llm_query_timeout_seconds: int = 15  # short: if it fails, search runs without the LLM plan
    llm_timeout_seconds: int = 60  # answers, metadata, eval judge

    # --- App ---
    admin_token: SecretStr = SecretStr("change-me")  # sent by /admin as the X-Admin-Token header
    log_level: str = "INFO"
    # Browser origins allowed to call the API (comma-separated): the Next.js frontend.
    cors_origins: str = "http://localhost:3000"

    # --- Uploads (milestone 5) ---
    upload_dir: str = "/data/uploads"  # inside the api container; ./data/uploads on your machine
    upload_max_mb: int = 25  # per file

    # --- Evaluation (milestone 6) ---
    eval_output_dir: str = "/data/eval"  # spot-check CSVs; ./data/eval on your machine


@lru_cache
def get_settings() -> Settings:
    """Build the settings once and reuse them (reading env vars is cheap, but this keeps one source of truth)."""
    return Settings()


settings = get_settings()
