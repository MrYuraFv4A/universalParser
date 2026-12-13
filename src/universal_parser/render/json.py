from __future__ import annotations

from ..model.page import PageReport


def render_json(report: PageReport, indent: int = 2) -> str:
    return report.model_dump_json(indent=indent)
