from __future__ import annotations

import re
from difflib import SequenceMatcher

from lxml import etree

WHITESPACE_RE = re.compile(r"[\s\u00a0\u202f\u2007]+")
ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
BLOCK_SEPARATOR_TAGS = {
    "address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt",
    "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
    "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section", "table",
    "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
}
PUNCT_ONLY_RE = re.compile(r"^[\s\W_]+$", re.UNICODE)


def normalize_ws(text: str | None) -> str:
    if not text:
        return ""
    text = ZERO_WIDTH_RE.sub("", text)
    text = WHITESPACE_RE.sub(" ", text)
    return text.strip()


def clean_text(text: str | None) -> str:
    """Collapse whitespace and fix the most common extraction artefacts."""
    text = normalize_ws(text)
    if not text:
        return ""
    # Remove empty brackets left after icon removal.
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"\[\s*\]", "", text)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    return text.strip()


def collect_text(el: etree._Element) -> str:
    """Like ``text_content`` but keeps word boundaries between block elements."""
    parts: list[str] = []

    def walk(node: etree._Element) -> None:
        if node.text:
            parts.append(node.text)
        for child in node:
            if not isinstance(child.tag, str):
                if child.tail:
                    parts.append(child.tail)
                continue
            tag = child.tag.lower()
            is_block = tag in BLOCK_SEPARATOR_TAGS
            if is_block:
                parts.append(" ")
            walk(child)
            if is_block:
                parts.append(" ")
            if child.tail:
                parts.append(child.tail)

    walk(el)
    return clean_text("".join(parts))


def direct_text(el: etree._Element, stop_tags: set[str] | None = None) -> str:
    """Text of an element excluding nested containers from ``stop_tags``."""
    stop_tags = stop_tags or {"ul", "ol", "table", "dl"}
    parts: list[str] = []

    def walk(node: etree._Element) -> None:
        if node.text:
            parts.append(node.text)
        for child in node:
            if not isinstance(child.tag, str):
                if child.tail:
                    parts.append(child.tail)
                continue
            if child.tag.lower() not in stop_tags:
                parts.append(" ")
                walk(child)
                parts.append(" ")
            if child.tail:
                parts.append(child.tail)

    walk(el)
    return clean_text("".join(parts))


def text_of(el: etree._Element) -> str:
    return clean_text(el.text_content())


def link_density(el: etree._Element) -> float:
    total = len(text_of(el))
    if total == 0:
        return 1.0
    link_len = sum(len(text_of(a)) for a in el.iter("a"))
    return min(1.0, link_len / total)


def link_count(el: etree._Element) -> int:
    return sum(1 for _ in el.iter("a"))


def css_path(el: etree._Element, max_classes: int = 2) -> str:
    parts: list[str] = []
    node: etree._Element | None = el
    while node is not None and isinstance(node.tag, str) and node.tag.lower() != "html":
        tag = node.tag.lower()
        node_id = (node.get("id") or "").strip()
        if node_id:
            parts.append(f"{tag}#{node_id}")
            break
        classes = (node.get("class") or "").split()
        suffix = "".join(f".{c}" for c in classes[:max_classes])
        parts.append(f"{tag}{suffix}")
        node = node.getparent()
    return " > ".join(reversed(parts)) or el.tag


def xpath_of(el: etree._Element) -> str | None:
    try:
        return el.getroottree().getpath(el)
    except Exception:
        return None


def normalized_key(text: str) -> str:
    text = text.lower().replace("ё", "е")
    text = re.sub(r"[\W_]+", "", text, flags=re.UNICODE)
    return text


def shingles(text: str, size: int = 3) -> set[str]:
    text = normalized_key(text)
    if len(text) <= size:
        return {text} if text else set()
    return {text[i : i + size] for i in range(len(text) - size + 1)}


def jaccard(a: str, b: str) -> float:
    sa, sb = shingles(a), shingles(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def is_meaningful(text: str, min_chars: int = 2) -> bool:
    if len(text) < min_chars:
        return False
    if PUNCT_ONLY_RE.match(text):
        return False
    return True


def truncate(text: str, limit: int = 300) -> str:
    text = normalize_ws(text)
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rstrip()
    space = cut.rfind(" ")
    if space >= int(limit * 0.6):
        cut = cut[:space]
    return cut.rstrip(" ,;:-—–") + "…"


def wrap_text(text: str, width: int, indent: str = "") -> str:
    """Simple greedy word wrap that preserves explicit newlines."""
    if width <= 0:
        return text
    result: list[str] = []
    for paragraph in text.split("\n"):
        words = paragraph.split()
        if not words:
            result.append("")
            continue
        line = indent
        for word in words:
            candidate = f"{line} {word}" if line.strip() else f"{indent}{word}"
            if len(candidate) > width and line.strip():
                result.append(line.rstrip())
                line = f"{indent}{word}"
            else:
                line = candidate
        result.append(line.rstrip())
    return "\n".join(result)
