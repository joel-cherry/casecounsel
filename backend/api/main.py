"""FastAPI application: creates the app and plugs in the route modules.

Run (inside the api container this happens automatically):
    uvicorn api.main:app --reload
Interactive API docs: http://localhost:8000/docs
"""

import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api import errors
from api.routes import documents, health, ingest, query
from api.routes import eval as evaluation  # "eval" alone would hide Python's built-in eval()
from core.config import settings

logging.basicConfig(
    level=settings.log_level,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger(__name__)


def _warm_up_models() -> None:
    """Load the embedder and reranker (~15 s on CPU) so the first question doesn't pay for it."""
    try:
        from core.embeddings import get_embedder
        from retrieval.rerank import get_reranker

        get_embedder()
        get_reranker()
        log.info("Embedding and reranking models loaded.")
    except Exception:  # noqa: BLE001  (a failure here must not stop the API; the first query retries)
        log.exception("Model warm-up failed; models will load on the first query instead.")


@asynccontextmanager
async def lifespan(app: FastAPI):
    from eval.run import fail_interrupted_runs
    from ingest.jobs import fail_interrupted_jobs

    try:
        if n := fail_interrupted_jobs():
            log.warning("%d upload job(s) were cut off by a restart and marked failed.", n)
        if n := fail_interrupted_runs():
            log.warning("%d eval run(s) were cut off by a restart and marked failed.", n)
    except Exception:  # noqa: BLE001  (e.g. DB not migrated yet: /health will say so)
        log.exception("Could not check for interrupted upload jobs / eval runs.")
    # In a background thread, so the API (and /health) is up immediately.
    threading.Thread(target=_warm_up_models, name="warm-up", daemon=True).start()
    yield


app = FastAPI(
    title="CaseCounsel API",
    description="Legal research assistant grounded in Indian court judgments.",
    version="0.7.0",
    lifespan=lifespan,
)

# Unexpected errors -> JSON (api/errors.py). Registered before CORS so the CORS layer
# wraps it and adds its headers to these replies too (the last one added runs first).
app.middleware("http")(errors.catch_unexpected_errors)

# The browser only lets the frontend (localhost:3000) call this API if the API says so.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "X-Admin-Token"],
)

app.include_router(health.router)
app.include_router(query.router)
app.include_router(documents.router)
app.include_router(ingest.router)
app.include_router(evaluation.router)


@app.get("/")
def root() -> dict:
    """Hello world: confirms the API is up and points to the docs."""
    return {"name": "CaseCounsel API", "docs": "/docs", "health": "/health", "ask": "POST /query", "browse": "/documents"}
