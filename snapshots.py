"""Shared limits and sensitive-field rules for snapshot and summary text."""

import re

SECRET = re.compile(
    r"passw(or)?d|secret|api[_-]?key|authorization|cookie|credential|private[_-]?key|"
    r"(?:^|[_-])(?:access[_-]?|refresh[_-]?|auth[_-]?|bot[_-]?)token$",
    re.I,
)
INLINE = re.compile(
    r"(?i)(bearer\s+|(?:token|password|secret|api[_-]?key|authorization)[\"']?\s*[:=]\s*[\"']?)([^\s&\"',}]+)"
)
SKIP = {
    "raw_message",
    "bot",
    "client",
    "trace",
    "span",
    "default_config_tmpl",
    "async_stream",
}


def clean(text: str, limit: int = 16384) -> str:
    """Limit untrusted strings and strip inline secrets and binary payloads."""
    if text.startswith(("base64://", "data:image/", "data:audio/", "data:video/")):
        return f"<media · {len(text)} chars>"
    part = text[:limit].encode("utf-8", "replace").decode()
    part = INLINE.sub(r"\1••••", part)
    return part if len(text) <= limit else part + f"… [截断，原长 {len(text)}]"
