"""Authentication: password login, rotating refresh tokens, OTP (mock SMS), invitations and password reset."""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.config import get_settings
from app.core.errors import Unauthenticated, ValidationFailed
from app.core.ratelimit import hit
from app.core.security import (
    create_access_token,
    hash_password,
    needs_rehash,
    new_opaque_token,
    random_numeric_code,
    sha256_hex,
    verify_password,
)
from app.core.utils import normalize_phone, utcnow
from app.integrations.notify_channels import get_channel
from app.modules.platform_core.models import OtpCode, RefreshToken, User


def find_user(db: Session, identifier: str) -> User | None:
    ident = identifier.strip()
    if "@" in ident:
        return db.execute(select(User).where(func.lower(User.email) == ident.lower())).scalar_one_or_none()
    raw = ident.replace(" ", "").replace("-", "")
    for phone in dict.fromkeys([normalize_phone(ident), raw]):  # older rows may hold a number as typed
        user = db.execute(select(User).where(User.phone == phone)).scalar_one_or_none()
        if user:
            return user
    return None


def _issue(db: Session, user: User, family_id: uuid.UUID | None = None) -> tuple[str, str]:
    settings = get_settings()
    raw = new_opaque_token(32)
    db.add(RefreshToken(user_id=user.id, token_hash=sha256_hex(raw), family_id=family_id or uuid.uuid4(),
                        expires_at=utcnow() + timedelta(days=settings.refresh_token_days)))
    db.flush()
    return create_access_token(user.id), raw


def login(db: Session, identifier: str, password: str, client_ip: str) -> tuple[User, str, str]:
    hit("login", f"{client_ip}:{identifier.lower()}", limit=10, window_seconds=60)
    hit("login-ip", client_ip, limit=50, window_seconds=60)
    user = find_user(db, identifier)
    ok = verify_password(password, user.password_hash if user else None)
    if not user or not ok or not user.is_active:
        raise Unauthenticated("Invalid credentials")
    if user.password_hash and needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    user.last_login_at = utcnow()
    access, refresh = _issue(db, user)
    audit(db, None, "auth.login", "user", user.id, actor_type="user")
    return user, access, refresh


def refresh(db: Session, raw: str | None) -> tuple[User, str, str]:
    if not raw:
        raise Unauthenticated("Missing refresh token")
    tok = db.execute(select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(raw)).with_for_update()
                     ).scalar_one_or_none()
    if tok is None:
        raise Unauthenticated("Invalid refresh token")
    if tok.revoked_at is not None:
        # Reuse of a rotated token: assume theft, revoke the whole family.
        db.execute(update(RefreshToken).where(RefreshToken.family_id == tok.family_id, RefreshToken.revoked_at.is_(None))
                   .values(revoked_at=utcnow()))
        audit(db, None, "auth.refresh_reuse_detected", "user", tok.user_id, actor_type="system")
        raise Unauthenticated("Refresh token reuse detected; please sign in again")
    if tok.expires_at < utcnow():
        raise Unauthenticated("Refresh token expired")
    user = db.get(User, tok.user_id)
    if user is None or not user.is_active:
        raise Unauthenticated("Account is not active")
    access, new_raw = _issue(db, user, tok.family_id)
    new_tok = db.execute(select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(new_raw))).scalar_one()
    tok.revoked_at = utcnow()
    tok.replaced_by_id = new_tok.id
    return user, access, new_raw


def logout(db: Session, raw: str | None) -> None:
    if not raw:
        return
    tok = db.execute(select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(raw))).scalar_one_or_none()
    if tok:
        db.execute(update(RefreshToken).where(RefreshToken.family_id == tok.family_id, RefreshToken.revoked_at.is_(None))
                   .values(revoked_at=utcnow()))


