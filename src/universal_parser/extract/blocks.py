from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

from ..config import BoilerplateRules, Config
from ..model.enums import BlockKind, ContactType, PriceKind
from ..model.page import BlockPayload, ContentBlock, SourceRef
from ..utils.money import (
    DISCOUNT_HINT_RE,
    DISCOUNT_RE,
    PRICE_LABEL_RE,
    detect_price_role,
    extract_prices,
    is_discount,
    looks_like_price,
    parse_amount,
)
from ..utils.text import (
    clean_text,
    collect_text,
    css_path,
    direct_text,
    is_meaningful,
    jaccard,
    link_count,
    link_density,
    normalized_key,
    truncate,
    xpath_of,
)
from .tables import table_to_rows

GROUP_MAIN = "Основное"
GROUP_PRICE = "Цена и оплата"
GROUP_SPECS = "Характеристики"
GROUP_CONTACTS = "Контакты"
GROUP_REVIEWS = "Отзывы"
GROUP_CONTROLS = "Кнопки и действия"
GROUP_OTHER = "Прочее"

GROUP_ORDER = [
    GROUP_MAIN,
    GROUP_PRICE,
    GROUP_SPECS,
    GROUP_CONTACTS,
    GROUP_REVIEWS,
    GROUP_CONTROLS,
    GROUP_OTHER,
]
GROUP_PRIORITY = {name: index for index, name in enumerate(GROUP_ORDER)}

HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
HANDLED_TAGS = HEADING_TAGS.keys() | {
    "p", "li", "blockquote", "table", "dl", "button", "input",
}
CONTAINER_TAGS = {
    "div", "section", "article", "main", "a", "span", "figure", "figcaption",
    "address", "time", "strong", "em", "b", "i", "small", "td", "th",
}

KNOWN_KEYS = {
    "цена", "стоимость", "price", "оплата", "payment", "доставка", "delivery",
    "наличие", "availability", "артикул", "sku", "вес", "weight", "размер",
    "size", "цвет", "color", "материал", "material", "производитель",
    "manufacturer", "бренд", "brand", "страна", "country", "гарантия",
    "warranty", "модель", "model", "мощность", "power", "память", "memory",
    "процессор", "cpu", "экран", "screen", "ос", "os", "телефон", "phone",
    "tel", "email", "e-mail", "почта", "адрес", "address", "факс", "fax",
    "режим работы", "часы работы", "скидка", "discount", "итого", "total",
    "к оплате", "код товара", "штрихкод", "серия", "версия", "габариты",
    "комплектация", "срок", "дата", "время", "город", "индекс", "регион",
    "координаты", "тип", "формат", "объем", "объём", "язык", "издательство",
    "автор", "жанр", "год", "isbn", "issn", "класс", "возраст", "пол",
    "capital", "population", "area", "currency", "language", "government",
    "timezone", "density", "gdp", "elevation", "latitude", "longitude",
    "столица", "население", "площадь", "валюта", "правительство",
    "часовой пояс", "плотность", "высота",
}
PRICE_KEYS = {
    "цена", "стоимость", "price", "оплата", "payment", "доставка", "delivery",
    "наличие", "availability", "скидка", "discount", "итого", "total",
    "к оплате", "рассрочка", "installment",
}
CONTACT_KEYS = {
    "телефон": ContactType.PHONE,
    "phone": ContactType.PHONE,
    "tel": ContactType.PHONE,
    "факс": ContactType.PHONE,
    "fax": ContactType.PHONE,
    "email": ContactType.EMAIL,
    "e-mail": ContactType.EMAIL,
    "почта": ContactType.EMAIL,
    "адрес": ContactType.ADDRESS,
    "address": ContactType.ADDRESS,
}
CONTACT_WORDS = {
    "телефон", "phone", "tel", "email", "e-mail", "почта", "адрес", "address",
    "факс", "fax", "режим работы", "часы работы",
}
GROUP_HEADING_KEYWORDS = [
    (GROUP_PRICE, ("цена", "цены", "стоимость", "оплата", "payment", "price", "доставка", "delivery")),
    (GROUP_SPECS, ("характеристик", "specification", "specs", "параметры", "технические")),
    (GROUP_CONTACTS, ("контакт", "contact", "свяжитесь", "реквизиты")),
    (GROUP_REVIEWS, ("отзыв", "review", "reviews")),
    (GROUP_MAIN, ("описан", "description", "обзор", "о товаре", "о нас", "about")),
]
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<![\d])(?:\+?\d[\d\s().\-]{7,18}\d)(?![\d])")
KV_RE = re.compile(r"^(?P<key>[^:：]{2,42})\s*[:：]\s*(?P<value>.+)$")
COPYRIGHT_RE = re.compile(r"(?:©|\(c\)|copyright|все права защищены|all rights reserved)", re.IGNORECASE)
CONTROL_STRIP_RE = re.compile(r"^[\s\-–—→←»«\[\]()]+|[\s\-–—→←»«\[\]()]+$")
AVAILABILITY_RE = re.compile(
    r"^(?:in stock|out of stock|в наличии|нет в наличии|под заказ|available|sold out|нет в продаже)\b",
    re.IGNORECASE,
)


