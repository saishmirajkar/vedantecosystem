"""Idempotency-Key support for create endpoints.

The key row is written in the same transaction as the business change: if the operation fails, the key is rolled
back too; if it succeeds, a replay with the same key and body returns the stored response. Same key with a different
body is a 409. Concurrent duplicates hit the unique constraint and get a 409.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import Conflict, ValidationFailed
from app.core.security import params_hash
from app.modules.platform_core.models import IdempotencyKey


def run_idempotent(db: Session, request: Request, user_id, payload: Any, fn: Callable[[], Any],
                   status_code: int = 201) -> JSONResponse:
    key = request.headers.get("Idempotency-Key")
    if key is None:
        return JSONResponse(jsonable_encoder(fn()), status_code=status_code)
    if not (1 <= len(key) <= 128):
        raise ValidationFailed("Idempotency-Key must be 1-128 characters")
    endpoint = f"{request.method} {request.url.path}"
    req_hash = params_hash(jsonable_encoder(payload))
    existing = db.execute(
        select(IdempotencyKey).where(IdempotencyKey.user_id == user_id, IdempotencyKey.endpoint == endpoint,
                                     IdempotencyKey.key == key)
    ).scalar_one_or_none()
    if existing is not None:
        if existing.request_hash != req_hash:
            raise Conflict("Idempotency-Key was already used with a different request", code="idempotency_conflict")
        if existing.response_status is None:
            raise Conflict("A request with this Idempotency-Key is still being processed", code="idempotency_in_progress")
        return JSONResponse(existing.response_body, status_code=existing.response_status,
                            headers={"Idempotent-Replayed": "true"})
    row = IdempotencyKey(key=key, user_id=user_id, endpoint=endpoint, request_hash=req_hash)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError as e:
        raise Conflict("A request with this Idempotency-Key is being processed", code="idempotency_in_progress") from e
    body = jsonable_encoder(fn())
    row.response_status = status_code
    row.response_body = body
    db.flush()
    return JSONResponse(body, status_code=status_code)
