import hashlib
import hmac
import secrets

API_KEY_PREFIX = "sk_live_"


def generate_api_key() -> str:
    return API_KEY_PREFIX + secrets.token_urlsafe(32)


def hash_api_key(raw_key: str) -> str:
    # Keys are 256-bit random tokens, so a fast hash is sufficient (no brute-force surface).
    return hashlib.sha256(raw_key.encode()).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
