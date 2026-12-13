from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class StructuredData:
    items: list[dict[str, Any]] = field(default_factory=list)
    by_type: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    type_names: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def of_type(self, *names: str) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for name in names:
            result.extend(self.by_type.get(name.lower(), []))
        return result

    def has(self, *names: str) -> bool:
        return any(name.lower() in self.by_type for name in names)


def _add_type(store: StructuredData, name: str) -> None:
    if name and name not in store.type_names:
        store.type_names.append(name)


def _index(store: StructuredData, item: dict[str, Any]) -> None:
    item_type = item.get("@type") or item.get("type")
    names: list[str] = []
    if isinstance(item_type, str):
        names = [item_type]
    elif isinstance(item_type, list):
        names = [str(x) for x in item_type if isinstance(x, str)]
    for name in names:
        _add_type(store, name)
        store.by_type.setdefault(name.lower(), []).append(item)


def _add_value(value: Any, store: StructuredData, depth: int = 0) -> None:
    """Register only top-level JSON-LD entities (not nested authors/offers)."""
    if depth > 4:
        return
    if isinstance(value, list):
        for child in value:
            _add_value(child, store, depth + 1)
        return
    if not isinstance(value, dict):
        return
    graph = value.get("@graph")
    if isinstance(graph, list):
        if "@type" in value or "type" in value:
            store.items.append(value)
            _index(store, value)
        for child in graph:
            if isinstance(child, dict):
                store.items.append(child)
                _index(store, child)
        return
    if "@type" in value or "type" in value:
        store.items.append(value)
        _index(store, value)


def _loads(text: str) -> Any:
    text = text.strip().lstrip("\ufeff")
    if text.startswith("<!--"):
        text = text[4:]
    if text.endswith("-->"):
        text = text[:-3]
    text = text.strip().rstrip(";")
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"[\{\[]", text)
        if not match:
            raise
        try:
            value, _ = json.JSONDecoder().raw_decode(text[match.start() :])
            return value
        except json.JSONDecodeError:
            raise


def extract_structured(tree) -> StructuredData:
    store = StructuredData()
    scripts = [
        script
        for script in tree.xpath("//script[@type]")
        if "ld+json" in (script.get("type") or "").lower()
    ]
    for index, script in enumerate(scripts, start=1):
        raw = script.text or ""
        try:
            value = _loads(raw)
        except Exception as exc:
            store.warnings.append(
                f"JSON-LD block #{index} could not be parsed: {str(exc)[:120]}"
            )
            continue
        if value is None:
            continue
        _add_value(value, store)
    return store


def breadcrumbs(store: StructuredData) -> list[dict[str, Any]]:
    crumbs: list[dict[str, Any]] = []
    for item in store.of_type("BreadcrumbList"):
        elements = item.get("itemListElement") or []
        if isinstance(elements, dict):
            elements = [elements]
        for element in elements:
            if not isinstance(element, dict):
                continue
            name = element.get("name")
            if not name and isinstance(element.get("item"), dict):
                name = element["item"].get("name")
            if name:
                crumbs.append({"name": str(name), "position": element.get("position")})
    return crumbs


def as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]
