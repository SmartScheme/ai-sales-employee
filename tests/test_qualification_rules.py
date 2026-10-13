from app.modules.qualification.domain.entities import (
    ExtractedLeadFacts,
    LeadCategory,
    Purpose,
    QualificationPolicy,
)
from app.modules.qualification.domain.rules import qualify

POLICY = QualificationPolicy()


def facts(**raw):
    return ExtractedLeadFacts.from_raw(raw)


def test_not_relevant_is_not_interested():
    r = qualify(facts(is_relevant=False, budget="100k"), POLICY)
    assert r.category == LeadCategory.NOT_INTERESTED
    assert not r.manager_handoff_needed and not r.follow_up_needed


def test_full_answers_with_consent_is_hot():
    r = qualify(
        facts(
            is_relevant=True,
            target_region="Юнусабад",
            budget="100 000 $",
            purpose="investment",
            agreed_to_broker_contact=True,
        ),
        POLICY,
    )
    assert r.category == LeadCategory.HOT
    assert r.manager_handoff_needed
    assert r.facts.purpose == Purpose.INVESTMENT


def test_consent_only_required_when_policy_says_so():
    f = facts(is_relevant=True, target_region="Юнусабад", budget="100k")
    assert qualify(f, POLICY).category == LeadCategory.HOT
    strict = QualificationPolicy(hot_requires_broker_consent=True)
    r = qualify(f, strict)
    assert r.category == LeadCategory.WARM
    assert r.follow_up_reason == "Broker contact not agreed"


def test_relevance_inferred_from_region_or_budget():
    r = qualify(facts(target_region="Дубай", budget="300k"), POLICY)
    assert r.is_relevant and r.category == LeadCategory.HOT


def test_partial_answers_is_warm_with_missing_reason():
    r = qualify(
        facts(is_relevant=True, target_region="Чиланзар", agreed_to_broker_contact=True), POLICY
    )
    assert r.category == LeadCategory.WARM
    assert r.follow_up_reason == "Missing: budget"


def test_relevant_without_details_is_cold():
    assert qualify(facts(is_relevant=True), POLICY).category == LeadCategory.COLD


def test_missing_extraction_is_cold_not_crash():
    r = qualify(ExtractedLeadFacts.from_raw(None), POLICY)
    assert r.category == LeadCategory.COLD
    assert r.follow_up_reason == "Relevance not confirmed"


def test_malformed_llm_output_is_sanitised():
    f = facts(is_relevant="yes", budget=123, target_region="   ", purpose="flip")
    assert f.is_relevant is None and f.budget is None and f.target_region is None
    assert f.purpose == Purpose.UNKNOWN


def test_callback_request_drives_follow_up():
    r = qualify(
        facts(is_relevant=True, wants_callback_later=True, callback_note="после 18:00"), POLICY
    )
    assert r.follow_up_reason == "после 18:00"


def test_tenant_policy_can_relax_hot_rules():
    policy = QualificationPolicy.from_tenant_settings(
        {
            "qualification": {
                "hot_required_fields": ["budget", "bogus"],
                "hot_requires_broker_consent": False,
            }
        }
    )
    assert policy.hot_required_fields == frozenset({"budget"})
    assert qualify(facts(is_relevant=True, budget="50k"), policy).category == LeadCategory.HOT
