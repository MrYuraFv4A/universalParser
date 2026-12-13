from __future__ import annotations

import hashlib
import time
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .classify.classifier import classify_page
from .config import load_boilerplate_rules, load_config, load_page_type_rules
from .dom.boilerplate import remove_boilerplate
from .dom.build import build_tree, count_nodes
from .dom.locate import locate_content
from .dom.sanitize import sanitize_tree
from .extract.blocks import GROUP_MAIN, GROUP_OTHER, GROUP_PRIORITY, collect_blocks
from .extract.contacts import ensure_contact_blocks, extract_contact_items
from .extract.metadata import extract_metadata
from .extract.prices import ensure_structured_price_blocks, extract_price_items
from .extract.structured import extract_structured
from .fetch.client import FetchResult, fetch_page
from .model.enums import BlockKind, PageType
from .model.page import (
    Classification,
    ContentBlock,
    Evidence,
    ExtractionStats,
    FetchInfo,
    PageReport,
    SourceRef,
)
from .stealth import detect_challenge, visible_text_length
from .utils.text import clean_text, normalized_key


@dataclass
class ParseDebug:
    """Optional diagnostics collected while parsing."""

    removed: list[dict[str, str]] = field(default_factory=list)
    timings_ms: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def parse_url(
    url: str,
    config=None,
    render: str | None = None,
    debug: ParseDebug | None = None,
) -> PageReport:
    cfg = config or load_config()
    started = time.perf_counter()
    fetched = fetch_page(url, cfg, render)
    if debug is not None:
        debug.timings_ms["fetch"] = round((time.perf_counter() - started) * 1000, 1)
        debug.warnings.extend(fetched.warnings)
    return _build_report(fetched, url, cfg, debug)


def parse_html(
    html: str,
    base_url: str = "about:blank",
    config=None,
    debug: ParseDebug | None = None,
    status: int = 200,
) -> PageReport:
    cfg = config or load_config()
    fetched = FetchResult(
        requested_url=base_url,
        final_url=base_url,
        status=status,
        content=html.encode("utf-8"),
        html=html,
        content_type="text/html; charset=utf-8",
        elapsed_ms=0,
        renderer="cache",
    )
    return _build_report(fetched, base_url, cfg, debug)


