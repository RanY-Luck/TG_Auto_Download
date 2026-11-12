from urllib.parse import unquote, urlsplit


def parse_telegram_proxy_url(value):
    """Convert an optional proxy URL to Telethon's proxy configuration."""
    if not value or not value.strip():
        return None

    try:
        parsed = urlsplit(value.strip())
        host = parsed.hostname
        port = parsed.port
        if (
            parsed.scheme not in {"socks5", "socks4", "http"}
            or not host
            or any(character.isspace() for character in host)
            or not port
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError

        return {
            "proxy_type": parsed.scheme,
            "addr": host,
            "port": port,
            "rdns": True,
            "username": unquote(parsed.username) if parsed.username is not None else None,
            "password": unquote(parsed.password) if parsed.password is not None else None,
        }
    except ValueError:
        # A parsing exception may contain credentials from the URL; do not chain it.
        raise ValueError(
            "Invalid TELEGRAM_PROXY_URL: use socks5://, socks4:// or http:// with a host and port."
        ) from None
