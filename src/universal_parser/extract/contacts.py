from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote

from ..model.enums import BlockKind, ContactType
from ..model.page import BlockPayload, ContactItem, ContentBlock, SourceRef
from ..utils.text import clean_text, normalized_key
from .blocks import EMAIL_RE, PHONE_RE
from .structured import StructuredData, as_list

CONTACT_WORD_RE = re.compile(
    r"тел|phone|tel\b|звон|contact|почт|mail|адрес|address|факс|fax|support|поддержк",
    re.IGNORECASE,
)


def _normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    if len(digits) == 11 and digits.startswith("7"):
        return "+" + digits
    if raw.strip().startswith("+") and digits:
        return "+" + digits
    return digits or raw.strip()


def _normalize_value(contact_type: ContactType, value: str) -> str:
    value = clean_text(value)
    if contact_type == ContactType.EMAIL:
        return value.lower()
    if contact_type == ContactType.PHONE:
        return _normalize_phone(value)
    return normalized_key(value)


def _format_address(value: Any) -> str | None:
    if isinstance(value, str):
        text = clean_text(value)
        return text or None
    if isinstance(value, dict):
        country = value.get("addressCountry")
        if isinstance(country, dict):
            country = country.get("name")
        parts = [
            value.get("streetAddress"),
            value.get("addressLocality"),
            value.get("addressRegion"),
            value.get("postalCode"),
            country,
        ]
        text = clean_text(", ".join(str(part) for part in parts if part))
        return text or None
    return None


def _structured_candidates(
    structured: StructuredData,
) -> list[tuple[ContactType, str, str, str]]:
    """Return (type, value, display, source) candidates."""
    result: list[tuple[ContactType, str, str, str]] = []
    seen: set[tuple[ContactType, str]] = set()

    def push(contact_type: ContactType, value: Any, source: str) -> None:
        if value is None:
            return
        display = clean_text(str(value))
        if not display:
            return
        if contact_type == ContactType.ADDRESS:
            display = _format_address(value) or display
        key = (contact_type, _normalize_value(contact_type, display))
        if key in seen:
            return
        seen.add(key)
        result.append((contact_type, display, display, source))

    for item in structured.items:
        for phone in as_list(item.get("telephone")):
            push(ContactType.PHONE, phone, "json-ld:telephone")
        for email in as_list(item.get("email")):
            push(ContactType.EMAIL, email, "json-ld:email")
        if item.get("address") is not None:
            push(ContactType.ADDRESS, item.get("address"), "json-ld:address")
        for point in as_list(item.get("contactPoint")):
            if not isinstance(point, dict):
                continue
            for phone in as_list(point.get("telephone")):
                push(ContactType.PHONE, phone, "json-ld:contactPoint.telephone")
            for email in as_list(point.get("email")):
                push(ContactType.EMAIL, email, "json-ld:contactPoint.email")
    return result


def _tree_candidates(tree) -> list[tuple[ContactType, str, str, str]]:
    result: list[tuple[ContactType, str, str, str]] = []
    seen: set[tuple[ContactType, str]] = set()

    def push(contact_type: ContactType, value: str, display: str, source: str) -> None:
        display = clean_text(display) or value
        key = (contact_type, _normalize_value(contact_type, value))
        if not value or key in seen:
            return
        seen.add(key)
        result.append((contact_type, value, display, source))

    for link in tree.xpath("//a[starts-with(@href,'tel:') or starts-with(@href,'TEL:')]"):
        href = unquote(link.get("href") or "")[4:].split("?")[0]
        push(ContactType.PHONE, href, link.text_content() or href, "a[href^=tel:]")

    for link in tree.xpath("//a[starts-with(@href,'mailto:') or starts-with(@href,'MAILTO:')]"):
        href = unquote(link.get("href") or "")[7:].split("?")[0]
        push(ContactType.EMAIL, href, link.text_content() or href, "a[href^=mailto:]")

    for el in tree.xpath("//*[@itemprop='telephone']"):
        value = el.get("content") or el.text_content() or ""
        push(ContactType.PHONE, clean_text(value), clean_text(value), "itemprop=telephone")

    for el in tree.xpath("//*[@itemprop='email']"):
        value = el.get("content") or el.text_content() or ""
        push(ContactType.EMAIL, clean_text(value), clean_text(value), "itemprop=email")

    return result


def ensure_contact_blocks(
    blocks: list[ContentBlock],
    tree,
    structured: StructuredData,
) -> None:
    """Add blocks for contacts found outside the cleaned content (e.g. footer)."""
    candidates = _structured_candidates(structured) + _tree_candidates(tree)
    if not candidates:
        return

    existing_text = normalized_key(" ".join(block.text for block in blocks))
    added = 0
    for contact_type, value, display, source in candidates:
        if added >= 12:
            break
        if existing_text and normalized_key(value) and normalized_key(value) in existing_text:
            continue
        blocks.append(
            ContentBlock(
                id="",
                order=0,
                kind=BlockKind.CONTACT,
                text=display or value,
                group="Контакты",
                payload=BlockPayload(contact_type=contact_type),
                source=SourceRef(
                    method="structured" if source.startswith("json-ld") else "regex",
                    selector=source,
                ),
                confidence=0.9,
            )
        )
        existing_text += " " + normalized_key(value)
        added += 1


def extract_contact_items(blocks: list[ContentBlock]) -> list[ContactItem]:
    items: list[ContactItem] = []
    seen: set[tuple[ContactType, str]] = set()

    def push(
        block: ContentBlock,
        contact_type: ContactType,
        value: str,
        raw: str,
        confidence: float,
    ) -> None:
        value = clean_text(value)
        if not value:
            return
        key = (contact_type, _normalize_value(contact_type, value))
        if key in seen:
            return
        seen.add(key)
        items.append(
            ContactItem(
                block_id=block.id,
                type=contact_type,
                value=value,
                raw=clean_text(raw) or value,
                confidence=confidence,
            )
        )

    for block in blocks:
        if block.kind == BlockKind.CONTACT:
            contact_type = block.payload.contact_type
            if contact_type is None:
                contact_type = _detect_type(block.text)
            if contact_type is not None:
                push(block, contact_type, block.text, block.text, block.confidence)
            continue

        if block.kind == BlockKind.KEY_VALUE and block.payload.contact_type:
            push(
                block,
                block.payload.contact_type,
                block.payload.value or block.text,
                block.text,
                block.confidence,
            )
            continue

        if len(block.text) > 400:
            continue

        email = EMAIL_RE.search(block.text)
        if email:
            push(block, ContactType.EMAIL, email.group(0), email.group(0), 0.8)

        if len(block.text) <= 160:
            for match in PHONE_RE.finditer(block.text):
                digits = re.sub(r"\D", "", match.group(0))
                if 10 <= len(digits) <= 15:
                    confidence = 0.85 if CONTACT_WORD_RE.search(block.text) else 0.65
                    push(block, ContactType.PHONE, match.group(0), match.group(0), confidence)
                    break

    order = {block.id: block.order for block in blocks}
    items.sort(key=lambda item: order.get(item.block_id, 10**9))
    return items


def _detect_type(text: str) -> ContactType | None:
    if EMAIL_RE.fullmatch(text.strip()):
        return ContactType.EMAIL
    if PHONE_RE.fullmatch(text.strip()):
        digits = re.sub(r"\D", "", text)
        if 10 <= len(digits) <= 15:
            return ContactType.PHONE
    if "@" in text and "." in text:
        return ContactType.EMAIL
    return None
