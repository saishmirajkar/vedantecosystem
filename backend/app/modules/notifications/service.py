"""Notification dispatch: always in-app; external channels per user preference, quiet hours respected unless urgent."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.utils import tz
from app.integrations.notify_channels import get_channel
from app.modules.notifications.models import Notification, NotificationPreference
from app.modules.platform_core.models import User

DEFAULT_EXTERNAL = {"urgent": ["email", "sms"], "high": ["email"], "normal": []}


def _in_quiet_hours(pref: NotificationPreference | None, tz_name: str) -> bool:
    if not pref or not pref.quiet_hours_start or not pref.quiet_hours_end:
        return False
    now = datetime.now(tz(tz_name)).strftime("%H:%M")
    s, e = pref.quiet_hours_start, pref.quiet_hours_end
    return (s <= now < e) if s < e else (now >= s or now < e)


def notify(db: Session, user_ids: Iterable[uuid.UUID], *, title: str, body: str | None = None, category: str,
           project_id: uuid.UUID | None = None, link: str | None = None, priority: str = "normal",
           entity_type: str | None = None, entity_id: uuid.UUID | None = None,
           tz_name: str = "UTC") -> list[Notification]:
    ids = list(dict.fromkeys(u for u in user_ids if u))
    if not ids:
        return []
    users = {u.id: u for u in db.execute(select(User).where(User.id.in_(ids), User.is_active.is_(True))).scalars()}
    prefs = {p.user_id: p for p in db.execute(
        select(NotificationPreference).where(NotificationPreference.user_id.in_(ids))).scalars()}
    out = []
    for uid in ids:
        user = users.get(uid)
        if user is None:
            continue
        pref = prefs.get(uid)
        channels = list((pref.channels or {}).get(category, DEFAULT_EXTERNAL.get(priority, []))) if pref else list(
            DEFAULT_EXTERNAL.get(priority, []))
        if priority == "urgent":
            channels = list(dict.fromkeys(channels + DEFAULT_EXTERNAL["urgent"]))
        elif _in_quiet_hours(pref, tz_name):
            channels = []
        sent = ["in_app"]
        for ch in channels:
            dest = user.email if ch == "email" else user.phone
            if dest and get_channel(ch).send(dest, title, body or ""):
                sent.append(ch)
        n = Notification(user_id=uid, project_id=project_id, category=category, title=title, body=body, link=link,
                         priority=priority, channels_sent=sent, entity_type=entity_type, entity_id=entity_id)
        db.add(n)
        out.append(n)
    db.flush()
    return out