@dataclass
class _State:
    group: str = GROUP_MAIN
    blocks: list[ContentBlock] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)
    long_texts: list[str] = field(default_factory=list)
    extracted: int = 0
    deduped: int = 0


def collect_blocks(
    root,
    config: Config,
    rules: BoilerplateRules,
    *,
    base_url: str | None = None,
    listing: bool = False,
) -> tuple[list[ContentBlock], int, int]:
    state = _State()

    def add(
        kind: BlockKind,
        text: str,
        el,
        *,
        group: str | None = None,
        payload: BlockPayload | None = None,
        heading_level: int | None = None,
        method: str = "semantic",
        confidence: float = 0.9,
        skip_dedupe: bool = False,
        min_chars: int | None = None,
    ) -> None:
        text = clean_text(text)
        if kind == BlockKind.HEADING and len(text) > 300:
            text = text[:299].rstrip() + "…"
        elif kind in {BlockKind.PARAGRAPH, BlockKind.LIST_ITEM, BlockKind.QUOTE} and len(text) > 4000:
            text = text[:3999].rstrip() + "…"
        if not is_meaningful(text, 2):
            return
        if len(state.blocks) >= config.extract.max_blocks:
            return
        target_group = group or state.group
        if kind not in {BlockKind.HEADING, BlockKind.PRICE, BlockKind.CONTACT, BlockKind.KEY_VALUE, BlockKind.CONTROL}:
            limit = config.extract.min_block_chars if min_chars is None else min_chars
            if len(text) < limit:
                return
        if kind != BlockKind.HEADING and _is_noise_text(text):
            return
        if kind not in {BlockKind.HEADING, BlockKind.TABLE, BlockKind.CONTROL} and _is_control_text(text, rules):
            return
        if kind not in {BlockKind.HEADING, BlockKind.PRICE, BlockKind.KEY_VALUE} and _looks_like_menu(el):
            return

        state.extracted += 1
        key = normalized_key(text)
        if not skip_dedupe:
            if key and key in state.seen:
                state.deduped += 1
                return
            if config.extract.dedupe and len(text) >= 100:
                for previous in state.long_texts[-60:]:
                    if jaccard(text, previous) >= config.extract.dedupe_similarity:
                        state.deduped += 1
                        return
            if key:
                state.seen.add(key)
            if len(text) >= 100:
                state.long_texts.append(text)

        block = ContentBlock(
            id="",
            order=0,
            kind=kind,
            text=text,
            group=target_group,
            heading_level=heading_level,
            payload=payload or BlockPayload(),
            source=SourceRef(
                method=method,
                selector=css_path(el),
                xpath=xpath_of(el),
            ),
            confidence=confidence,
        )
        state.blocks.append(block)

    def walk(el) -> None:
        for child in el:
            if not isinstance(child.tag, str):
                continue
            tag = child.tag.lower()
            if tag in HEADING_TAGS:
                handle_heading(child, HEADING_TAGS[tag])
            elif tag == "p":
                handle_paragraph(child)
            elif tag == "li":
                handle_list_item(child)
            elif tag == "blockquote":
                text = collect_text(child)
                add(BlockKind.QUOTE, text, child, confidence=0.85)
            elif tag == "table":
                handle_table(child)
            elif tag == "dl":
                handle_dl(child)
            elif tag == "button" or (
                tag == "input"
                and (child.get("type") or "").lower() in {"submit", "button", "reset"}
            ):
                if config.extract.include_controls:
                    text = collect_text(child) or child.get("value") or child.get("aria-label") or ""
                    add(
                        BlockKind.CONTROL,
                        text,
                        child,
                        group=GROUP_CONTROLS,
                        confidence=0.8,
                    )
            elif tag in CONTAINER_TAGS:
                if _has_handled_descendant(child):
                    walk(child)
                else:
                    handle_leaf(child)
            else:
                walk(child)

    def handle_heading(el, level: int) -> None:
        text = collect_text(el)
        if not is_meaningful(text, 2):
            return
        target = _group_from_heading(text)
        if target is not None:
            state.group = target
            if target != GROUP_MAIN and level > 1:
                return
        group = GROUP_MAIN if level == 1 else state.group
        add(
            BlockKind.HEADING,
            text,
            el,
            group=group,
            heading_level=level,
            confidence=0.99,
        )

    def handle_paragraph(el) -> None:
        text = collect_text(el)
        _emit_text_segments(el, text, default_kind=BlockKind.PARAGRAPH)

    def handle_list_item(el) -> None:
        if _emit_price_cards(el):
            for nested in el:
                if isinstance(nested.tag, str) and nested.tag.lower() in {"ul", "ol"}:
                    walk(nested)
            return
        text = direct_text(el, {"ul", "ol", "table", "dl"})
        if is_meaningful(text, 2):
            _emit_text(el, text, default_kind=BlockKind.LIST_ITEM)
        for nested in el:
            if isinstance(nested.tag, str) and nested.tag.lower() in {"ul", "ol"}:
                walk(nested)

    def handle_table(el) -> None:
        rows = table_to_rows(el)
        if not rows:
            return
        group = state.group
        if len(rows[0]) == 2 and (group == GROUP_SPECS or len(rows) >= 3):
            group = GROUP_SPECS
        first_row = " | ".join(cell for cell in rows[0] if cell)
        add(
            BlockKind.TABLE,
            truncate(first_row or "Таблица", 160),
            el,
            group=group,
            payload=BlockPayload(table_rows=rows),
            confidence=0.9,
            skip_dedupe=False,
        )

    def handle_dl(el) -> None:
        children = [child for child in el if isinstance(child.tag, str) and child.tag.lower() in {"dt", "dd"}]
        index = 0
        emitted = False
        while index < len(children) - 1:
            key_el, value_el = children[index], children[index + 1]
            if key_el.tag.lower() == "dt" and value_el.tag.lower() == "dd":
                key = clean_text(key_el.text_content())
                value = clean_text(value_el.text_content())
                if key and value:
                    contact_type = CONTACT_KEYS.get(key.lower())
                    group = GROUP_PRICE if key.lower() in PRICE_KEYS else (
                        GROUP_CONTACTS if contact_type else state.group
                    )
                    add(
                        BlockKind.KEY_VALUE,
                        f"{key}: {value}",
                        value_el,
                        group=group,
                        payload=BlockPayload(
                            key=key,
                            value=value,
                            contact_type=contact_type,
                        ),
                        confidence=0.9,
                    )
                    emitted = True
                index += 2
            else:
                index += 1
        if not emitted:
            _emit_text(el, collect_text(el), default_kind=BlockKind.PARAGRAPH)

    def handle_leaf(el) -> None:
        tag = el.tag.lower()
        text = collect_text(el)
        if not text:
            return
        if _emit_price_cards(el):
            return
        if tag == "time":
            add(BlockKind.PARAGRAPH, text, el, confidence=0.7, min_chars=4)
            return
        # A container with several price-like children (current / old / discount)
        # must be split into separate blocks instead of collapsing into one line.
        children = [
            child
            for child in el
            if isinstance(child.tag, str) and collect_text(child)
        ]
        if len(children) >= 2 and any(_child_looks_like_price(child) for child in children):
            walk(el)
            return
        _emit_text_segments(el, text, default_kind=BlockKind.PARAGRAPH)

    def _emit_price_cards(el) -> bool:
        """Split a listing container into product cards (name + link + price)."""
        cards = _find_price_cards(el, listing)
        if not cards:
            return False
        for card in cards:
            _emit_price_card(card)
        return True

    def _find_price_cards(el, listing_mode: bool) -> list:
        candidates: list = []
        anchors = [a for a in el.iter("a") if _is_product_href(a.get("href") or "")]
        tag = el.tag.lower() if isinstance(el.tag, str) else ""
        if tag == "a" and _is_product_href(el.get("href") or ""):
            anchors.append(el)

        for anchor in anchors:
            node = anchor
            card = None
            while node is not None and node is not el.getparent():
                node_text = _space_glued_prices(collect_text(node))
                if extract_prices(node_text):
                    card = node
                    break
                if len(node_text) > 1200:
                    break
                node = node.getparent()
            if card is None:
                continue
            card_text = _space_glued_prices(collect_text(card))
            if not card_text or len(card_text) > 1200:
                continue
            if not any(card is existing for existing in candidates):
                candidates.append(card)

        # A wrapper that contains another candidate is not itself a card.
        cards = [
            candidate
            for candidate in candidates
            if not any(
                other is not candidate and _is_ancestor(candidate, other)
                for other in candidates
            )
        ]
        if not cards:
            return []
        if len(cards) >= 2 or listing_mode:
            return cards
        return []

    def _emit_price_card(card) -> None:
        text = _space_glued_prices(collect_text(card))
        if not text or len(text) > 1200:
            return
        prices, price_node_ids = _card_price_entries(card)
        if not prices:
            return
        url = _card_url(card, base_url)
        name = _card_name(card, price_node_ids)
        if not name and not url:
            return
        add(
            BlockKind.PARAGRAPH,
            name or url,
            card,
            group=GROUP_MAIN,
            payload=BlockPayload(url=url),
            confidence=0.85,
            min_chars=2,
            skip_dedupe=True,
        )
        base = prices[0][0].amount
        for index, (match, _hint) in enumerate(prices):
            if index == 0:
                role = PriceKind.CURRENT
            elif base is not None and match.amount is not None and match.amount > base:
                role = PriceKind.OLD
            else:
                role = PriceKind.OTHER
            add(
                BlockKind.PRICE,
                match.raw,
                card,
                group=GROUP_PRICE,
                payload=BlockPayload(
                    amount=match.amount,
                    currency=match.currency,
                    price_role=role,
                    url=url,
                ),
                method="regex",
                confidence=0.88,
                skip_dedupe=True,
            )
        for discount in DISCOUNT_RE.finditer(text):
            add(
                BlockKind.PRICE,
                discount.group(0),
                card,
                group=GROUP_PRICE,
                payload=BlockPayload(price_role=PriceKind.DISCOUNT, url=url),
                method="regex",
                confidence=0.8,
                skip_dedupe=True,
            )

    def _emit_text(el, text: str, *, default_kind: BlockKind) -> None:
        text = clean_text(text)
        if not is_meaningful(text, 2):
            return
        class_hint = f"{el.get('class') or ''} {el.get('id') or ''}"
        tag = el.tag.lower()

        kv = _split_kv(text, tag, el)
        if kv is not None:
            key, value = kv
            key_lower = key.lower()
            key_lookup = re.sub(r"\s*\([^)]*\)\s*", " ", key_lower).strip()
            contact_type = CONTACT_KEYS.get(key_lower) or CONTACT_KEYS.get(key_lookup)
            if contact_type is None and _find_email(value):
                contact_type = ContactType.EMAIL
            if contact_type is None and _find_phone(value):
                contact_type = ContactType.PHONE
            if key_lookup in PRICE_KEYS or contact_type:
                group = GROUP_CONTACTS if contact_type else GROUP_PRICE
            else:
                group = state.group
            add(
                BlockKind.KEY_VALUE,
                text,
                el,
                group=group,
                payload=BlockPayload(key=key, value=value, contact_type=contact_type),
                confidence=0.88,
            )
            return

        if len(text) <= 100 and AVAILABILITY_RE.search(text):
            add(
                BlockKind.KEY_VALUE,
                text,
                el,
                group=GROUP_PRICE,
                payload=BlockPayload(key="Наличие", value=text),
                confidence=0.85,
            )
            return

        price = _as_price(text, class_hint)
        if price is not None:
            amount, currency, role, raw = price
            add(
                BlockKind.PRICE,
                raw,
                el,
                group=GROUP_PRICE,
                payload=BlockPayload(amount=amount, currency=currency, price_role=role),
                method="regex",
                confidence=0.9,
            )
            # A price must not erase the product name around it.
            remainder = _text_without_prices(text)
            if (
                len(remainder) >= 8
                and _has_letters(remainder)
                and len(remainder.split()) >= 1
            ):
                add(
                    default_kind,
                    remainder,
                    el,
                    group=GROUP_MAIN,
                    payload=BlockPayload(url=_nearest_product_url(el, base_url)),
                    confidence=0.75,
                    min_chars=3,
                    skip_dedupe=True,
                )
            return

        contact = _as_contact(text, tag)
        if contact is not None:
            contact_type, value = contact
            add(
                BlockKind.CONTACT,
                value,
                el,
                group=GROUP_CONTACTS,
                payload=BlockPayload(contact_type=contact_type),
                method="regex",
                confidence=0.93,
            )
            return

        kind = default_kind
        group = state.group
        if tag == "address":
            kind = BlockKind.CONTACT
            group = GROUP_CONTACTS
            add(
                kind,
                text,
                el,
                group=group,
                payload=BlockPayload(contact_type=ContactType.ADDRESS),
                method="regex",
                confidence=0.8,
            )
            return
        add(kind, text, el, group=group, confidence=0.9 if kind != BlockKind.QUOTE else 0.85)

    def _emit_text_segments(el, text: str, *, default_kind: BlockKind) -> None:
        """Split <br>-separated key/value or price lines into separate blocks."""
        segments = _br_segments(el)
        if len(segments) < 2:
            _emit_text(el, text, default_kind=default_kind)
            return
        class_hint = f"{el.get('class') or ''} {el.get('id') or ''}"
        tag = el.tag.lower()
        structured_line = any(
            _split_kv(segment, tag, el) is not None
            or looks_like_price(segment, class_hint)
            for segment in segments
        )
        if not structured_line:
            _emit_text(el, text, default_kind=default_kind)
            return
        for segment in segments:
            _emit_text(el, segment, default_kind=default_kind)

    walk(root)
    return state.blocks, state.extracted, state.deduped


