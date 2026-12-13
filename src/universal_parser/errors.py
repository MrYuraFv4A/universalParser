from __future__ import annotations


class ParserError(Exception):
    """Base class for all parser errors."""


class FetchError(ParserError):
    def __init__(self, message: str, *, url: str | None = None, status: int | None = None):
        super().__init__(message)
        self.url = url
        self.status = status


class RobotsDenied(FetchError):
    """robots.txt disallows fetching this URL."""


class BrowserRenderError(FetchError):
    """Playwright is unavailable or failed."""


class EmptyDocumentError(ParserError):
    """The fetched document does not contain usable HTML."""
