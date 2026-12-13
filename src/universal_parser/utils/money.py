from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

CURRENCY_SYMBOLS: dict[str, str] = {
    "₽": "RUB",
    "руб": "RUB",
    "руб.": "RUB",
    "р.": "RUB",
    "rub": "RUB",
    "$": "USD",
    "usd": "USD",
    "€": "EUR",
    "eur": "EUR",
    "₸": "KZT",
    "kzt": "KZT",
    "₴": "UAH",
    "uah": "UAH",
    "£": "GBP",
    "gbp": "GBP",
    "byn": "BYN",
    "₾": "GEL",
    "gel": "GEL",
    "₹": "INR",
    "inr": "INR",
    "¥": "CNY",
    "cny": "CNY",
    "₺": "TRY",
    "try": "TRY",
    "zł": "PLN",
    "pln": "PLN",
}

_SYMBOL_TO_CODE = {
    "₽": "RUB",
    "$": "USD",
    "€": "EUR",
    "₸": "KZT",
    "₴": "UAH",
    "£": "GBP",
    "₾": "GEL",
    "₹": "INR",
    "¥": "CNY",
    "₺": "TRY",
    "zł": "PLN",
    "руб.": "RUB",
    "руб": "RUB",
    "р.": "RUB",
}

_AMOUNT = (
    r"(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d{1,2})?"
    r"|\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{1,2})?"
    r"|\d+(?:[.,]\d{1,2})?)"
)
_CURRENCY = r"(?:₽|руб\.?|р\.|RUB|USD|EUR|\$|€|₸|₴|£|₾|₹|¥|₺|zł|BYN|UAH|KZT|PLN)"

PRICE_RE = re.compile(
    rf"(?<![\d.,])(?:от\s*)?(?P<amount>{_AMOUNT})\s*(?P<currency>{_CURRENCY})(?!\w)",
    re.IGNORECASE,
)
PRICE_PREFIX_RE = re.compile(
    rf"(?P<currency>{_CURRENCY})\s*(?P<amount>{_AMOUNT})(?![\d.,])",
    re.IGNORECASE,
)
DISCOUNT_RE = re.compile(r"(?:[−\-–]\s*)?(?P<percent>\d{1,3}(?:[.,]\d+)?)\s*%")
PRICE_HINT_RE = re.compile(r"price|amount|cost|цена|стоимост|итого|total", re.IGNORECASE)
DISCOUNT_HINT_RE = re.compile(r"discount|sale|скидк|экономи|выгод|акци", re.IGNORECASE)
OLD_HINT_RE = re.compile(r"old|was|старая|было|прежн", re.IGNORECASE)
DELIVERY_HINT_RE = re.compile(r"delivery|shipping|доставк", re.IGNORECASE)
PRICE_LABEL_RE = re.compile(
    r"^(?:старая цена|обычная цена|цена без скидки|цена со скидкой|old price|"
    r"regular price|цена|стоимость|price|our price|итого|total|к оплате|"
    r"к оплате:|было)\s*[:\-]?\s*",
    re.IGNORECASE,
)


@dataclass
class PriceMatch:
    amount: Decimal | None
    currency: str | None
    raw: str
    start: int
    end: int


def parse_amount(raw: str) -> Decimal | None:
    value = re.sub(r"[ \u00a0\u202f]", "", raw or "")
    value = value.replace("−", "-").replace("–", "-")
    if not value:
        return None
    try:
        if "," in value and "." in value:
            if value.rfind(",") > value.rfind("."):
                value = value.replace(".", "").replace(",", ".")
            else:
                value = value.replace(",", "")
        elif "," in value:
            head, _, tail = value.rpartition(",")
            if len(tail) == 3 and len(head) <= 3:
                value = value.replace(",", "")
            else:
                value = value.replace(",", ".")
        elif "." in value:
            head, _, tail = value.rpartition(".")
            if len(tail) == 3 and len(head) <= 3 and value.count(".") == 1:
                value = value.replace(".", "")
        return Decimal(value)
    except (InvalidOperation, ValueError):
        return None


def normalize_currency(token: str | None) -> str | None:
    if not token:
        return None
    token = token.strip()
    lower = token.lower()
    if lower in CURRENCY_SYMBOLS:
        return CURRENCY_SYMBOLS[lower]
    upper = token.upper()
    if upper in {"RUB", "USD", "EUR", "KZT", "UAH", "GBP", "BYN", "GEL", "INR", "CNY", "TRY", "PLN"}:
        return upper
    return _SYMBOL_TO_CODE.get(token) or _SYMBOL_TO_CODE.get(lower)


def extract_prices(text: str) -> list[PriceMatch]:
    if not text:
        return []
    matches: list[PriceMatch] = []
    seen_spans: list[tuple[int, int]] = []
    for regex in (PRICE_RE, PRICE_PREFIX_RE):
        for match in regex.finditer(text):
            span = match.span()
            if any(start <= span[0] < end or start < span[1] <= end for start, end in seen_spans):
                continue
            amount = parse_amount(match.group("amount"))
            if amount is None:
                continue
            matches.append(
                PriceMatch(
                    amount=amount,
                    currency=normalize_currency(match.group("currency")),
                    raw=match.group(0).strip(),
                    start=span[0],
                    end=span[1],
                )
            )
            seen_spans.append(span)
    matches.sort(key=lambda item: item.start)
    return matches


def looks_like_price(text: str, class_hint: str = "") -> bool:
    """True for short blocks that consist mostly of a price."""
    if not text:
        return False
    stripped = PRICE_LABEL_RE.sub("", text).strip()
    if len(stripped) > 80:
        return False
    matches = extract_prices(stripped)
    if not matches:
        return False
    if PRICE_HINT_RE.search(class_hint or ""):
        return True
    covered = sum(match.end - match.start for match in matches)
    return len(stripped) <= 64 and covered >= len(stripped) * 0.45


def is_discount(text: str, class_hint: str = "") -> bool:
    if not text:
        return False
    if DISCOUNT_HINT_RE.search(text) or DISCOUNT_HINT_RE.search(class_hint or ""):
        return True
    stripped = text.strip()
    return bool(DISCOUNT_RE.fullmatch(stripped.replace("скидка", "").strip()))


def detect_price_role(text: str, class_hint: str = "") -> str:
    hint = f"{text} {class_hint}".lower()
    if OLD_HINT_RE.search(hint):
        return "old"
    if DELIVERY_HINT_RE.search(hint):
        return "delivery"
    if DISCOUNT_HINT_RE.search(hint):
        return "discount"
    return "current"


def price_label(role: str) -> str:
    return {
        "current": "Цена",
        "old": "Старая цена",
        "discount": "Скидка",
        "delivery": "Доставка",
    }.get(role, "Цена")


def format_price(amount: Decimal | None, currency: str | None) -> str:
    if amount is None:
        return ""
    if amount == amount.to_integral_value():
        number = f"{int(amount):,}".replace(",", " ")
    else:
        number = f"{amount:,.2f}".replace(",", " ").replace(".", ",")
    symbol = {
        "RUB": "₽",
        "USD": "$",
        "EUR": "€",
        "KZT": "₸",
        "UAH": "₴",
        "GBP": "£",
        "BYN": "BYN",
        "GEL": "₾",
        "INR": "₹",
        "CNY": "¥",
        "TRY": "₺",
        "PLN": "zł",
    }.get(currency or "", currency or "")
    return f"{number} {symbol}".strip()