def _group_from_heading(text: str) -> str | None:
    lowered = text.lower().replace("ё", "е")
    for group, keywords in GROUP_HEADING_KEYWORDS:
        if any(keyword in lowered for keyword in keywords):
            return group
    return None


def _is_ancestor(ancestor, node) -> bool:
    current = node.getparent()
    while current is not None:
        if current is ancestor:
            return True
        current = current.getparent()
    return False


_BAD_HREF_PREFIXES = ("#", "javascript:", "mailto:", "tel:", "data:")
_NON_PRODUCT_PATH_RE = re.compile(
    r"^/(?:cart|basket|login|logout|register|signup|search|account|orders|"
    r"favorites|wishlist|compare|help|support)(?:[/?#]|$)",
    re.IGNORECASE,
)


_GLUED_PRICE_RE = re.compile(r"([₽$€₸₴£₾₹¥₺])(?=\d)")


def _space_glued_prices(text: str) -> str:
    """Insert a space between a currency symbol and the next glued price.

    Inline price spans often collapse to ``503 ₽7 000 ₽``; without this the
    first price is invisible to the regex (``₽`` followed by a digit).
    """
    return _GLUED_PRICE_RE.sub(r"\1 ", text or "")


def _is_product_href(href: str) -> bool:
    """Accept absolute/relative links, reject scripts and obvious site chrome."""
    value = (href or "").strip()
    if not value or value.startswith(_BAD_HREF_PREFIXES):
        return False
    if value.startswith("//"):
        return True
    if value.startswith("/"):
        return not _NON_PRODUCT_PATH_RE.match(value)
    if value.startswith(("http://", "https://")):
        return True
    return False