def _build_report(
    fetched: FetchResult,
    requested_url: str,
    config,
    debug: ParseDebug | None,
) -> PageReport:
    timings: dict[str, float] = {}
    warnings: list[str] = list(fetched.warnings)

    # Transports normally set ``challenge``; parse_html() and cached HTML do not.
    # Re-check here so an anti-bot interstitial is never mistaken for content.
    challenge_name = fetched.challenge or detect_challenge(fetched.status, fetched.html)
    if challenge_name and not fetched.challenge:
        warnings.append(f"anti-bot challenge detected: {challenge_name}")
    challenge_page = bool(challenge_name) and visible_text_length(fetched.html) < 3000

    def stage(name: str, function):
        started = time.perf_counter()
        result = function()
        timings[name] = round((time.perf_counter() - started) * 1000, 1)
        return result

    tree = stage("build", lambda: build_tree(fetched.html, fetched.final_url))
    nodes_total = count_nodes(tree)

    structured = stage("structured", lambda: extract_structured(tree))
    warnings.extend(structured.warnings)

    meta = stage("metadata", lambda: extract_metadata(tree, fetched.final_url, structured))
    original_tree = deepcopy(tree)

    boilerplate_rules = load_boilerplate_rules()
    page_type_rules = load_page_type_rules()

    try:
        classification = stage(
            "classify",
            lambda: classify_page(
                original_tree,
                fetched.final_url,
                meta,
                structured,
                page_type_rules,
                status=fetched.status,
                min_confidence=config.classify.min_confidence,
            ),
        )
    except Exception as exc:
        classification = Classification(
            section="Другая страница", type="other", confidence=0.2, evidence=[]
        )
        warnings.append(f"classification failed: {type(exc).__name__}: {exc}")

    if challenge_page:
        classification = Classification(
            section="Доступ ограничен",
            type=PageType.ERROR,
            confidence=0.9,
            evidence=[
                Evidence(
                    page_type=PageType.ERROR,
                    signal="anti-bot",
                    weight=1.0,
                    detail=challenge_name,
                )
            ],
        )

    sanitized, sanitize_removed = stage(
        "sanitize", lambda: sanitize_tree(tree, config)
    )
    content_root = stage("locate", lambda: locate_content(sanitized))
    cleaned_root, boiler_removed, boiler_warning = stage(
        "boilerplate",
        lambda: remove_boilerplate(content_root, boilerplate_rules, config.boilerplate),
    )
    if boiler_warning:
        warnings.append(boiler_warning)

    if challenge_page:
        # Do not turn "check your browser" instructions into page content.
        blocks, extracted, deduped = [], 0, 0
        warnings.append(
            f"anti-bot interstitial ({challenge_name}); content extraction skipped"
        )
    else:
        try:
            blocks, extracted, deduped = stage(
                "blocks",
                lambda: collect_blocks(
                    cleaned_root,
                    config,
                    boilerplate_rules,
                    base_url=fetched.final_url,
                    listing=classification.type
                    in {PageType.CATEGORY, PageType.SEARCH, PageType.HOME},
                ),
            )
        except Exception as exc:  # keep the report usable even on exotic markup
            blocks, extracted, deduped = [], 0, 0
            warnings.append(f"block extraction failed: {type(exc).__name__}: {exc}")

        try:
            ensure_structured_price_blocks(blocks, structured)
            ensure_contact_blocks(blocks, original_tree, structured)
        except Exception as exc:
            warnings.append(f"structured augmentation failed: {type(exc).__name__}: {exc}")

        _ensure_meta_h1(blocks, meta)
    if len(blocks) >= config.extract.max_blocks:
        warnings.append(
            f"block limit of {config.extract.max_blocks} reached; content may be truncated"
        )
    if classification.type in {PageType.CATEGORY, PageType.SEARCH, PageType.HOME}:
        # On listing pages keep each price next to its card instead of
        # moving all prices into a separate "Цена и оплата" group.
        for block in blocks:
            if block.kind == BlockKind.PRICE and block.group == "Цена и оплата":
                block.group = GROUP_MAIN
    else:
        # Even when the page is not classified as a listing, keep a price
        # attached to a card whose name/link block was extracted.
        card_urls = {
            block.payload.url
            for block in blocks
            if block.payload.url and block.kind != BlockKind.PRICE
        }
        for block in blocks:
            if (
                block.kind == BlockKind.PRICE
                and block.group == "Цена и оплата"
                and block.payload.url in card_urls
            ):
                block.group = GROUP_MAIN
    blocks = _order_blocks(blocks)

    try:
        prices = extract_price_items(blocks, structured)
        contacts = extract_contact_items(blocks)
    except Exception as exc:
        prices, contacts = [], []
        warnings.append(f"price/contact extraction failed: {type(exc).__name__}: {exc}")

    if not blocks:
        warnings.append("no useful content blocks were found")
    if (
        classification.type.value == "other"
        and classification.confidence < config.classify.min_confidence
    ):
        warnings.append("page section could not be determined with enough confidence")

    removed_total = len(sanitize_removed) + len(boiler_removed)
    stats = ExtractionStats(
        nodes_total=nodes_total,
        boilerplate_removed=removed_total,
        blocks_extracted=extracted,
        blocks_deduped=deduped,
        blocks_final=len(blocks),
    )

    now = datetime.now(timezone.utc)
    report = PageReport(
        schema_version="1.0",
        report_id=_report_id(fetched.final_url, meta.title, fetched.content, len(blocks), now),
        url=fetched.final_url,
        fetched_at=now,
        fetch=FetchInfo(
            requested_url=fetched.requested_url,
            final_url=fetched.final_url,
            status=fetched.status,
            content_type=fetched.content_type,
            size_bytes=fetched.size_bytes,
            elapsed_ms=fetched.elapsed_ms,
            renderer=fetched.renderer if fetched.renderer in {"http", "browser", "cache"} else "http",
        ),
        classification=classification,
        meta=meta,
        blocks=blocks,
        prices=prices,
        contacts=contacts,
        structured_data=_json_safe_items(structured.items),
        stats=stats,
        warnings=_dedupe(warnings),
    )

    if debug is not None:
        debug.removed.extend(sanitize_removed)
        debug.removed.extend(boiler_removed)
        debug.timings_ms.update(timings)
        debug.warnings = list(report.warnings)

    return report


def _ensure_meta_h1(blocks: list[ContentBlock], meta) -> None:
    h1 = clean_text(meta.h1)
    if not h1:
        return
    if meta.site_name and normalized_key(h1) == normalized_key(meta.site_name):
        return
    if any(
        block.kind == BlockKind.HEADING and normalized_key(block.text) == normalized_key(h1)
        for block in blocks
    ):
        return
    blocks.insert(
        0,
        ContentBlock(
            id="",
            order=0,
            kind=BlockKind.HEADING,
            text=h1,
            group=GROUP_MAIN,
            heading_level=1,
            source=SourceRef(method="metadata", selector="h1"),
            confidence=0.8,
        ),
    )


def _order_blocks(blocks: list[ContentBlock]) -> list[ContentBlock]:
    indexed = list(enumerate(blocks))
    indexed.sort(
        key=lambda pair: (
            GROUP_PRIORITY.get(pair[1].group or GROUP_OTHER, GROUP_PRIORITY[GROUP_OTHER]),
            pair[0],
        )
    )
    ordered = [block for _, block in indexed]
    for index, block in enumerate(ordered, start=1):
        block.order = index
        block.id = f"b-{index:03d}"
    return ordered


def _report_id(url: str, title: str | None, content: bytes, block_count: int, now: datetime) -> str:
    digest = hashlib.sha1()
    digest.update(url.encode("utf-8", "ignore"))
    digest.update(b"|")
    digest.update((title or "").encode("utf-8", "ignore"))
    digest.update(b"|")
    digest.update(str(block_count).encode("ascii"))
    digest.update(b"|")
    digest.update(content)
    return f"rp_{now:%Y%m%d}_{digest.hexdigest()[:8]}"


def _json_safe_items(items: list) -> list[dict]:
    result: list[dict] = []
    for item in items:
        if isinstance(item, dict):
            result.append(_json_safe(item))
    return result


def _json_safe(value):
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result
