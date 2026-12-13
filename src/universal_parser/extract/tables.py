from __future__ import annotations

from ..utils.text import clean_text, link_density


def table_to_rows(table) -> list[list[str]] | None:
    rows: list[list[str]] = []
    for tr in table.xpath(".//tr"):
        cells = tr.xpath("./th|./td")
        if not cells:
            continue
        row = [clean_text(cell.text_content()) for cell in cells]
        if not any(row):
            continue
        rows.append(row)
    if len(rows) < 2:
        return None
    if max(len(row) for row in rows) < 2:
        return None
    if len(rows) > 200:
        rows = rows[:200]
    total_text = sum(len(cell) for row in rows for cell in row)
    if total_text < 20:
        return None
    if link_density(table) > 0.5:
        return None
    # A single huge cell per row is usually layout, not a specification table.
    if all(len(row) == 1 for row in rows):
        return None
    return rows
