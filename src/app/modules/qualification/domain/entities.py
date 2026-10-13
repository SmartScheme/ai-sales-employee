from dataclasses import dataclass, field
from enum import StrEnum


class LeadCategory(StrEnum):
    HOT = "HOT"
    WARM = "WARM"
    COLD = "COLD"
    NOT_INTERESTED = "NOT_INTERESTED"


class Purpose(StrEnum):
    OWN_USE = "OWN_USE"
    INVESTMENT = "INVESTMENT"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class ExtractedLeadFacts:
    """Facts the LLM extracted from the conversation. Untrusted: validated before scoring."""

    is_relevant: bool | None
    target_region: str | None
    budget: str | None
    purpose: Purpose
    agreed_to_broker_contact: bool
    wants_callback_later: bool
    callback_note: str | None
    asked_not_to_call: bool = False

    @classmethod
    def from_raw(cls, raw: dict | None) -> "ExtractedLeadFacts":
        raw = raw or {}

        def text(key: str) -> str | None:
            value = raw.get(key)
            if not isinstance(value, str):
                return None
            value = value.strip()[:255]
            return value or None

        def flag(key: str) -> bool | None:
            value = raw.get(key)
            return value if isinstance(value, bool) else None

        try:
            purpose = Purpose(str(raw.get("purpose", "")).upper())
        except ValueError:
            purpose = Purpose.UNKNOWN

        return cls(
            is_relevant=flag("is_relevant"),
            target_region=text("target_region"),
            budget=text("budget"),
            purpose=purpose,
            agreed_to_broker_contact=flag("agreed_to_broker_contact") is True,
            wants_callback_later=flag("wants_callback_later") is True,
            callback_note=text("callback_note"),
            asked_not_to_call=flag("asked_not_to_call") is True,
        )


@dataclass(frozen=True, slots=True)
class QualificationPolicy:
    """Per-tenant scoring rules. Defaults match the reactivation script."""

    hot_required_fields: frozenset[str] = field(
        default_factory=lambda: frozenset({"target_region", "budget"})
    )
    # Off by default: inbound callers asked for contact themselves, and dashboard-configured
    # extractors often have no consent field. Enable per tenant for outbound reactivation.
    hot_requires_broker_consent: bool = False

    @classmethod
    def from_tenant_settings(cls, settings: dict) -> "QualificationPolicy":
        cfg = settings.get("qualification") or {}
        allowed = {"target_region", "budget", "purpose"}
        fields = cfg.get("hot_required_fields")
        return cls(
            hot_required_fields=frozenset(f for f in fields if f in allowed)
            if isinstance(fields, list)
            else cls().hot_required_fields,
            hot_requires_broker_consent=bool(cfg.get("hot_requires_broker_consent", False)),
        )


@dataclass(frozen=True, slots=True)
class QualificationResult:
    category: LeadCategory
    is_relevant: bool
    facts: ExtractedLeadFacts
    follow_up_needed: bool
    follow_up_reason: str | None
    manager_handoff_needed: bool
    manager_handoff_reason: str | None