def request_otp(db: Session, phone: str, client_ip: str) -> None:
    phone = phone.replace(" ", "").replace("-", "")
    hit("otp-request", phone, limit=5, window_seconds=900)
    hit("otp-request-ip", client_ip, limit=20, window_seconds=900)
    user = db.execute(select(User).where(User.phone == phone, User.is_active.is_(True))).scalar_one_or_none()
    if user is None:
        return  # do not reveal whether the number is registered
    code = random_numeric_code(6)
    db.add(OtpCode(destination=phone, code_hash=sha256_hex(f"{phone}:{code}"), expires_at=utcnow() + timedelta(minutes=5)))
    get_channel("sms").send(phone, "Your login code", f"Your verification code is {code}. It expires in 5 minutes.")


def verify_otp(db: Session, phone: str, code: str) -> tuple[User, str, str]:
    phone = phone.replace(" ", "").replace("-", "")
    hit("otp-verify", phone, limit=10, window_seconds=900)
    otp = db.execute(
        select(OtpCode).where(OtpCode.destination == phone, OtpCode.consumed_at.is_(None), OtpCode.expires_at > utcnow())
        .order_by(OtpCode.created_at.desc()).limit(1).with_for_update()
    ).scalar_one_or_none()
    if otp is None or otp.attempts >= 5:
        raise Unauthenticated("Invalid or expired code")
    otp.attempts += 1
    if otp.code_hash != sha256_hex(f"{phone}:{code}"):
        raise Unauthenticated("Invalid or expired code")
    otp.consumed_at = utcnow()
    user = db.execute(select(User).where(User.phone == phone, User.is_active.is_(True))).scalar_one_or_none()
    if user is None:
        raise Unauthenticated("Invalid or expired code")
    user.last_login_at = utcnow()
    access, raw = _issue(db, user)
    return user, access, raw


def create_invite(db: Session, user: User, days: int = 7) -> str:
    token = new_opaque_token(24)
    user.invite_token_hash = sha256_hex(token)
    user.invite_expires_at = utcnow() + timedelta(days=days)
    link = f"{get_settings().frontend_base_url}/accept-invite?token={token}"
    if user.email:
        get_channel("email").send(user.email, "You're invited", f"Set your password to get started: {link}")
    elif user.phone:
        get_channel("sms").send(user.phone, "You're invited", f"Set your password: {link}")
    return link


def accept_invite(db: Session, token: str, password: str) -> User:
    user = db.execute(select(User).where(User.invite_token_hash == sha256_hex(token))).scalar_one_or_none()
    if user is None or not user.invite_expires_at or user.invite_expires_at < utcnow():
        raise ValidationFailed("Invitation is invalid or has expired")
    user.password_hash = hash_password(password)
    user.invite_token_hash = None
    user.invite_expires_at = None
    audit(db, None, "auth.invite_accepted", "user", user.id, actor_type="user")
    return user


def forgot_password(db: Session, email: str, client_ip: str) -> None:
    hit("pw-forgot", client_ip, limit=5, window_seconds=900)
    user = find_user(db, email)
    if user is None or not user.is_active:
        return
    token = new_opaque_token(24)
    user.reset_token_hash = sha256_hex(token)
    user.reset_expires_at = utcnow() + timedelta(hours=1)
    get_channel("email").send(email, "Reset your password",
                              f"Reset link (valid 1 hour): {get_settings().frontend_base_url}/reset-password?token={token}")


def reset_password(db: Session, token: str, new_password: str) -> None:
    user = db.execute(select(User).where(User.reset_token_hash == sha256_hex(token))).scalar_one_or_none()
    if user is None or not user.reset_expires_at or user.reset_expires_at < utcnow():
        raise ValidationFailed("Reset link is invalid or has expired")
    user.password_hash = hash_password(new_password)
    user.reset_token_hash = None
    user.reset_expires_at = None
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
               .values(revoked_at=utcnow()))
    audit(db, None, "auth.password_reset", "user", user.id)


def change_password(db: Session, user: User, current: str, new: str) -> None:
    if not verify_password(current, user.password_hash):
        raise ValidationFailed("Current password is incorrect")
    user.password_hash = hash_password(new)
    audit(db, None, "auth.password_changed", "user", user.id)
