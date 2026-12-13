from __future__ import annotations

from collections import defaultdict

from ..config import PageTypeRules
from ..model.enums import PageType
from ..extract.structured import StructuredData
from ..model.page import Classification, Evidence, PageMeta
from .signals import Signal, gather_signals

DEFAULT_LABELS = {
    PageType.HOME: "Главная страница",
    PageType.CATEGORY: "Каталог / список",
    PageType.PRODUCT: "Карточка товара",
    PageType.ARTICLE: "Статья / новость",
    PageType.PROFILE: "Страница пользователя",
    PageType.CONTACTS: "Контакты",
    PageType.ABOUT: "О компании",
    PageType.CART: "Корзина",
    PageType.CHECKOUT: "Оформление заказа",
    PageType.LOGIN: "Вход / авторизация",
    PageType.SEARCH: "Результаты поиска",
    PageType.ERROR: "Страница ошибки",
    PageType.OTHER: "Другая страница",
}


def classify_page(
    tree,
    url: str,
    meta: PageMeta,
    structured: StructuredData,
    rules: PageTypeRules,
    status: int = 200,
    min_confidence: float = 0.35,
) -> Classification:
    signals = gather_signals(tree, url, meta, structured, rules, status)
    if not signals:
        return Classification(
            section=label_for(PageType.OTHER, rules),
            type=PageType.OTHER,
            confidence=0.3,
            evidence=[],
        )

    scores: dict[PageType, float] = defaultdict(float)
    weights: dict[PageType, float] = defaultdict(float)
    for signal in signals:
        scores[signal.type] = 1.0 - (1.0 - scores[signal.type]) * (1.0 - signal.weight)
        weights[signal.type] += signal.weight

    best_type = max(scores, key=lambda ptype: (scores[ptype], weights[ptype]))
    confidence = min(0.98, round(scores[best_type], 2))

    if confidence < min_confidence:
        return Classification(
            section=label_for(PageType.OTHER, rules),
            type=PageType.OTHER,
            confidence=max(0.2, confidence),
            evidence=_evidence(signals),
        )

    return Classification(
        section=label_for(best_type, rules),
        type=best_type,
        confidence=confidence,
        evidence=_evidence(signals),
    )


def label_for(page_type: PageType, rules: PageTypeRules) -> str:
    return rules.labels.get(page_type.value) or DEFAULT_LABELS.get(
        page_type, "Другая страница"
    )


def _evidence(signals: list[Signal]) -> list[Evidence]:
    ordered = sorted(signals, key=lambda item: (-item.weight, item.type.value))
    return [
        Evidence(
            page_type=signal.type,
            signal=signal.signal,
            weight=round(signal.weight, 2),
            detail=signal.detail,
        )
        for signal in ordered
    ]
