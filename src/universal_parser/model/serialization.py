from __future__ import annotations

import json
from pathlib import Path

from .page import PageReport


def save_report(report: PageReport, path: str | Path, indent: int = 2) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(report.to_json(indent=indent), encoding="utf-8")
    return target


def load_report(path: str | Path) -> PageReport:
    return PageReport.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))


def json_schema() -> dict:
    return PageReport.model_json_schema()
