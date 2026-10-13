import pytest

from app.modules.campaign.domain.entities import InvalidPhoneNumberError, normalize_phone
from app.modules.notification.application.formatting import hot_lead_card
from app.modules.voice.domain.entities import CallStatus, can_transition, status_from_ended_reason
from app.modules.voice.infrastructure.vapi_payload import parse_end_of_call_report


@pytest.mark.parametrize(
    ("reason", "speech", "expected"),
    [
        ("customer-did-not-answer", False, CallStatus.NO_ANSWER),
        ("customer-busy", False, CallStatus.BUSY),
        ("voicemail", False, CallStatus.VOICEMAIL),
        ("customer-ended-call", True, CallStatus.COMPLETED),
        ("silence-timed-out", False, CallStatus.NO_ANSWER),
        ("customer-ended-call", False, CallStatus.NO_ANSWER),
        ("some-new-reason", True, CallStatus.COMPLETED),
        ("pipeline-error-openai-llm-failed", False, CallStatus.FAILED),
        (None, False, CallStatus.FAILED),
    ],
)
def test_status_from_ended_reason(reason, speech, expected):
    assert status_from_ended_reason(reason, speech) == expected


def test_transitions_only_move_forward():
    assert can_transition(CallStatus.INITIATED, CallStatus.RINGING)
    assert not can_transition(CallStatus.ANSWERED, CallStatus.RINGING)
    assert not can_transition(CallStatus.COMPLETED, CallStatus.ANSWERED)
    assert can_transition(CallStatus.RINGING, CallStatus.NO_ANSWER)


@pytest.mark.parametrize("raw", ["+998 90 123-45-67", "00998901234567", "+998(90)1234567"])
def test_normalize_phone(raw):
    assert normalize_phone(raw) == "+998901234567"


@pytest.mark.parametrize(
    "raw", ["90 123 45 67", "901234567", "998901234567", "8 90 123-45-67", "(90) 123.45.67"]
)
def test_normalize_local_uzbek_formats(raw):
    assert normalize_phone(raw) == "+998901234567"


def test_normalize_with_other_default_country():
    assert normalize_phone("8 916 123-45-67", "7") == "+79161234567"
    assert normalize_phone("79161234567", "7") == "+79161234567"
    assert normalize_phone("+998901234567", "7") == "+998901234567"  # explicit + wins


@pytest.mark.parametrize("raw", ["12", "+0123", "abc", "+99890123456789012", ""])
def test_normalize_phone_rejects(raw):
    with pytest.raises(InvalidPhoneNumberError):
        normalize_phone(raw)


def test_strict_mode_without_default_country():
    with pytest.raises(InvalidPhoneNumberError):
        normalize_phone("901234567", None)


def test_parse_end_of_call_report_handles_both_shapes():
    msg = {
        "type": "end-of-call-report",
        "endedReason": "customer-ended-call",
        "call": {"id": "c1", "analysis": {"summary": "S", "structuredData": {"is_relevant": True}}},
        "artifact": {
            "messages": [
                {"role": "system", "message": "prompt"},
                {"role": "bot", "message": "Здравствуйте"},
                {"role": "user", "message": "Да, актуально"},
            ],
            "recording": {"mono": {"combinedUrl": "https://r/1.wav"}},
        },
        "startedAt": "2026-10-13T10:00:00Z",
        "endedAt": "2026-10-13T10:01:05.400Z",
        "cost": 0.07,
    }
    out = parse_end_of_call_report(msg)
    assert out.provider_call_id == "c1"
    assert out.status == CallStatus.COMPLETED
    assert out.duration_seconds == 65
    assert out.recording_url == "https://r/1.wav"
    assert out.transcript == [
        {"role": "assistant", "text": "Здравствуйте"},
        {"role": "user", "text": "Да, актуально"},
    ]
    assert out.summary == "S" and out.structured_data == {"is_relevant": True}


def test_parse_tolerates_garbage():
    out = parse_end_of_call_report({"call": "x", "artifact": [], "durationSeconds": "abc"})
    assert out.status == CallStatus.FAILED and out.transcript == [] and out.duration_seconds == 0


def test_hot_lead_card_escapes_html_and_rejects_non_https_links():
    card = hot_lead_card({"contact_name": "<b>x</b>", "recording_url": "javascript:alert(1)"})
    assert "&lt;b&gt;x&lt;/b&gt;" in card
    assert "javascript" not in card


def test_dashboard_field_names_are_mapped_to_canonical_keys():
    from app.modules.voice.infrastructure.vapi_payload import canonical_structured_data

    msg = {
        "analysis": {
            "structuredData": {
                "Region": "Ташкент, Мирабад",
                "Budget": 85000,
                "investment_intent": "Для инвестиций",
            }
        }
    }
    assert canonical_structured_data(msg) == {
        "target_region": "Ташкент, Мирабад",
        "budget": "85 000",
        "purpose": "INVESTMENT",
    }


def test_structured_outputs_artifact_shape_and_boolean_intent():
    from app.modules.voice.infrastructure.vapi_payload import canonical_structured_data

    msg = {
        "artifact": {
            "structuredOutputs": {
                "so-1": {"name": "lead", "result": {"region": "Юнусабад", "is_investment": False}},
                "so-2": {"name": "budget", "result": "100-120 тыс $"},
            }
        }
    }
    assert canonical_structured_data(msg) == {
        "target_region": "Юнусабад",
        "budget": "100-120 тыс $",
        "purpose": "OWN_USE",
    }
    assert canonical_structured_data({}) is None
