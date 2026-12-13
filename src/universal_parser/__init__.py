"""Universal web page parser.

Public API::

    from universal_parser import parse_url, parse_html

    report = parse_url("https://example.com/page")
    print(report.classification.section)
    print(report.to_text())
"""

from __future__ import annotations

__version__ = "0.1.0"

from .model.page import PageReport
from .pipeline import ParseDebug, parse_html, parse_url

__all__ = [
    "__version__",
    "PageReport",
    "ParseDebug",
    "parse_html",
    "parse_url",
]
