"""Per-market defaults. A tenant picks its market in settings ("market": "RU" | "UZ");
explicit settings (timezone, default_country_code) still win."""

MARKET_DEFAULTS: dict[str, dict[str, str]] = {
    "RU": {"timezone": "Europe/Moscow", "country_code": "7"},
    "UZ": {"timezone": "Asia/Tashkent", "country_code": "998"},
}
DEFAULT_MARKET = "RU"  # primary market


def market_of(settings: dict | None) -> str:
    market = str((settings or {}).get("market") or DEFAULT_MARKET).upper()
    return market if market in MARKET_DEFAULTS else DEFAULT_MARKET


def timezone_of(settings: dict | None) -> str:
    return (settings or {}).get("timezone") or MARKET_DEFAULTS[market_of(settings)]["timezone"]


def country_code_default(settings: dict | None) -> str:
    return MARKET_DEFAULTS[market_of(settings)]["country_code"]
