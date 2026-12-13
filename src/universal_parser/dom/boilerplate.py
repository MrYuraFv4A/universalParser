from __future__ import annotations

import re
from copy import deepcopy

from ..config import BoilerplateConfig, BoilerplateRules
from ..utils.money import extract_prices
from ..utils.text import clean_text, css_path, link_count, link_density, text_of

CONTENT_TOKENS = {
    "product", "products", "card", "cards", "item", "items", "goods", "offer",
    "offers", "article", "articles", "post", "posts", "news", "result", "results",
    "review", "reviews", "comment", "comments", "spec", "specs", "characteristics",
    "feature", "features", "description", "content", "entry", "catalog", "listing",
}
HARD_TOKENS = {
    "cookie", "cookies", "consent", "gdpr", "modal", "popup", "popover",
    "breadcrumb", "breadcrumbs", "pagination", "pager", "paging", "menu",
    "submenu", "megamenu", "navbar", "navigation", "nav", "sidebar", "side-bar",
    "social", "share", "sharing", "subscribe", "subscription", "advertisement",
    "advertising", "ads", "adslot", "search-form", "searchbar", "language-switcher",
    "lang-switcher", "skip-link", "scroll-top", "to-top", "tabs-nav", "toolbar",
    "topbar",
}
SOFT_TOKENS = {"banner", "promo", "promotion", "header", "footer"}
CANDIDATE_TAGS = {
    "div", "section", "ul", "ol", "header", "footer", "nav", "aside", "table",
}
ROLE_REMOVE = {"navigation", "banner", "contentinfo", "search", "menu", "menubar"}
PROTECT_ROLES = {"main", "article"}


def remove_boilerplate(
    root,
    rules: BoilerplateRules,
    config: BoilerplateConfig,
) -> tuple[object, list[dict[str, str]], str | None]:
    """Remove navigation, menus, cookie banners and other page chrome.

    Returns ``(cleaned_root, removed_nodes, warning)``. If too much text was
    removed, the original tree is returned unchanged and a warning is emitted.
    """
    working = deepcopy(root)
    removed: list[dict[str, str]] = []
    dropped: set[int] = set()

    before_len = len(text_of(working))

    for el in list(working.iter()):
        if not isinstance(el.tag, str) or el is working:
            continue
        tag = el.tag.lower()
        if tag not in CANDIDATE_TAGS:
            continue
        if _has_dropped_ancestor(el, dropped):
            continue
        if (el.get("role") or "").lower() in PROTECT_ROLES:
            continue

        text = text_of(el)
        text_len = len(text)
        ld = link_density(el)
        token_hit, hard_hit, soft_hit = _token_hit(el, rules)
        role = (el.get("role") or "").lower()
        has_h1 = bool(el.xpath(".//h1"))
        has_price = bool(extract_prices(text))
        has_img = bool(el.xpath(".//img"))
        has_control = bool(el.xpath(".//input|.//button|.//select|.//textarea"))
        has_microdata = bool(el.get("itemprop") or el.get("itemscope"))
        content_hit = bool(_tokens(el) & CONTENT_TOKENS)
        if has_control and text_len < 2 and not hard_hit:
            continue

        score = 0.0
        if tag in rules.tags:
            score += 3.0
        if role in ROLE_REMOVE:
            score += 3.0
        if hard_hit:
            score += 1.6
        elif soft_hit:
            score += 0.9
        if ld > 0.35:
            score += (ld - 0.35) * 2.2
        if _text_pattern_hit(text, rules):
            score += 1.5
        if _is_site_header(el):
            score += 1.8
        if _is_site_footer(el):
            score += 3.0
        if tag in {"ul", "ol"} and ld > 0.8 and link_count(el) >= 3:
            score += 1.2
        if text_len < 2 and not has_img:
            score += 1.0

        if has_h1 and text_len >= 120:
            score -= 1.0
        if text_len > 800:
            score -= 1.0
        if has_price:
            score -= 2.0
        if has_img and not hard_hit:
            score -= 0.8
        if has_control and not hard_hit:
            score -= 1.5
        if has_microdata and not hard_hit:
            score -= 1.2
        if content_hit and not hard_hit:
            score -= 0.8

        if score >= config.noise_threshold:
            reason = "tag" if tag in rules.tags or role in ROLE_REMOVE else "score"
            _drop(el, f"{reason}:{score:.2f}", removed, dropped)

    after_len = len(text_of(working))
    warning: str | None = None
    if before_len > 200 and after_len < max(60, int(before_len * 0.15)):
        warning = (
            "boilerplate removal looked too aggressive; original content restored"
        )
        return deepcopy(root), [], warning

    return working, removed, warning


def _tokens(el) -> set[str]:
    raw = f"{el.get('class') or ''} {el.get('id') or ''}".lower()
    return {token for token in re.split(r"[^a-z0-9]+", raw) if token}


def _token_hit(el, rules: BoilerplateRules) -> tuple[bool, bool, bool]:
    tokens = _tokens(el)
    raw = f"{el.get('class') or ''} {el.get('id') or ''}".lower()
    hits: set[str] = set()
    for token in rules.class_tokens:
        if "-" in token:
            if token in raw:
                hits.add(token)
        elif token in tokens:
            hits.add(token)

    tag = el.tag.lower()
    # "header"/"footer" are too common inside cards; only remove real page chrome.
    if not _is_site_header(el):
        hits.discard("header")
    if not _is_site_footer(el):
        hits.discard("footer")

    hard = bool(hits & HARD_TOKENS)
    soft = bool(hits & SOFT_TOKENS)
    return bool(hits), hard, soft


def _is_site_header(el) -> bool:
    tag = el.tag.lower()
    raw = f"{el.get('class') or ''} {el.get('id') or ''}".lower().strip()
    if tag == "header":
        return True
    if (el.get("role") or "").lower() == "banner":
        return True
    exact = {
        "header", "site-header", "main-header", "page-header", "top-header",
        "header-wrapper", "header-inner",
    }
    return raw in exact


def _is_site_footer(el) -> bool:
    tag = el.tag.lower()
    raw = f"{el.get('class') or ''} {el.get('id') or ''}".lower().strip()
    if tag == "footer":
        return True
    if (el.get("role") or "").lower() == "contentinfo":
        return True
    return raw in {"footer", "site-footer", "page-footer", "footer-wrapper"}


def _text_pattern_hit(text: str, rules: BoilerplateRules) -> bool:
    if not text or len(text) > 200:
        return False
    lowered = text.lower()
    return any(pattern in lowered for pattern in rules.text_patterns)


def _drop(el, reason: str, removed: list[dict[str, str]], dropped: set[int]) -> None:
    if el.getparent() is None:
        return
    removed.append(
        {
            "tag": el.tag,
            "reason": reason,
            "text": clean_text(el.text_content())[:120],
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
