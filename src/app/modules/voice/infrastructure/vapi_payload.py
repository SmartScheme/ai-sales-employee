"""Translates Vapi server messages into our domain types. All Vapi-shape knowledge lives here."""

import json
from datetime import datetime
from typing import Any

from app.modules.voice.domain.entities import CallOutcome, status_from_ended_reason

_ROLE_MAP = {"bot": "assistant", "assistant": "assistant", "user": "user"}


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def call_id_of(message: dict) -> str | None:
    return _dict(message.get("call")).get("id")


def metadata_of(message: dict) -> dict:
    return _dict(_dict(message.get("call")).get("metadata"))


def _recording_url(message: dict, artifact: dict) -> str | None:
    for candidate in (artifact.get("recordingUrl"), message.get("recordingUrl")):
        if isinstance(candidate, str) and candidate:
            return candidate
    recording = _dict(artifact.get("recording"))
    mono = _dict(recording.get("mono"))
    return mono.get("combinedUrl") or recording.get("stereoUrl")


def _transcript(message: dict, artifact: dict) -> list[dict[str, str]]:
    raw = artifact.get("messages") or message.get("messages") or []
    turns: list[dict[str, str]] = []
    for item in raw if isinstance(raw, list) else []:
        item = _dict(item)
        role = _ROLE_MAP.get(item.get("role", ""))
        text = item.get("message")
        if role and isinstance(text, str) and text.strip():
            turns.append({"role": role, "text": text.strip()})
    return turns


def parse_end_of_call_report(message: dict) -> CallOutcome:
    call = _dict(message.get("call"))
    artifact = _dict(message.get("artifact"))
    analysis = _dict(message.get("analysis")) or _dict(call.get("analysis"))
    transcript = _transcript(message, artifact)

    started = _parse_dt(message.get("startedAt") or call.get("startedAt"))
    ended = _parse_dt(message.get("endedAt") or call.get("endedAt"))
    duration = message.get("durationSeconds")
    if not isinstance(duration, int | float):
        duration = (ended - started).total_seconds() if started and ended else 0

    ended_reason = message.get("endedReason") or call.get("endedReason")
    cost = message.get("cost", call.get("cost"))
    structured = canonical_structured_data(message)

    return CallOutcome(
        provider_call_id=call.get("id", ""),
        status=status_from_ended_reason(
            ended_reason, has_user_speech=any(t["role"] == "user" for t in transcript)
        ),
        ended_reason=ended_reason,
        duration_seconds=max(0, round(duration)),
        recording_url=_recording_url(message, artifact),
        transcript=transcript,
        summary=analysis.get("summary") if isinstance(analysis.get("summary"), str) else None,
        structured_data=structured,
        raw_structured_data=raw_structured_data(message) or None,
        ai_score=ai_score_of(message),
        ended_at=ended,
        cost_usd=float(cost) if isinstance(cost, int | float) else None,
    )


# --- Inbound-call routing -------------------------------------------------------------------


def phone_number_id_of(message: dict) -> str | None:
    call = _dict(message.get("call"))
    return call.get("phoneNumberId") or _dict(message.get("phoneNumber")).get("id")


def assistant_id_of(message: dict) -> str | None:
    call = _dict(message.get("call"))
    return call.get("assistantId") or _dict(message.get("assistant")).get("id")


def customer_number_of(message: dict) -> str | None:
    call = _dict(message.get("call"))
    customer = _dict(call.get("customer")) or _dict(message.get("customer"))
    number = customer.get("number")
    return number if isinstance(number, str) and number.strip() else None


# --- Structured data ------------------------------------------------------------------------
# Field names are configured by hand in the Vapi dashboard, so accept common variants and map
# them onto our canonical keys (see qualification.domain.entities.ExtractedLeadFacts).

