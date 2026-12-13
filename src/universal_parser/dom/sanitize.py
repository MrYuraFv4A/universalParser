from __future__ import annotations

import re

from ..config import Config
from ..utils.text import clean_text, css_path
from ..utils.money import extract_prices

REMOVE_TAGS = {
    "script", "style", "noscript", "template", "svg", "canvas", "iframe",
    "object", "embed", "map", "area", "source", "track",
}
MEDIA_TAGS = {"video", "audio"}
CONTROL_TAGS = {"input", "select", "textarea", "option", "datalist", "output", "progress", "meter"}
HIDDEN_STYLE_RE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.IGNORECASE)
HIDDEN_CLASSES = {"hidden", "d-none", "sr-only", "visually-hidden", "invisible"}


def sanitize_tree(tree, config: Config) -> tuple[object, list[dict[str, str]]]:
    """Remove non-content and invisible nodes from a copy of the tree."""
    removed: list[dict[str, str]] = []
    dropped: set[int] = set()

    for el in list(tree.iter()):
        if not isinstance(el.tag, str):
            continue
        tag = el.tag.lower()
        if el is tree:
            continue
        if _has_dropped_ancestor(el, dropped):
            continue

        reason: str | None = None
        if tag in REMOVE_TAGS:
            reason = f"tag:{tag}"
        elif tag in MEDIA_TAGS:
            reason = f"tag:{tag}"
        elif tag in CONTROL_TAGS:
            is_action_input = tag == "input" and (
                el.get("type") or ""
            ).lower() in {"submit", "button", "reset"}
            if not (config.extract.include_controls and is_action_input):
                reason = f"control:{tag}"
        elif not config.extract.include_controls and tag == "button":
            reason = "control:button"
        elif el.get("hidden") is not None or (el.get("aria-hidden") or "").lower() == "true":
            reason = "hidden-attribute"
        elif HIDDEN_STYLE_RE.search(el.get("style") or ""):
            reason = "hidden-style"
        elif HIDDEN_CLASSES & set((el.get("class") or "").lower().split()):
            reason = "hidden-class"

        if reason:
            _drop(el, reason, removed, dropped)

    # Remove purely decorative empty containers (keep images/links/media).
    for el in list(tree.iter()):
        if el is tree or not isinstance(el.tag, str):
            continue
        if _has_dropped_ancestor(el, dropped):
            continue
        tag = el.tag.lower()
        if tag not in {"div", "section", "span", "p", "ul", "ol", "li"}:
            continue
        if clean_text(el.text_content()):
            continue
        if el.xpath(".//img|.//a|.//br|.//hr|.//input|.//button|.//select|.//textarea"):
            continue
        _drop(el, "empty", removed, dropped)

    return tree, removed


def _drop(el, reason: str, removed: list[dict[str, str]], dropped: set[int]) -> None:
    if el.getparent() is None:
        return
    text = clean_text(el.text_content())[:120]
    removed.append(
        {
            "tag": el.tag,
            "reason": reason,
            "text": text,
            "selector": css_path(el),
        }
    )
    dropped.add(id(el))
    try:
        el.drop_tree()
    except Exception:
        parent = el.getparent()
        if parent is not None:
            parent.remove(el)


def _has_dropped_ancestor(el, dropped: set[int]) -> bool:
    node = el
    while node is not None:
        if id(node) in dropped:
            return True
        node = node.getparent()
    return False
