"""Opt-in HTTPS routing. Proxy endpoints are process settings, never tool arguments."""
from urllib.parse import urlsplit


def valid_proxy(value: str) -> bool:
    """Reject credentials, paths and malformed ports without echoing the endpoint."""
    try:
        address = urlsplit(value)
        return bool(address.scheme in {"http", "https"} and address.hostname and address.port
                    and address.username is None and address.password is None
                    and address.path in ("", "/") and not address.query and not address.fragment
                    and not any(c.isspace() or ord(c) < 32 or c in "\\?#" for c in value))
    except ValueError:
        return False