def _card_url(card, base_url: str | None) -> str | None:
    for anchor in card.iter("a"):
        href = (anchor.get("href") or "").strip()
        if _is_product_href(href):
            return urljoin(base_url, href) if base_url else href
    return None


def _nearest_product_url(el, base_url: str | None) -> str | None:
    """Product link on the element itself, an ancestor, or a descendant."""
    node = el
    while node is not None:
        if isinstance(node.tag, str) and node.tag.lower() == "a":
            href = (node.get("href") or "").strip()
            if _is_product_href(href):
                return urljoin(base_url, href) if base_url else href
        node = node.getparent()
    return _card_url(el, base_url)


def _text_without_prices(text: str) -> str:
    value = _space_glued_prices(text)
    for match in reversed(extract_prices(value)):
        value = value[: match.start] + " " + value[match.end:]
    value = DISCOUNT_RE.sub(" ", value)
    value = PRICE_LABEL_RE.sub("", value)
    value = re.sub(
        r"(?i)\b(?:цена|стоимость|price|старая цена|скидка|old price)\b",
        " ",
        value,
    )
    value = re.sub(r"[|•·]+", " ", value)
    return clean_text(value).strip(" -–—,:;")


def _has_letters(text: str) -> bool:
    return bool(re.search(r"[A-Za-zА-Яа-яЁё]", text))


