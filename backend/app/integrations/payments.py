"""Payment gateway adapters.

Only a sandbox/mock gateway ships with the platform. Real payment capture is out of scope; a real gateway adapter
implements the same interface (create_order, verify_webhook, parse_event) and is selected with PAYMENT_PROVIDER.
The platform never sees or stores card numbers, bank account numbers or UPI PINs — only gateway references.
"""

from __future__ import annotations

import json
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.core.config import get_settings
from app.core.security import constant_time_equals, hmac_sha256

SIGNATURE_HEADER = "X-Mock-Signature"


@dataclass
class GatewayOrder:
    order_id: str
    checkout_url: str


@dataclass
class GatewayEvent:
    event_id: str
    event_type: str  # payment.succeeded | payment.failed
    order_id: str
    gateway_payment_id: str | None
    amount: Decimal
    failure_reason: str | None
    raw: dict[str, Any]


class PaymentGateway(ABC):
    name: str

    @abstractmethod
    def create_order(self, *, payment_id: uuid.UUID, amount: Decimal, currency: str) -> GatewayOrder: ...

    @abstractmethod
    def verify_webhook(self, body: bytes, headers: dict[str, str]) -> bool: ...

    @abstractmethod
    def parse_event(self, body: bytes) -> GatewayEvent: ...


class MockGateway(PaymentGateway):
    """Sandbox gateway. Checkout happens on a platform-hosted mock page; completing it produces a webhook event that
    is signed with PAYMENT_WEBHOOK_SECRET and processed exactly like a real provider's webhook."""

    name = "mock"

    def create_order(self, *, payment_id: uuid.UUID, amount: Decimal, currency: str) -> GatewayOrder:
        order_id = f"mock_order_{uuid.uuid4().hex[:20]}"
        base = get_settings().frontend_base_url.rstrip("/")
        return GatewayOrder(order_id=order_id, checkout_url=f"{base}/pay/mock/{order_id}")

    def sign(self, body: bytes) -> str:
        return hmac_sha256(get_settings().payment_webhook_secret, body)

    def verify_webhook(self, body: bytes, headers: dict[str, str]) -> bool:
        sig = next((v for k, v in headers.items() if k.lower() == SIGNATURE_HEADER.lower()), None)
        return bool(sig) and constant_time_equals(sig, self.sign(body))

    def build_event(self, *, order_id: str, amount: Decimal, success: bool) -> bytes:
        payload = {
            "id": f"evt_{uuid.uuid4().hex[:24]}",
            "type": "payment.succeeded" if success else "payment.failed",
            "data": {"order_id": order_id, "payment_id": f"mock_pay_{uuid.uuid4().hex[:16]}" if success else None,
                     "amount": str(amount), "failure_reason": None if success else "Declined in sandbox"},
        }
        return json.dumps(payload, separators=(",", ":")).encode()

    def parse_event(self, body: bytes) -> GatewayEvent:
        d = json.loads(body)
        data = d.get("data") or {}
        return GatewayEvent(event_id=str(d["id"]), event_type=str(d["type"]), order_id=str(data["order_id"]),
                            gateway_payment_id=data.get("payment_id"), amount=Decimal(str(data["amount"])),
                            failure_reason=data.get("failure_reason"), raw=d)


def get_gateway(name: str | None = None) -> PaymentGateway:
    name = name or get_settings().payment_provider
    if name == "mock":
        return MockGateway()
    raise ValueError(f"Unknown payment provider {name}")
