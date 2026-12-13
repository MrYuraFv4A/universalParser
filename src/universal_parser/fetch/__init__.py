from __future__ import annotations

from .client import FetchResult, fetch_http, fetch_page
from .encoding import decode_html

__all__ = ["FetchResult", "decode_html", "fetch_http", "fetch_page"]