def _card_name(card, price_node_ids: set[int] | None = None) -> str:
    """Best product name: leaf text → link label → image alt → cleaned card text."""
    price_node_ids = price_node_ids or set()
    candidates: list[str] = []

    for node in card.iter():
        if not isinstance(node.tag, str) or id(node) in price_node_ids:
            continue
        # Prefer leaf text nodes: they carry the title without the whole card.
        if any(isinstance(child.tag, str) for child in node):
            continue
        cleaned = _clean_card_name(collect_text(node))
        if _is_valid_card_name(cleaned):
            candidates.append(cleaned)

    for anchor in card.iter("a"):
        if not _is_product_href(anchor.get("href") or ""):
            continue
        for raw in (anchor.get("aria-label"), anchor.get("title")):
            cleaned = _clean_card_name(raw or "")
            if _is_valid_card_name(cleaned):
                candidates.append(cleaned)

    for image in card.iter("img"):
        cleaned = _clean_card_name(image.get("alt") or "")
        if _is_valid_card_name(cleaned):
            candidates.append(cleaned)

    if not candidates:
        cleaned = _clean_card_name(collect_text(card))
        if _is_valid_card_name(cleaned):
            candidates.append(cleaned)

    if not candidates:
        return ""
    # Deduplicate while keeping the longest descriptive variant.
    unique = {normalized_key(candidate): candidate for candidate in candidates}
    return max(unique.values(), key=len)[:300]


