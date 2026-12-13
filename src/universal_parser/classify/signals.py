from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlparse

from ..config import PageTypeRules
from ..model.enums import PageType
from ..model.page import PageMeta
from ..utils.money import extract_prices
from ..utils.text import clean_text, text_of, truncate
from ..extract.structured import StructuredData


@dataclass
class Signal:
    type: PageType
    weight: float
    signal: str
    detail: str


def gather_signals(
    tree,
    url: str,
    meta: PageMeta,
    structured: StructuredData,
    rules: PageTypeRules,
    status: int = 200,
) -> list[Signal]:
    signals: list[Signal] = []

    def add(page_type: PageType | str, weight: float, signal: str, detail: str) -> None:
        try:
            ptype = page_type if isinstance(page_type, PageType) else PageType(page_type)
        except ValueError:
            return
        if any(item.type == ptype and item.signal == signal for item in signals):
            return
        signals.append(Signal(ptype, weight, signal, detail))

    # HTTP status and obvious error pages.
    if status in (404, 410):
        add(PageType.ERROR, 0.9, "http:404", f"HTTP status {status}")
    title_lower = (meta.title or "").lower()
    h1_lower = (meta.h1 or "").lower()
    if re.search(r"\b404\b|not found|не найдена|страница не существует", title_lower + " " + h1_lower):
        add(PageType.ERROR, 0.7, "text:not-found", "title/h1 looks like an error page")

    # JSON-LD / Schema.org types.
    jsonld_weights = {
        PageType.PRODUCT: 0.85,
        PageType.ARTICLE: 0.85,
        PageType.PROFILE: 0.85,
        PageType.CATEGORY: 0.8,
        PageType.CONTACTS: 0.85,
        PageType.ABOUT: 0.85,
        PageType.CART: 0.8,
        PageType.CHECKOUT: 0.85,
        PageType.SEARCH: 0.85,
    }
    for key, type_names in rules.jsonld_types.items():
        try:
            ptype = PageType(key)
        except ValueError:
            continue
        for name in type_names:
            if name in structured.by_type:
                if ptype == PageType.HOME:
                    if not _is_home_path(url):
                        continue
                    add(ptype, 0.55, f"jsonld:{name}", "WebSite on the home page")
                else:
                    add(
                        ptype,
                        jsonld_weights.get(ptype, 0.7),
                        f"jsonld:{name}",
                        f"JSON-LD contains {name}",
                    )
                break

    # URL patterns.
    parsed = urlparse(url)
    target = (parsed.path or "/") + (("?" + parsed.query) if parsed.query else "")
    for key, patterns in rules.url_patterns.items():
        try:
            ptype = PageType(key)
        except ValueError:
            continue
        for pattern in patterns:
            try:
                if re.search(pattern, target, re.IGNORECASE):
                    weight = 0.55 if ptype == PageType.HOME else 0.45
                    add(ptype, weight, f"url:{pattern}", f"URL matches {pattern}")
                    break
            except re.error:
                continue

    # OpenGraph type.
    og_type = (meta.og.get("og:type") or "").lower()
    og_mapping = {
        "product": PageType.PRODUCT,
        "article": PageType.ARTICLE,
        "profile": PageType.PROFILE,
        "website": PageType.HOME,
    }
    for prefix, ptype in og_mapping.items():
        if og_type.startswith(prefix):
            if ptype == PageType.HOME and not _is_home_path(url):
                continue
            add(ptype, 0.5, f"og:type={og_type}", "OpenGraph page type")
            break

    # DOM signals from the original (not cleaned) tree. Use the body so that
    # JSON-LD/scripts in <head> do not look like visible page content.
    if tree is not None:
        body = tree.find("body")
        body_text = text_of(body if body is not None else tree)
    else:
        body_text = ""
    body_lower = body_text.lower()

    if tree is not None:
        cards = [
            el
            for el in tree.xpath(
                "//*[contains(translate(@class,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'product') "
                "or contains(translate(@class,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'card') "
                "or contains(translate(@class,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'goods') "
                "or contains(translate(@class,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'tile')]"
            )
            if el.xpath(".//a") and (el.xpath(".//img") or extract_prices(text_of(el)))
        ]
        listing = len(cards) >= 3
        if listing:
            add(PageType.CATEGORY, 0.4, "dom:cards", f"{len(cards)} product-like cards")

        table_rows = tree.xpath("//table//tr[td]")
        if len(table_rows) >= 8:
            add(PageType.CATEGORY, 0.4, "dom:table-rows", f"{len(table_rows)} table rows")
        repeated = _repeated_groups(tree)
        if repeated is not None:
            count, label = repeated
            add(PageType.CATEGORY, 0.4, "dom:repeated", f"{count} repeated items ({label})")

        price_markup = tree.xpath(
            "//*[@itemprop='price'] | //meta[@property='product:price:amount']"
        )
        price_nodes = tree.xpath(
            "//*[contains(translate(@class,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'price') "
            "or contains(translate(@class,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'cost') "
            "or contains(translate(@id,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'price')]"
        )
        has_visible_price = any(
            extract_prices(text_of(el)) for el in price_nodes[:30]
        ) or bool(re.search(r"[£$€₽¥]\s*\d|\d\s*(?:₽|руб|rub|usd|eur|gbp)", body_lower))
        add_to_cart = bool(
            re.search(r"add to (?:cart|basket|bag)|в корзину|купить|buy now|заказать", body_lower)
        )
        stock_words = bool(re.search(r"in stock|out of stock|availability|в наличии|нет в наличии|под заказ", body_lower))
        product_container = tree.xpath(
            "//*[contains(translate(@class,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'product_main') "
            "or contains(translate(@class,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'product-detail') "
            "or contains(translate(@class,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'product-info')]"
        )

        if price_markup:
            add(PageType.PRODUCT, 0.45, "dom:price", "price markup is present")
        if not listing and has_visible_price and (add_to_cart or stock_words):
            add(PageType.PRODUCT, 0.45, "dom:price+stock", "visible price with stock/cart action")
        if not listing and product_container:
            add(PageType.PRODUCT, 0.25, "dom:product-container", "product detail container")

        if tree.xpath("//input[@type='password']"):
            add(PageType.LOGIN, 0.75, "dom:password", "password input is present")

        paragraphs = tree.xpath("//article//p | //main//p")
        if not paragraphs:
            paragraphs = tree.xpath(
                "//body//p[not(ancestor::nav) and not(ancestor::header) "
                "and not(ancestor::footer) and not(ancestor::aside)]"
            )
        if tree.xpath("//article") or (len(paragraphs) >= 8 and tree.xpath("//time")):
            add(PageType.ARTICLE, 0.45, "dom:article", "article markup or long article body")
        elif (
            not listing
            and paragraphs
            and len(body_text) >= 500
            and not any(
                signal.type
                in {
                    PageType.PRODUCT,
                    PageType.CATEGORY,
                    PageType.CART,
                    PageType.CHECKOUT,
                    PageType.LOGIN,
                    PageType.PROFILE,
                    PageType.CONTACTS,
                    PageType.ABOUT,
                    PageType.HOME,
                }
                for signal in signals
            )
        ):
            add(PageType.ARTICLE, 0.35, "dom:longform", "long text with paragraphs")

        if tree.xpath(
            "//*[contains(translate(@class,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'profile') "
            "or contains(translate(@class,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'avatar')]"
        ) and re.search(r"профил|profile|подписчик|followers|личный кабинет", body_lower):
            add(PageType.PROFILE, 0.45, "dom:profile", "profile/avatar markup")

    # Heading keywords.
    heading = (meta.h1 or "").lower()
    if heading:
        for key, keywords in rules.heading_keywords.items():
            try:
                ptype = PageType(key)
            except ValueError:
                continue
            if any(keyword in heading for keyword in keywords):
                add(ptype, 0.5, f"h1:{key}", f"heading matches {key}")
                break

    # Search query signals.
    query = parse_qs(parsed.query)
    if any(key.lower() in {"q", "query", "search", "s", "text", "поиск"} for key in query):
        add(PageType.SEARCH, 0.5, "url:query", "search query parameter")

    # Contact signals.
    if re.search(r"контакт|contact|связаться|реквизит", body_lower[:5000]):
        if re.search(r"\+?\d[\d\s().\-]{8,}\d", body_text) or "@" in body_text:
            add(PageType.CONTACTS, 0.35, "dom:contacts", "contact words with phone/email")

    # Home page.
    if _is_home_path(url):
        add(PageType.HOME, 0.55, "url:home", "URL points to the site root")

    return signals


