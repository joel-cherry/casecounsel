"""POST /query: ask a question.  GET /conversations/{id}: read a conversation back.

    curl -X POST localhost:8000/query -H "Content-Type: application/json" \\
         -d '{"question": "My landlord locked me out without notice"}'

POST /query/stream takes the same body but answers with one JSON object per line
(NDJSON) as the pipeline runs, so the web app can show what is happening:

    {"stage": "understand"}
    {"stage": "search", "searching_for": "..."}
    {"stage": "generate", "passages": 8, "judgments": 4}     (skipped if nothing fits well)
    {"stage": "verify"}
    {"result": {...the same JSON as POST /query...}}          or  {"error": {"status": 503, "detail": "..."}}

The heavy lifting is in generation/answer.py. This file only checks the input,
turns pipeline errors into friendly HTTP errors, and shapes the output.
"""

import json
import logging
import queue
import threading
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.db import SessionLocal, get_session
from core.llm import LLMError, LLMUnavailable
from core.models import Conversation, Message
from generation.answer import ConversationNotFound, answer_question
from retrieval.hybrid import Filters

log = logging.getLogger(__name__)
router = APIRouter(tags=["query"])


class FiltersIn(BaseModel):
    courts: list[str] = Field(default_factory=list, examples=[["Supreme Court of India"]])
    year_from: int | None = Field(default=None, ge=1947, le=2100)
    year_to: int | None = Field(default=None, ge=1947, le=2100)
    areas: list[str] = Field(default_factory=list, examples=[["tenancy_rent"]])


class QueryIn(BaseModel):
    question: str = Field(min_length=3, max_length=4000, examples=["My landlord locked me out without notice."])
    conversation_id: uuid.UUID | None = None
    filters: FiltersIn | None = None


@router.post("/query")
def query(body: QueryIn, session: Session = Depends(get_session)) -> dict:
    """Answer a question from the judgments, with verified citations and a disclaimer.

    `status` is "answered", "low_confidence" (no strong precedent found: see
    `possibly_related`) or "declined" (the AI provider refused).
    """
    try:
        return answer_question(session, body.question.strip(), body.conversation_id, _filters(body))
    except (ConversationNotFound, LLMError) as exc:
        session.rollback()
        raise _http_error(exc) from None


@router.post("/query/stream")
def query_stream(body: QueryIn) -> StreamingResponse:
    """Like POST /query, but reports each stage as it starts (NDJSON, see the module docstring)."""
    events: queue.Queue = queue.Queue()

    def work() -> None:  # runs in its own thread; puts events on the queue, then None when finished
        with SessionLocal() as session:
            try:
                result = answer_question(session, body.question.strip(), body.conversation_id, _filters(body),
                                         on_stage=lambda stage, info: events.put({"stage": stage, **info}))
                events.put({"result": result})
            except (ConversationNotFound, LLMError) as exc:
                session.rollback()
                error = _http_error(exc)
                events.put({"error": {"status": error.status_code, "detail": error.detail}})
            except Exception:  # noqa: BLE001  (the stream has started, so this can't become an HTTP 500 any more)
                error_id = uuid.uuid4().hex[:8]
                log.exception("Unexpected error %s in /query/stream", error_id)
                events.put({"error": {"status": 500, "detail": f"Something went wrong on the server (error {error_id}). "
                                                               "The details are in the API log."}})
            finally:
                events.put(None)

    threading.Thread(target=work, name="query-stream", daemon=True).start()

    def lines():
        while (event := events.get()) is not None:
            yield json.dumps(event, default=str) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")


def _filters(body: QueryIn) -> Filters:
    return Filters(**body.filters.model_dump()) if body.filters else Filters()


def _http_error(exc: Exception) -> HTTPException:
    """The friendly HTTP error for a pipeline failure."""
    if isinstance(exc, ConversationNotFound):
        return HTTPException(status_code=404, detail="Conversation not found.")
    if isinstance(exc, LLMUnavailable):
        log.warning("Answer failed, LLM unavailable: %s", exc)
        return HTTPException(
            status_code=503,
            detail="The AI model is busy right now (free-tier limits are common). Please try again in a minute.",
        )
    log.error("Answer failed: %s", exc)
    return HTTPException(status_code=502, detail=f"The AI model call failed: {exc}")


class MessageOut(BaseModel):
    id: uuid.UUID
    role: str
    content: dict
    created_at: datetime


class ConversationOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    messages: list[MessageOut]


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: uuid.UUID, session: Session = Depends(get_session)) -> ConversationOut:
    """Every message in a conversation, oldest first."""
    conversation = session.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    messages = session.scalars(
        select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at)
    ).all()
    return ConversationOut(
        id=conversation.id,
        created_at=conversation.created_at,
        messages=[MessageOut(id=m.id, role=m.role, content=m.content, created_at=m.created_at) for m in messages],
    )