_BAD_CARD_NAME_RE = re.compile(
    r"(?i)^(?:реклама|спонсор|продвигается|sponsored|ad|ozon|хит|новинка|"
    r"скидка|распродажа|продавец|доставка|цена|стоимость|price|наличие|"
    r"delivery|купить|в корзину|избранное|сравнить|отзывы?|оценки?)$"
)


def _is_valid_card_name(text: str) -> bool:
    if not (3 <= len(text) <= 300):
        return False
    if not _has_letters(text):
        return False
    if _BAD_CARD_NAME_RE.fullmatch(text.strip()):
        return False
    return bool(re.search(r"[A-Za-zА-Яа-яЁё]{2,}", text))


def _card_price_entries(card) -> tuple[list[tuple[object, str]], set[int]]:
    """Prices from individual price nodes, so inline spans do not merge digits.

    Returns ``(entries, price_node_ids)`` where each entry is
    ``(PriceMatch, class_hint)``. Falls back to the whole-card text.
    """
    entries: list[tuple[object, str]] = []
    price_node_ids: set[int] = set()
    seen: set[tuple] = set()

    for node in card.iter():
        if not isinstance(node.tag, str):
            continue
        node_text = _space_glued_prices(collect_text(node))
        if not node_text or len(node_text) > 80:
            continue
        # Skip parents: their price is already represented by a child node.
        if any(
            isinstance(child.tag, str)
            and extract_prices(_space_glued_prices(collect_text(child)))
            for child in node
        ):
            continue
        hint = f"{node.get('class') or ''} {node.get('id') or ''}"
        if not looks_like_price(node_text, hint):
            continue
        matches = extract_prices(node_text)
        if not matches:
            continue
        price_node_ids.add(id(node))
        for match in matches:
            key = (match.amount, match.currency, match.raw)
            if key in seen:
                continue
            seen.add(key)
            entries.append((match, hint))

    if entries:
        return entries, price_node_ids

    fallback_text = _space_glued_prices(collect_text(card))
    for match in extract_prices(fallback_text):
        key = (match.amount, match.currency, match.raw)
        if key in seen:
            continue
        seen.add(key)
        entries.append((match, ""))
    return entries, price_node_ids


