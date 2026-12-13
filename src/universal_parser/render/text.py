from __future__ import annotations

import textwrap
from datetime import timezone

from ..model.enums import BlockKind, ContactType
from ..model.page import ContentBlock, PageReport
from ..utils.money import price_label
from ..utils.text import normalize_ws, truncate

VERSION = "0.1.0"
HEADER_RULE = "=" * 80
GROUP_RULE = "-" * 80
LABEL_WIDTH = 19


def render_text(report: PageReport, width: int = 84) -> str:
    width = max(60, width)
    lines: list[str] = []

    lines.append(HEADER_RULE)
    lines.append("ОТЧЁТ О СТРАНИЦЕ")
    lines.append(HEADER_RULE)
    lines.extend(_field("Раздел", report.classification.section, width))
    lines.extend(_field("Тип раздела (код)", report.classification.type.value, width))
    lines.extend(_field("Уверенность", f"{report.classification.confidence:.2f}", width))
    lines.extend(_field("Адрес", report.url, width))
    if report.meta.title:
        lines.extend(_field("Заголовок (title)", report.meta.title, width))
    if report.meta.description:
        lines.extend(_field("Описание", truncate(report.meta.description, 600), width))
    if report.meta.site_name:
        lines.extend(_field("Сайт", report.meta.site_name, width))
    if report.meta.lang:
        lines.extend(_field("Язык страницы", report.meta.lang, width))
    lines.extend(_field("Загружено", _format_datetime(report), width))
    lines.append(_http_line(report))
    lines.append(HEADER_RULE)
    lines.append("")

    if not report.blocks:
        lines.append("(полезная информация не найдена)")
        lines.append("")
    else:
        current_group: str | None = None
        for block in report.blocks:
            group = block.group or "Прочее"
            if group != current_group:
                if current_group is not None:
                    lines.append("")
                lines.append(group.upper())
                lines.append(GROUP_RULE)
                current_group = group
            lines.extend(_render_block(block, width, lines))

    if report.warnings:
        lines.append("")
        lines.append("ПРЕДУПРЕЖДЕНИЯ")
        lines.append(GROUP_RULE)
        for warning in report.warnings:
            lines.extend(_wrap_bullet(warning, width))

    lines.append("")
    lines.append(HEADER_RULE)
    stats = report.stats
    lines.append(
        "Всего блоков: {final} · Отброшено узлов (шум и служебные элементы): {removed} "
        "· Дубликатов: {deduped}".format(
            final=stats.blocks_final,
            removed=stats.boilerplate_removed,
            deduped=stats.blocks_deduped,
        )
    )
    lines.append(f"Отчёт создан universal-parser {VERSION} · схема {report.schema_version}")
    lines.append(HEADER_RULE)

    return "\n".join(lines) + "\n"


def _render_block(block: ContentBlock, width: int, current: list[str]) -> list[str]:
    text = normalize_ws(block.text)
    if block.kind == BlockKind.HEADING:
        wrapped = textwrap.wrap(text, width=width, break_long_words=False) or [text]
        result: list[str] = []
        if current and current[-1] not in {"", GROUP_RULE}:
            result.append("")
        result.extend(wrapped)
        result.extend(_link_lines(block, width))
        return result

    if block.kind == BlockKind.PARAGRAPH:
        wrapped = textwrap.wrap(text, width=width, break_long_words=False) or [text]
        result = []
        if current and current[-1] not in {"", GROUP_RULE}:
            result.append("")
        result.extend(wrapped)
        result.extend(_link_lines(block, width))
        return result

    if block.kind == BlockKind.LIST_ITEM:
        wrapped = textwrap.wrap(text, width=width - 2, break_long_words=False) or [text]
        result = [
            ("• " if index == 0 else "  ") + line for index, line in enumerate(wrapped)
        ]
        result.extend(_link_lines(block, width))
        return result

    if block.kind == BlockKind.QUOTE:
        wrapped = textwrap.wrap(text, width=width - 2, break_long_words=False) or [text]
        result = []
        if current and current[-1] not in {"", GROUP_RULE}:
            result.append("")
        result.extend("> " + line for line in wrapped)
        return result

    if block.kind == BlockKind.KEY_VALUE:
        key = block.payload.key
        value = block.payload.value
        if not key or not value:
            key, _, value = text.partition(":")
            key = key.strip()
            value = value.strip() or text
        return _field(key, value, width)

    if block.kind == BlockKind.PRICE:
        role = block.payload.price_role.value if block.payload.price_role else "current"
        return _field(price_label(role), text, width)

    if block.kind == BlockKind.CONTACT:
        label = {
            ContactType.PHONE: "Телефон",
            ContactType.EMAIL: "E-mail",
            ContactType.ADDRESS: "Адрес",
            ContactType.SOCIAL: "Ссылка",
        }.get(block.payload.contact_type, "Контакт")
        return _field(label, text, width)

    if block.kind == BlockKind.TABLE:
        rows = block.payload.table_rows or []
        result = []
        for row in rows:
            cells = [normalize_ws(cell) for cell in row]
            if len(cells) >= 2 and cells[0]:
                result.extend(_field(cells[0], " ".join(cells[1:]), width))
            elif cells:
                result.extend(_field("", " | ".join(cells), width))
        return result

    if block.kind == BlockKind.CONTROL:
        return _field("Кнопка", text, width)

    return textwrap.wrap(text, width=width, break_long_words=False) or [text]


def _field(label: str, value: str, width: int) -> list[str]:
    value = normalize_ws(value)
    prefix = f"{(label + ':') if label else '':<{LABEL_WIDTH}}"
    available = max(20, width - LABEL_WIDTH)
    wrapped = textwrap.wrap(value, width=available, break_long_words=False) or [""]
    result = [prefix + wrapped[0]]
    indent = " " * LABEL_WIDTH
    result.extend(indent + line for line in wrapped[1:])
    return result


def _link_lines(block: ContentBlock, width: int) -> list[str]:
    url = block.payload.url
    if url and normalize_ws(block.text) != url:
        return _field("Ссылка", url, width)
    return []


def _wrap_bullet(text: str, width: int) -> list[str]:
    wrapped = textwrap.wrap(normalize_ws(text), width=width - 2, break_long_words=False) or [""]
    return [("• " if index == 0 else "  ") + line for index, line in enumerate(wrapped)]


def _format_datetime(report: PageReport) -> str:
    value = report.fetched_at
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _http_line(report: PageReport) -> str:
    fetch = report.fetch
    content_type = (fetch.content_type or "text/html").split(";")[0].strip()
    size = f"{fetch.size_bytes / 1024:.1f} КБ" if fetch.size_bytes else "—"
    elapsed = f"{fetch.elapsed_ms} мс" if fetch.elapsed_ms is not None else "—"
    return (
        f"{'HTTP:':<{LABEL_WIDTH}}"
        f"{fetch.status} · {content_type} · {size} · {elapsed} · {fetch.renderer}"
    )
