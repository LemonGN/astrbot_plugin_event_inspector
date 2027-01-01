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

DATA_URI = re.compile(r"data:([\w.+-]+/[\w.+-]+)?(?:;[^,\s]*)?,", re.I)
INLINE_MEDIA = re.compile(
    r"(?:base64://|data:[^,\s]{0,250};base64,)[A-Za-z0-9+/_-]+={0,2}", re.I
)
BASE64 = re.compile(r"[A-Za-z0-9+/_\r\n-]+={0,2}")
MEDIA_PREFIXES = {
    "iVBORw0KGgo": "image/png",
    "/9j/": "image/jpeg",
    "R0lGOD": "image/gif",
    "UklGR": "RIFF",
    "T2dnUw": "audio/ogg",
    "SUQz": "audio/mpeg",
    "JVBERi0": "application/pdf",
}


def media_type(text):
    """Identify media references without decoding the body into another buffer."""
    if text[:9].lower() == "base64://":
        return "Base64"
    if text[:5].lower() == "data:":
        match = DATA_URI.match(text, 0, 256)
        if match:
            return match[1] or "Data URI"
    if len(text) >= 16 and text.isascii():
        for prefix, mime in MEDIA_PREFIXES.items():
            if text.startswith(prefix) and BASE64.fullmatch(text):
                return mime
        # Bare encoded data can also appear as an unnamed return value.
        # Avoid treating long runs of ordinary letters or IDs as media.
        if len(text) >= 256 and ("+" in text or "/" in text) and BASE64.fullmatch(text):
            return "Base64"
    return None


def clean(text: str, limit: int = 16384) -> str:
    """Limit untrusted strings and strip inline secrets and binary payloads."""
    if kind := media_type(text):
        return f"<{kind} · {len(text)} chars>"
    return clean_text(text, limit, summary=True)


def without_media(text, omit=None):
    """Keep text surrounding a data URI, e.g. Markdown or a JSON argument."""

    def replace(match):
        value = match[0]
        if omit:
            omit("媒体数据", hash(value))
        return f"<{media_type(value) or 'Base64'} · {len(value)} 字符>"

    return INLINE_MEDIA.sub(replace, text)


def clean_text(text: str, limit: int, *, summary=False) -> str:
    part = text[:limit].encode("utf-8", "replace").decode()
    if summary and "base64" in part.lower():
        part = without_media(part)
    part = INLINE.sub(r"\1••••", part)
    if len(text) <= limit:
        return part
    return part + (f"… [截断，原长 {len(text)}]" if summary else "…")
