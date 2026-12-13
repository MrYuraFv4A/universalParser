from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from ..model.enums import BlockKind, PriceKind
from ..model.page import BlockPayload, ContentBlock, PriceItem, SourceRef
from ..utils.money import (
    PRICE_LABEL_RE,
    detect_price_role,
    extract_prices,
    format_price,
    normalize_currency,
    parse_amount,
    price_label,
)
from ..utils.text import clean_text, normalized_key
from .structured import StructuredData, as_list

AVAILABILITY_MAP = {
    "instock": "В наличии",
    "outofstock": "Нет в наличии",
    "preorder": "Под заказ",
    "backorder": "Под заказ",
    "soldout": "Продано",
    "limitedavailability": "Ограниченное количество",
    "instoreonly": "В наличии в магазине",
    "onlineonly": "Только онлайн",
    "discontinued": "Снято с продажи",
}


def _to_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None
    text = clean_text(str(value))
    return parse_amount(text) if text else None


def _availability(value: Any) -> str | None:
    if not value:
        return None
    text = str(value).rstrip("/").rsplit("/", 1)[-1]
    return AVAILABILITY_MAP.get(text.lower())


def structured_offers(structured: StructuredData) -> list[dict[str, Any]]:
    """Extract normalized offers from JSON-LD/microdata-like structures."""
    offers: list[dict[str, Any]] = []
    seen: set[int] = set()

    products = structured.of_type(
        "Product", "IndividualProduct", "ProductModel", "Vehicle", "Book", "SoftwareApplication"
    )
    for product in products:
        for offer in as_list(product.get("offers")):
            if isinstance(offer, dict) and id(offer) not in seen:
                seen.add(id(offer))
                normalized = _normalize_offer(offer)
                if normalized:
                    offers.append(normalized)

    for offer in structured.of_type("Offer", "AggregateOffer"):
        if id(offer) in seen:
            continue
        seen.add(id(offer))
        normalized = _normalize_offer(offer)
        if normalized:
            offers.append(normalized)

    return offers


def _normalize_offer(offer: dict[str, Any]) -> dict[str, Any] | None:
    price_spec = offer.get("priceSpecification")
    if not isinstance(price_spec, dict):
        price_spec = {}
    amount = _to_decimal(
        next(
            (
                value
                for value in (
                    offer.get("price"),
                    offer.get("lowPrice"),
                    price_spec.get("price"),
                )
                if value is not None
            ),
            None,
        )
    )
    if amount is None:
        return None
    currency = normalize_currency(
        offer.get("priceCurrency") or price_spec.get("priceCurrency")
    )
    offer_type = str(offer.get("@type") or "").lower()
    label = "Цена от" if offer_type == "aggregateoffer" and offer.get("lowPrice") else "Цена"
    return {
        "amount": amount,
        "currency": currency,
        "availability": _availability(offer.get("availability")),
        "label": label,
        "kind": PriceKind.CURRENT.value,
    }


def ensure_structured_price_blocks(
    blocks: list[ContentBlock],
    structured: StructuredData,
) -> None:
    """Add synthetic blocks when the price is only present in structured data."""
    products = structured.of_type(
        "Product", "IndividualProduct", "ProductModel", "Vehicle", "Book", "SoftwareApplication"
    )
    offers = structured_offers(structured)
    if not offers:
        return
    # Category pages list many products: do not duplicate every card.
    if len(products) > 1 or len(offers) > 3:
        return

    existing_amounts = {
        (block.payload.amount, block.payload.currency)
        for block in blocks
        if block.kind == BlockKind.PRICE and block.payload.amount is not None
    }

    for offer in offers:
        key = (offer["amount"], offer["currency"])
        if key in existing_amounts:
            continue
        existing_amounts.add(key)
        blocks.append(
            ContentBlock(
                id="",
                order=0,
                kind=BlockKind.PRICE,
                text=format_price(offer["amount"], offer["currency"]),
                group="Цена и оплата",
                payload=BlockPayload(
                    amount=offer["amount"],
                    currency=offer["currency"],
                    price_role=PriceKind(offer["kind"]),
                ),
                source=SourceRef(method="structured", selector="json-ld:offers.price"),
                confidence=0.92,
            )
        )

    availability = next((offer.get("availability") for offer in offers if offer.get("availability")), None)
    if availability:
        already = any(
            "налич" in block.text.lower()
            or "под заказ" in block.text.lower()
            or "in stock" in block.text.lower()
            for block in blocks
        )
        if not already:
            blocks.append(
                ContentBlock(
                    id="",
                    order=0,
                    kind=BlockKind.KEY_VALUE,
                    text=f"Наличие: {availability}",
                    group="Цена и оплата",
                    payload=BlockPayload(key="Наличие", value=availability),
                    source=SourceRef(method="structured", selector="json-ld:offers.availability"),
                    confidence=0.9,
                )
            )


def extract_price_items(
    blocks: list[ContentBlock],
    structured: StructuredData,
) -> list[PriceItem]:
    items: list[PriceItem] = []
    seen: set[tuple] = set()

    def push(
        block: ContentBlock,
        amount: Decimal | None,
        currency: str | None,
        raw: str,
        kind: PriceKind,
        confidence: float,
        label: str | None = None,
    ) -> None:
        key = (
            block.id,
            amount,
            currency,
            kind.value,
            normalized_key(raw) if amount is None else None,
        )
        if key in seen:
            return
        seen.add(key)
        items.append(
            PriceItem(
                block_id=block.id,
                amount=amount,
                currency=currency,
                raw=raw,
                kind=kind,
                label=label or price_label(kind.value),
                confidence=confidence,
            )
        )

    for block in blocks:
        if block.kind == BlockKind.PRICE:
            role = block.payload.price_role or PriceKind.OTHER
            push(
                block,
                block.payload.amount,
                block.payload.currency,
                block.text,
                role,
                block.confidence,
            )
            continue

        if len(block.text) > 240:
            continue
        matches = extract_prices(PRICE_LABEL_RE.sub("", block.text))
        for match in matches[:4]:
            role_name = detect_price_role(block.text, block.source.selector or "")
            try:
                role = PriceKind(role_name)
            except ValueError:
                role = PriceKind.OTHER
            push(block, match.amount, match.currency, match.raw, role, 0.7)

    # Structured offers that already have a synthetic block get indexed too.
    for offer in structured_offers(structured):
        match_block = next(
            (
                block
                for block in blocks
                if block.kind == BlockKind.PRICE
                and block.payload.amount == offer["amount"]
                and (block.payload.currency or offer["currency"]) == offer["currency"]
            ),
            None,
        )
        if match_block is not None:
            push(
                match_block,
                offer["amount"],
                offer["currency"],
                match_block.text,
                PriceKind.CURRENT,
                0.92,
                offer.get("label"),
            )

    order = {block.id: block.order for block in blocks}
    items.sort(key=lambda item: order.get(item.block_id, 10**9))
    return items
