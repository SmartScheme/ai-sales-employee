import ipaddress
from urllib.parse import urlsplit


class UnsafeUrlError(ValueError):
    pass


def validate_outbound_webhook_url(url: str) -> str:
    """Tenant-supplied URLs are called by our servers: allow only public HTTPS hosts.
    (DNS-rebinding protection would need resolve-time checks; acceptable for admin-set URLs.)"""
    parts = urlsplit(url.strip())
    if parts.scheme != "https" or not parts.hostname:
        raise UnsafeUrlError("Webhook URL must be an https:// URL")
    host = parts.hostname.lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise UnsafeUrlError("Webhook URL must point to a public host")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return url.strip()
    if not ip.is_global:
        raise UnsafeUrlError("Webhook URL must point to a public host")
    return url.strip()
