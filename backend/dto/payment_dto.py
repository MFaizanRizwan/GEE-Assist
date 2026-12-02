"""GEE-Assist Pro DTOs: the plan (price, where to pay) and the payments users submit for review."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from backend.dto.user_dto import _parse_datetime

PAYMENT_PENDING = "pending"
PAYMENT_APPROVED = "approved"
PAYMENT_REJECTED = "rejected"

# Shown when the server cannot be asked (the server's own values win when it answers).
DEFAULT_METHODS: tuple[tuple[str, str], ...] = (
    ("easypaisa", "Easypaisa"), ("jazzcash", "JazzCash"), ("sadapay", "SadaPay"),
)


@dataclass(frozen=True)
class ProPlanDTO:
    """What Pro costs, the mobile account to pay, and the signed-in user's own Pro status."""

    price_pkr: int
    duration_days: int
    receiver_number: str
    receiver_name: str
    methods: tuple[tuple[str, str], ...] = DEFAULT_METHODS   # (id, label)
    is_pro: bool = False
    lifetime: bool = False
    pro_expires_at: datetime | None = None
    pending_payment_id: str | None = None

    @property
    def local_receiver_number(self) -> str:
        """+923001234567 written the way it is typed into a wallet app: 0300 1234567."""
        number = self.receiver_number
        if number.startswith("+92") and len(number) == 13:
            return f"0{number[3:6]} {number[6:]}"
        return number

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "ProPlanDTO":
        methods = tuple((m["id"], m.get("label") or m["id"].title()) for m in data.get("methods") or [])
        return cls(
            price_pkr=int(data["price_pkr"]),
            duration_days=int(data["duration_days"]),
            receiver_number=data["receiver_number"],
            receiver_name=data.get("receiver_name") or "",
            methods=methods or DEFAULT_METHODS,
            is_pro=bool(data.get("is_pro")),
            lifetime=bool(data.get("lifetime")),
            pro_expires_at=_parse_datetime(data.get("pro_expires_at")),
            pending_payment_id=data.get("pending_payment_id"),
        )


@dataclass(frozen=True)
class NewPaymentDTO:
    """What the Get Pro form collects after the user has sent the money."""

    method: str
    sender_number: str
    transaction_id: str

    def to_api(self) -> dict[str, str]:
        return {"method": self.method, "sender_number": self.sender_number, "transaction_id": self.transaction_id}


@dataclass(frozen=True)
class PaymentDTO:
    id: str
    user_id: str
    method: str
    sender_number: str
    transaction_id: str
    amount_pkr: int
    status: str
    created_at: datetime | None = None
    reviewed_at: datetime | None = None
    note: str | None = None
    pro_expires_at: datetime | None = None
    username: str | None = None
    full_name: str | None = None
    email: str | None = None

    @property
    def method_label(self) -> str:
        return dict(DEFAULT_METHODS).get(self.method, self.method.title())

    @property
    def is_pending(self) -> bool:
        return self.status == PAYMENT_PENDING

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "PaymentDTO":
        return cls(
            id=str(data["id"]),
            user_id=str(data["user_id"]),
            method=data["method"],
            sender_number=data["sender_number"],
            transaction_id=data["transaction_id"],
            amount_pkr=int(data.get("amount_pkr", 0)),
            status=data["status"],
            created_at=_parse_datetime(data.get("created_at")),
            reviewed_at=_parse_datetime(data.get("reviewed_at")),
            note=data.get("note"),
            pro_expires_at=_parse_datetime(data.get("pro_expires_at")),
            username=data.get("username"),
            full_name=data.get("full_name"),
            email=data.get("email"),
        )


@dataclass(frozen=True)
class PaymentPageDTO:
    total: int
    items: list[PaymentDTO] = field(default_factory=list)
    skip: int = 0
    limit: int = 50

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "PaymentPageDTO":
        return cls(
            total=int(data.get("total", 0)),
            items=[PaymentDTO.from_api(item) for item in data.get("items") or []],
            skip=int(data.get("skip", 0)),
            limit=int(data.get("limit", 50)),
        )
