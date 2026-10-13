import re
from dataclasses import dataclass
from uuid import UUID

_E164 = re.compile(r"^\+[1-9]\d{7,14}$")


# Contact placeholder for inbound/web calls with no caller ID.
ANONYMOUS_CALLER = "anonymous"


class InvalidPhoneNumberError(ValueError):
    pass


DEFAULT_COUNTRY_CODE = "998"  # Uzbekistan; per-tenant override: settings.default_country_code


def normalize_phone(raw: str, default_country_code: str | None = DEFAULT_COUNTRY_CODE) -> str:
    """Normalise to E.164. Accepts international (+998…, 00998…) and, given the tenant's
    default country code, local formats agencies export from CRMs/Excel:
    "90 123 45 67", "998901234567", "8 90 123-45-67" (UZ trunk 8), "8 916 …" (RU/KZ)."""
    cleaned = re.sub(r"[\s\-().]", "", raw or "")
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    if not cleaned.startswith("+") and cleaned.isdigit() and default_country_code:
        cc = default_country_code.lstrip("+")
        if cc == "7" and len(cleaned) == 11 and cleaned[0] == "8":
            cleaned = "+7" + cleaned[1:]  # Russian/Kazakh trunk prefix
        elif cleaned.startswith(cc) and len(cleaned) > len(cc) + 7:
            cleaned = "+" + cleaned
        else:
            national = (
                cleaned[1:] if cc == "998" and len(cleaned) == 10 and cleaned[0] == "8" else cleaned
            )
            national = national.lstrip("0")
            if 7 <= len(national) <= 10:
                cleaned = "+" + cc + national
    if not _E164.match(cleaned):
        raise InvalidPhoneNumberError(f"Phone number must be in E.164 format, got {raw!r}")
    return cleaned


def country_code_of(settings: dict | None) -> str:
    from app.modules.tenant.domain.market import country_code_default

    fallback = country_code_default(settings)
    value = str((settings or {}).get("default_country_code") or fallback).lstrip("+")
    return value if value.isdigit() and 1 <= len(value) <= 3 else fallback


@dataclass(frozen=True, slots=True)
class Contact:
    id: UUID
    tenant_id: UUID
    phone_number: str
    first_name: str | None
