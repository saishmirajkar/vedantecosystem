"""Notification channel adapters. Email: console or SMTP. SMS / WhatsApp / push: mock providers that record
messages in memory (and log them) — replace with real providers per client deployment."""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from app.core.config import get_settings

log = logging.getLogger("above.notify")

#: Outbox of mock channels, inspectable in tests and in the dev console.
MOCK_OUTBOX: list[dict] = []


class EmailChannel:
    def send(self, to: str, subject: str, body: str) -> bool:
        s = get_settings()
        if s.email_backend == "smtp" and s.smtp_host:
            msg = EmailMessage()
            msg["From"], msg["To"], msg["Subject"] = s.email_from, to, subject
            msg.set_content(body)
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10) as smtp:
                smtp.starttls()
                if s.smtp_user:
                    smtp.login(s.smtp_user, s.smtp_password or "")
                smtp.send_message(msg)
            return True
        log.info("[email:console] to=%s subject=%s", to, subject)
        MOCK_OUTBOX.append({"channel": "email", "to": to, "subject": subject, "body": body})
        return True


class MockChannel:
    def __init__(self, name: str):
        self.name = name

    def send(self, to: str, subject: str, body: str) -> bool:
        if get_settings().is_production:
            log.info("[%s:mock] to=%s %s", self.name, to, subject)
        else:  # dev/demo only: show the body so one-time codes can be used without a real SMS gateway
            log.warning("[%s:mock] to=%s %s: %s", self.name, to, subject, body)
        MOCK_OUTBOX.append({"channel": self.name, "to": to, "subject": subject, "body": body})
        return True


def get_channel(name: str):
    if name == "email":
        return EmailChannel()
    return MockChannel(name)