def _clean_card_name(text: str) -> str:
    """Strip prices, discounts, ratings and ad labels from card text."""
    value = _space_glued_prices(clean_text(text))
    if not value:
        return ""
    for match in reversed(extract_prices(value)):
        value = value[: match.start] + " " + value[match.end:]
    value = re.sub(
        r"(?i)\b(?:реклама|спонсор\w*|продвига\w*|sponsored|advertisement)\b",
        " ",
        value,
    )
    value = re.sub(r"(?i)\b\d+[.,]\d+\b", " ", value)  # ratings: 4.9
    value = re.sub(
        r"(?i)\b\d[\d\s\u00a0]*\s*(?:отзыв\w*|оцен\w*|reviews?)\b", " ", value
    )
    value = DISCOUNT_RE.sub(" ", value)  # -92%
    value = re.sub(r"[|•·]+", " ", value)
    value = clean_text(value).strip(" -–—,:;")
    return value


def _has_handled_descendant(el) -> bool:
    for node in el.iterdescendants():
        if isinstance(node.tag, str) and node.tag.lower() in HANDLED_TAGS:
            return True
    return False


def _split_kv(text: str, tag: str, el) -> tuple[str, str] | None:
    match = KV_RE.match(text)
    if not match:
        return None
    key = clean_text(match.group("key"))
    value = clean_text(match.group("value"))
    if not key or not value:
        return None
    if len(key) > 40 or len(value) > 400:
        return None
    if re.search(r"[.!?]", key):
        return None
    lowered = key.lower()
    lookup = re.sub(r"\s*\([^)]*\)\s*", " ", lowered).strip()
    has_strong = bool(el.xpath("./strong|./b|./*[1][self::strong or self::b]"))
    if lowered in KNOWN_KEYS or lookup in KNOWN_KEYS:
        return key, value
    if tag in {"li", "dt", "dd"} and len(key.split()) <= 4:
        return key, value
    if has_strong and len(key.split()) <= 4:
        return key, value
    return None


def _as_price(text: str, class_hint: str):
    stripped = text.strip()
    if len(stripped) <= 48:
        discount = DISCOUNT_RE.fullmatch(stripped)
        if discount:
            return None, None, PriceKind.DISCOUNT, stripped
        if is_discount(stripped, class_hint) and len(stripped) <= 40 and DISCOUNT_HINT_RE.search(stripped):
            percent = DISCOUNT_RE.search(stripped)
            if percent:
                return None, None, PriceKind.DISCOUNT, stripped
    if not looks_like_price(stripped, class_hint):
        return None
    matches = extract_prices(PRICE_LABEL_RE.sub("", stripped))
    if not matches:
        return None
    match = matches[0]
    role_name = detect_price_role(stripped, class_hint)
    try:
        role = PriceKind(role_name)
    except ValueError:
        role = PriceKind.OTHER
    return match.amount, match.currency, role, match.raw


def _as_contact(text: str, tag: str) -> tuple[ContactType, str] | None:
    if len(text) > 100:
        return None
    email = _find_email(text)
    if email and len(text) - len(email) <= 25:
        return ContactType.EMAIL, email
    phone = _find_phone(text)
    if phone and tag in {"a", "address", "p", "li", "div", "span", "strong", "b"}:
        digits = re.sub(r"\D", "", phone)
        if 10 <= len(digits) <= 15 and len(text) - len(phone) <= 20:
            return ContactType.PHONE, phone.strip()
    return None


def _find_email(text: str) -> str | None:
    match = EMAIL_RE.search(text)
    return match.group(0) if match else None


