"""Text -> vectors, with a local sentence-transformers model (default bge-base-en-v1.5).

    from core.embeddings import get_embedder
    embedder = get_embedder()                 # loads the model once (downloads on first use)
    vectors = embedder.embed_passages(["..."])
    query_vec = embedder.embed_query("my landlord locked me out")

Vectors are L2-normalised, so cosine similarity == dot product.
Only the "local" provider exists for now; an API provider can be added here
later without touching the rest of the code.
"""

import logging
from functools import lru_cache

from core.config import settings

log = logging.getLogger(__name__)

# Counting tokens of long judgments makes the tokenizer warn that the text is
# "longer than the maximum"; that's expected (we only count, never feed it whole).
logging.getLogger("transformers.tokenization_utils_base").setLevel(logging.ERROR)


class Embedder:
    def __init__(self, model_name: str, query_prefix: str, batch_size: int):
        import torch
        from sentence_transformers import SentenceTransformer  # heavy import, so done lazily

        if settings.embedding_threads > 0:
            torch.set_num_threads(settings.embedding_threads)
        log.info("Loading embedding model %s (first run downloads it)...", model_name)
        self.model = SentenceTransformer(model_name, device="cpu")
        self.model_name = model_name
        self.query_prefix = query_prefix
        self.batch_size = batch_size
        self.dim = self.model.get_embedding_dimension()
        self.max_tokens = self.model.max_seq_length

    def count_tokens(self, text: str) -> int:
        return len(self.model.tokenizer.encode(text, add_special_tokens=False))

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        vectors = self.model.encode(
            texts,
            batch_size=self.batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return vectors.tolist()

    def embed_query(self, text: str) -> list[float]:
        return self.embed_passages([self.query_prefix + text])[0]


@lru_cache(maxsize=1)
def get_embedder() -> Embedder:
    if settings.embedding_provider != "local":
        raise ValueError(f"Unknown EMBEDDING_PROVIDER {settings.embedding_provider!r}; only 'local' exists so far.")
    embedder = Embedder(settings.embedding_model, settings.embedding_query_prefix, settings.embedding_batch_size)
    if embedder.dim != settings.embedding_dim:
        raise ValueError(
            f"{settings.embedding_model} produces {embedder.dim}-dim vectors but EMBEDDING_DIM={settings.embedding_dim}. "
            "Fix .env (and the DB column needs a new migration)."
        )
    return embedder
