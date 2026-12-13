from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse


def host_of(url: str) -> str:
    try:
        return urlparse(url).netloc.lower()
    except Exception:
        return ""


def path_of(url: str) -> str:
    try:
        return urlparse(url).path or "/"
    except Exception:
        return "/"


def resolve(base_url: str, href: str | None) -> str | None:
    if not href:
        return None
    href = href.strip()
    if not href:
        return None
    try:
        return urljoin(base_url, href)
    except Exception:
        return href


def is_absolute(url: str) -> bool:
    return bool(re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url))


def url_signals(url: str) -> list[str]:
    """Return normalized facts about the URL used by the classifier."""
    parsed = urlparse(url)
    signals = [f"path:{parsed.path or '/'}"]
    if parsed.query:
        signals.append(f"query:{parsed.query.lower()}")
    if parsed.fragment:
        signals.append(f"fragment:{parsed.fragment.lower()}")
    return signals