def _is_home_path(url: str) -> bool:
    path = (urlparse(url).path or "/").lower()
    return path in {"", "/", "/index.html", "/index.php", "/index.htm"}


# Class tokens that indicate navigation/chrome rather than repeated content items.
_NOISE_ITEM_TOKENS = {
    "ad", "ads", "advert", "advertisement", "banner", "breadcrumb", "breadcrumbs",
    "consent", "cookie", "cookies", "footer", "form", "header", "lang", "language",
    "menu", "modal", "nav", "navbar", "navigation", "pager", "pagination", "popup",
    "promo", "search", "share", "sharing", "sidebar", "social", "tab", "tabs",
    "toolbar", "topbar",
}
# Pure layout/container classes: a repeated group made only of these is not a listing.
_LAYOUT_TOKENS = {
    "area", "block", "body", "box", "card", "cards", "col", "column", "columns",
    "container", "content", "entry", "entries", "flex", "grid", "group", "inner",
    "item", "items", "layout", "list", "main", "outer", "page", "row", "section",
    "tile", "wrap", "wrapper",
}
_SIZE_TOKENS = {"xs", "sm", "md", "lg", "xl", "xxl"}


def _repeated_groups(tree) -> tuple[int, str] | None:
    """Find a large group of repeated same-tag/same-class elements (cards, rows)."""
    groups: dict[tuple[str, str], list] = {}
    for el in tree.xpath("//div|//li|//article|//section"):
        classes = " ".join((el.get("class") or "").lower().split())
        if not classes:
            continue
        tokens = {token for token in re.split(r"[^a-z0-9]+", classes) if token}
        meaningful = {
            token
            for token in tokens
            if token not in _LAYOUT_TOKENS
            and token not in _SIZE_TOKENS
            and not token.isdigit()
        }
        if not meaningful or tokens & _NOISE_ITEM_TOKENS:
            continue
        groups.setdefault((el.tag.lower(), classes), []).append(el)

    best: tuple[int, str] | None = None
    for (tag, classes), elements in groups.items():
        if len(elements) < 8:
            continue
        texts = [text_of(el) for el in elements]
        total = sum(len(text) for text in texts)
        if total < 300 or total / len(elements) < 20:
            continue
        if best is None or len(elements) > best[0]:
            best = (len(elements), f"{tag}.{classes.split()[0]}")
    return best


def describe_signal(signal: Signal) -> str:
    return f"{signal.type.value}: {truncate(signal.detail, 120)}"


def text_preview(tree, limit: int = 200) -> str:
    if tree is None:
        return ""
    return truncate(clean_text(text_of(tree)), limit)


def structured_types_summary(structured: StructuredData) -> dict[str, Any]:
    return {
        "types": list(structured.type_names),
        "items": len(structured.items),
        "warnings": list(structured.warnings),
    }
