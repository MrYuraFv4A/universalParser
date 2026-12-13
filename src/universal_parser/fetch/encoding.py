from __future__ import annotations

import codecs
import re

from charset_normalizer import from_bytes

_META_CHARSET_RE = re.compile(
    rb"""<meta[^>]+charset\s*=\s*["']?\s*([a-zA-Z0-9_\-]+)""", re.IGNORECASE
)
_META_HTTP_EQUIV_RE = re.compile(
    rb"""<meta[^>]+http-equiv\s*=\s*["']?content-type["']?[^>]+content\s*=\s*["'][^"']*charset\s*=\s*([a-zA-Z0-9_\-]+)""",
    re.IGNORECASE,
)
_HEADER_CHARSET_RE = re.compile(r"charset\s*=\s*[\"']?([a-zA-Z0-9_\-]+)", re.IGNORECASE)


def charset_from_headers(content_type: str | None) -> str | None:
    if not content_type:
        return None
    match = _HEADER_CHARSET_RE.search(content_type)
    return match.group(1) if match else None


def charset_from_html(content: bytes) -> str | None:
    head = content[:8192]
    match = _META_CHARSET_RE.search(head) or _META_HTTP_EQUIV_RE.search(head)
    return match.group(1).decode("ascii", "ignore") if match else None


def _try_decode(content: bytes, encoding: str | None) -> str | None:
    if not encoding:
        return None
    try:
        codecs.lookup(encoding)
    except LookupError:
        return None
    try:
        return content.decode(encoding)
    except (UnicodeDecodeError, LookupError):
        return None


def decode_html(content: bytes, content_type: str | None = None) -> str:
    """Decode HTML bytes using BOM, HTTP charset, meta charset, then detection."""
    if not content:
        return ""

    for bom, encoding in (
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ):
        if content.startswith(bom):
            decoded = _try_decode(content, encoding)
            if decoded is not None:
                return decoded

    for encoding in (
        charset_from_headers(content_type),
        charset_from_html(content),
    ):
        decoded = _try_decode(content, encoding)
        if decoded is not None:
            return decoded

    decoded = _try_decode(content, "utf-8")
    if decoded is not None:
        return decoded

    best = from_bytes(content).best()
    if best is not None:
        decoded = _try_decode(content, best.encoding)
        if decoded is not None:
            return decoded

    return content.decode("cp1251", errors="replace")