_ALIASES: dict[str, tuple[str, ...]] = {
    "is_relevant": (
        "is_relevant",
        "relevant",
        "interested",
        "is_interested",
        "actual",
        "is_actual",
        "aktualno",
    ),
    "target_region": (
        "target_region",
        "region",
        "location",
        "city",
        "district",
        "area",
        "район",
        "город",
        "регион",
    ),
    "budget": ("budget", "budget_range", "price_range", "budget_usd", "бюджет"),
    "purpose": ("purpose", "intent", "investment_intent", "goal", "buying_purpose", "цель"),
    "agreed_to_broker_contact": (
        "agreed_to_broker_contact",
        "broker_contact",
        "agreed_to_callback",
        "manager_handoff",
        "wants_manager_call",
        "handoff",
    ),
    "wants_callback_later": ("wants_callback_later", "callback_later", "call_back_later"),
    "callback_note": ("callback_note", "callback_time", "follow_up_note"),
    "asked_not_to_call": ("asked_not_to_call", "do_not_call", "dnc"),
    "customer_name": ("customer_name", "client_name", "name", "first_name", "имя"),
    "property_type": ("property_type", "type", "object_type", "тип"),
    "timeline": ("timeline", "purchase_timeline", "when", "сроки"),
    "customer_mood": ("customer_mood", "mood", "sentiment"),
    "objections": ("objections", "возражения"),
    "next_step": ("next_step", "следующий_шаг"),
}
_INVESTMENT_WORDS = ("invest", "инвест", "аренд", "rent", "перепрод", "resale")
_OWN_USE_WORDS = ("own", "self", "себя", "прожив", "жить", "семь", "living", "personal")


def _purpose_from(value: Any) -> str:
    if isinstance(value, bool):  # e.g. "is_investment": true
        return "INVESTMENT" if value else "OWN_USE"
    text = str(value or "").strip().lower()
    if text.upper() in ("OWN_USE", "INVESTMENT", "UNKNOWN"):
        return text.upper()
    if any(w in text for w in _INVESTMENT_WORDS):
        return "INVESTMENT"
    if any(w in text for w in _OWN_USE_WORDS):
        return "OWN_USE"
    return "UNKNOWN"


def _flatten_structured_outputs(artifact: dict) -> dict:
    """artifact.structuredOutputs = {<id>: {"name": ..., "result": <object|scalar>}}"""
    merged: dict = {}
    for entry in _dict(artifact.get("structuredOutputs")).values():
        entry = _dict(entry)
        result = entry.get("result")
        if isinstance(result, dict):
            merged.update(result)
        elif entry.get("name"):
            merged[str(entry["name"])] = result
    return merged


def raw_structured_data(message: dict) -> dict:
    call = _dict(message.get("call"))
    artifact = _dict(message.get("artifact"))
    analysis = _dict(message.get("analysis")) or _dict(call.get("analysis"))
    return {**_flatten_structured_outputs(artifact), **_dict(analysis.get("structuredData"))}


def canonical_structured_data(message: dict) -> dict | None:
    raw = raw_structured_data(message)
    if not raw:
        return None
    lowered = {str(k).strip().lower(): v for k, v in raw.items()}
    out: dict[str, Any] = {}
    for canonical, names in _ALIASES.items():
        for name in names:
            if name in lowered and lowered[name] not in (None, ""):
                out[canonical] = lowered[name]
                break
    if "is_investment" in lowered and "purpose" not in out:
        out["purpose"] = lowered["is_investment"]
    if "purpose" in out:
        out["purpose"] = _purpose_from(out["purpose"])
    if isinstance(out.get("budget"), int | float):
        out["budget"] = f"{out['budget']:,}".replace(",", " ")
    return out


def tool_calls_of(message: dict) -> list[tuple[str, str, dict]]:
    """[(tool_call_id, function_name, arguments)] from a `tool-calls` message."""
    out = []
    for item in message.get("toolCallList") or []:
        item = _dict(item)
        fn = _dict(item.get("function"))
        args = fn.get("arguments")
        if isinstance(args, str):  # some providers send JSON-encoded arguments
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        if item.get("id") and fn.get("name"):
            out.append((str(item["id"]), str(fn["name"]), _dict(args)))
    return out


def ai_score_of(message: dict) -> int | None:
    """Vapi successEvaluation with a NumericScale rubric: "8", 8 or "8/10" -> 8 (1..10)."""
    call = _dict(message.get("call"))
    analysis = _dict(message.get("analysis")) or _dict(call.get("analysis"))
    raw = analysis.get("successEvaluation")
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, int | float):
        value = int(round(raw))
    else:
        digits = "".join(ch if ch.isdigit() else " " for ch in str(raw)).split()
        value = int(digits[0]) if digits else None
    return value if value is not None and 1 <= value <= 10 else None
