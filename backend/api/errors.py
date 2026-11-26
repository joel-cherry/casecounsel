"""Turn errors nobody planned for into JSON replies the web app can show.

Without this, an unexpected exception becomes a bare "Internal Server Error" sent from
*outside* the CORS layer. The browser then hides the reply from the web app, which can
only say "can't reach the API", the wrong diagnosis. Here:

- the database being down -> 503 "The database isn't reachable ..."
- anything else           -> 500 with a short error ID that also appears in the API log,
                             so a user's report can be matched to the traceback.

Planned errors (404, 422, 503 "model busy", ...) are HTTPExceptions raised in the routes
and never reach this code.
"""

import logging
import uuid

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError

log = logging.getLogger(__name__)

DB_DOWN_MESSAGE = "The database isn't reachable right now. Is the db container running? (docker compose ps)"


async def catch_unexpected_errors(request: Request, call_next):
    try:
        return await call_next(request)
    except DBAPIError as exc:
        if exc.connection_invalidated or "connect" in str(exc.orig).lower():
            log.error("Database unreachable on %s %s: %s", request.method, request.url.path, exc.orig)
            return JSONResponse(status_code=503, content={"detail": DB_DOWN_MESSAGE})
        return _server_error(request)
    except Exception:  # noqa: BLE001  (this is the last line of defence)
        return _server_error(request)


def _server_error(request: Request) -> JSONResponse:
    error_id = uuid.uuid4().hex[:8]
    log.exception("Unexpected error %s on %s %s", error_id, request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": f"Something went wrong on the server (error {error_id}). The details are in the API log."},
    )
