from dataclasses import replace

from app.modules.qualification.domain.entities import (
    ExtractedLeadFacts,
    LeadCategory,
    Purpose,
    QualificationPolicy,
    QualificationResult,
)


def _has(facts: ExtractedLeadFacts, field_name: str) -> bool:
    if field_name == "purpose":
        return facts.purpose != Purpose.UNKNOWN
    return getattr(facts, field_name) is not None


def qualify(facts: ExtractedLeadFacts, policy: QualificationPolicy) -> QualificationResult:
    """Deterministic scoring. The LLM extracts facts; this function decides — so results are
    explainable, testable, and stable across model changes."""

    # A caller who names a region or budget is evidently interested even if the extractor
    # did not emit an explicit relevance flag.
    if facts.is_relevant is None and (facts.target_region or facts.budget):
        facts = replace(facts, is_relevant=True)

    if facts.is_relevant is False:
        return QualificationResult(
            category=LeadCategory.NOT_INTERESTED,
            is_relevant=False,
            facts=facts,
            follow_up_needed=False,
            follow_up_reason=None,
            manager_handoff_needed=False,
            manager_handoff_reason=None,
        )

    missing = sorted(f for f in policy.hot_required_fields if not _has(facts, f))
    consent_ok = facts.agreed_to_broker_contact or not policy.hot_requires_broker_consent

    if facts.is_relevant and not missing and consent_ok:
        category = LeadCategory.HOT
    elif facts.is_relevant and (_has(facts, "target_region") or _has(facts, "budget")):
        category = LeadCategory.WARM
    else:
        # Relevance unknown (e.g. call cut off) or confirmed with no details.
        category = LeadCategory.COLD

    handoff = category == LeadCategory.HOT
    follow_up_reason: str | None = None
    if facts.wants_callback_later:
        follow_up_reason = facts.callback_note or "Customer asked to be called back later"
    elif facts.is_relevant is None:
        follow_up_reason = "Relevance not confirmed"
    elif category != LeadCategory.HOT:
        follow_up_reason = (
            f"Missing: {', '.join(missing)}" if missing else "Broker contact not agreed"
        )

    return QualificationResult(
        category=category,
        is_relevant=bool(facts.is_relevant),
        facts=facts,
        follow_up_needed=follow_up_reason is not None,
        follow_up_reason=follow_up_reason,
        manager_handoff_needed=handoff,
        manager_handoff_reason="Qualified hot lead — call back within 15 minutes"
        if handoff
        else None,
    )
