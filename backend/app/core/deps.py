"""FastAPI dependencies: DB session, current user, AccessContext."""

from __future__ import annotations

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.errors import Unauthenticated
from app.core.scope import AccessContext, build_access_context
from app.core.security import decode_access_token
from app.modules.platform_core.models import User

_bearer = HTTPBearer(auto_error=False)


def get_current_user(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    if creds is None or creds.scheme.lower() != "bearer":
        raise Unauthenticated()
    user_id = decode_access_token(creds.credentials)
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise Unauthenticated("Account is not active")
    request.state.user_id = user.id
    return user


def get_ctx(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> AccessContext:
    return build_access_context(db, user, request_id=getattr(request.state, "request_id", None))


DB = Depends(get_db)
CTX = Depends(get_ctx)