def _br_segments(el) -> list[str]:
    """Return text segments separated by <br>, preserving inline markup text."""
    parts: list[str] = []
    current: list[str] = []
    for node in el.iter():
        if node is not el and isinstance(node.tag, str) and node.tag.lower() == "br":
            parts.append(clean_text(" ".join(current)))
            current = []
            if node.tail:
                current.append(node.tail)
            continue
        if node.text:
            current.append(node.text)
        if node is not el and node.tail:
            current.append(node.tail)
    parts.append(clean_text(" ".join(current)))
    return [part for part in parts if part]


def _find_phone(text: str) -> str | None:
    for match in PHONE_RE.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if 10 <= len(digits) <= 15:
            return match.group(0).strip()
    return None


def _is_noise_text(text: str) -> bool:
    lowered = text.lower()
    if COPYRIGHT_RE.search(text) and len(text) < 200:
        return True
    if len(text) <= 300 and any(
        phrase in lowered
        for phrase in (
            "this page displays a fallback",
            "interactive scripts did not run",
            "please enable javascript",
            "javascript is disabled",
            "включите javascript",
            "для работы сайта включите",
            "браузер не поддерживается",
            "your browser is not supported",
        )
    ):
        return True
    # Anti-bot / firewall interstitials must not become page content. These
    # blocks usually survive markup cleanup because they are the only thing on
    # the page (Avito, Cloudflare, DDoS-Guard, etc.).
    if len(text) <= 400 and any(
        phrase in lowered
        for phrase in (
            "нужна небольшая проверка браузера",
            "проверка браузера",
            "что делать, если проблема повторяется",
            "проблема с ip",
            "что не так с ip-адресом",
            "если и это не сработает",
            "напишите в поддержку",
            "интернет-провайдера и ip-адрес",
            "постараемся помочь",
            "отключить vpn",
            "отключить adblock",
            "перезагрузить роутер",
            "поставьте галочку и нажмите",
            "введите символы с картинки",
            "пройти проверку",
            "доступ ограничен",
            "checking your browser",
            "just a moment",
            "verify you are human",
            "are you a robot",
            "attention required",
            "access denied",
            "request blocked",
            "too many requests",
        )
    ):
        return True
    if len(text) <= 120 and any(
        phrase in lowered
        for phrase in (
            "политика конфиденциальности",
            "privacy policy",
            "мы используем cookie",
            "we use cookies",
            "используя сайт",
            "by using this site",
        )
    ):
        return True
    return False


def _is_control_text(text: str, rules: BoilerplateRules) -> bool:
    stripped = CONTROL_STRIP_RE.sub("", text).strip().lower()
    stripped = stripped.replace("’", "'").replace("‘", "'")
    if not stripped:
        return False
    if stripped in rules.control_phrases:
        return True
    if len(stripped) > 120:
        return False
    # A paragraph may consist of several action labels joined by spaces or
    # separators ("Become a Member Donate to the PSF"). Strip known multi-word
    # labels and treat what is left as noise when only a few connector words remain.
    remainder = stripped
    matched = 0
    for phrase in sorted(rules.control_phrases, key=len, reverse=True):
        if len(phrase) < 7 or " " not in phrase:
            continue
        if phrase in remainder:
            matched += 1
            remainder = remainder.replace(phrase, " ")
    if matched < 2:
        return False
    remainder = re.sub(r"[\s\-–—→←»«\[\]()|·•/;,:?!]+", " ", remainder).strip()
    return len(remainder.split()) <= 3 and len(remainder) <= 30


def _looks_like_menu(el) -> bool:
    if el.tag.lower() in {"table", "dl"}:
        return False
    if el.xpath(".//img") or extract_prices(text_of_safe(el)):
        return False
    links = link_count(el)
    if links < 3:
        return False
    density = link_density(el)
    text_len = len(text_of_safe(el))
    return (density > 0.7 and text_len < 500) or (links >= 5 and density > 0.5 and text_len < 250)


def text_of_safe(el) -> str:
    try:
        return clean_text(el.text_content())
    except Exception:
        return ""


def _child_looks_like_price(el) -> bool:
    text = collect_text(el)
    if not text or len(text) > 48:
        return False
    if DISCOUNT_RE.fullmatch(text.strip()):
        return True
    return looks_like_price(text, f"{el.get('class') or ''} {el.get('id') or ''}")
