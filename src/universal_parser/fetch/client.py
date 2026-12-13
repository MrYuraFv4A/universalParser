from __future__ import annotations

import time
from dataclasses import dataclass, field
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

from ..config import Config
from ..errors import FetchError, RobotsDenied
from ..stealth import build_headers, detect_challenge, resolve_profile
from .encoding import decode_html

_ROBOTS_CACHE: dict[tuple[str, str], RobotFileParser] = {}

try:  # HTTP/2 makes the httpx fallback closer to a browser; optional.
    import h2 as _h2  # noqa: F401

    _HTTP2_AVAILABLE = True
except ImportError:  # pragma: no cover - depends on optional dependency
    _HTTP2_AVAILABLE = False

# Status codes worth retrying: rate limits and transient gateway errors.
_RETRY_STATUSES = {429, 500, 502, 503, 504}
# Status codes that usually mean "we think you are a bot" (browser may help).
_ESCALATE_STATUSES = {401, 403, 429, 503}
_MAX_RETRY_WAIT_S = 20.0


@dataclass
class FetchResult:
    requested_url: str
    final_url: str
    status: int
    content: bytes
    html: str
    content_type: str | None = None
    elapsed_ms: int = 0
    renderer: str = "http"
    warnings: list[str] = field(default_factory=list)
    # Name of a detected WAF/anti-bot interstitial ("cloudflare", ...), if any.
    challenge: str | None = None

    @property
    def size_bytes(self) -> int:
        return len(self.content)


def _request_headers(config: Config) -> dict[str, str]:
    """Headers for a top-level document navigation."""
    if not config.fetch.browser_headers:
        return {
            "User-Agent": config.fetch.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": config.fetch.accept_language,
        }
    profile = resolve_profile(config.fetch.impersonate)
    return build_headers(
        config.fetch.user_agent,
        accept_language=config.fetch.accept_language,
        referer=config.fetch.referer,
        client_hints=profile.client_hints,
        platform=profile.platform,
        extra=profile.extra,
    )


def _robots_allowed(client: httpx.Client, url: str, config: Config) -> bool:
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if host.startswith("localhost") or host.startswith("127.0.0.1") or host.startswith("[::1]"):
        return True
    key = (host, config.fetch.user_agent)
    parser = _ROBOTS_CACHE.get(key)
    if parser is None:
        parser = RobotFileParser()
        robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
        try:
            response = client.get(robots_url, timeout=5.0)
            if response.status_code in (401, 403):
                parser.disallow_all = True
            elif response.status_code >= 400:
                parser.allow_all = True
            else:
                parser.parse(response.text.splitlines())
        except httpx.HTTPError:
            parser.allow_all = True
        _ROBOTS_CACHE[key] = parser
    return parser.can_fetch(config.fetch.user_agent, url)


def _truncate(content: bytes, limit: int) -> tuple[bytes, bool]:
    if len(content) <= limit:
        return content, False
    return content[:limit], True


def _retry_after_seconds(response: object) -> float | None:
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    raw = headers.get("retry-after")
    if not raw:
        return None
    try:
        return min(float(raw), _MAX_RETRY_WAIT_S)
    except (TypeError, ValueError):
        return None


def _build_result(
    *,
    url: str,
    final_url: str,
    status: int,
    content: bytes,
    content_type: str | None,
    elapsed_ms: int,
    truncated: bool,
    config: Config,
    renderer: str = "http",
) -> FetchResult:
    html = decode_html(content, content_type)
    warnings: list[str] = []
    if truncated:
        warnings.append(f"document truncated to {config.fetch.max_bytes} bytes")
    challenge = detect_challenge(status, html)
    if challenge:
        warnings.append(f"anti-bot challenge detected: {challenge}")
    return FetchResult(
        requested_url=url,
        final_url=final_url,
        status=status,
        content=content,
        html=html,
        content_type=content_type,
        elapsed_ms=elapsed_ms,
        renderer=renderer,
        warnings=warnings,
        challenge=challenge,
    )


def fetch_http(url: str, config: Config) -> FetchResult:
    """Fetch a page over HTTP with a browser-like fingerprint.

    Uses curl_cffi (when installed and ``fetch.impersonate`` is set) to match
    Chrome's TLS/HTTP2 fingerprint, then falls back to httpx.
    """
    if config.fetch.respect_robots:
        _assert_robots(url, config)

    if config.fetch.impersonate and _curl_cffi_available():
        try:
            return _fetch_curl_cffi(url, config)
        except Exception as exc:
            result = _fetch_httpx(url, config)
            result.warnings.append(
                f"curl_cffi impersonation failed ({type(exc).__name__}); used httpx"
            )
            return result
    return _fetch_httpx(url, config)


def _curl_cffi_available() -> bool:
    try:
        import curl_cffi  # noqa: F401
    except ImportError:
        return False
    return True


def _fetch_curl_cffi(url: str, config: Config) -> FetchResult:
    """Fetch with curl_cffi, raising on failure so the caller can fall back."""
    from curl_cffi import requests as cffi_requests

    headers = _request_headers(config)
    session = None
    try:
        try:
            session = cffi_requests.Session(impersonate=config.fetch.impersonate)
        except Exception:
            # Unknown target for this curl_cffi build: use its default Chrome.
            session = cffi_requests.Session(impersonate="chrome")

        last_error: Exception | None = None
        for attempt in range(max(config.fetch.retries, 0) + 1):
            started = time.perf_counter()
            try:
                response = session.get(
                    url,
                    headers=headers,
                    timeout=config.fetch.timeout_s,
                    allow_redirects=True,
                    verify=config.fetch.verify_tls,
                )
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                content, truncated = _truncate(bytes(response.content), config.fetch.max_bytes)
                if (
                    response.status_code in _RETRY_STATUSES
                    and attempt < config.fetch.retries
                ):
                    wait = _retry_after_seconds(response)
                    time.sleep(wait if wait is not None else 0.4 * (2**attempt))
                    continue
                return _build_result(
                    url=url,
                    final_url=str(response.url),
                    status=response.status_code,
                    content=content,
                    content_type=response.headers.get("content-type"),
                    elapsed_ms=elapsed_ms,
                    truncated=truncated,
                    config=config,
                )
            except Exception as exc:  # curl_cffi error hierarchy varies by version
                last_error = exc
                if attempt < config.fetch.retries:
                    time.sleep(0.4 * (2**attempt))
                    continue
                break
        assert last_error is not None
        raise last_error
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass


def _fetch_httpx(url: str, config: Config) -> FetchResult:
    timeout = httpx.Timeout(config.fetch.timeout_s)
    headers = _request_headers(config)
    last_error: Exception | None = None

    with httpx.Client(
        follow_redirects=True,
        timeout=timeout,
        headers=headers,
        verify=config.fetch.verify_tls,
        http2=_HTTP2_AVAILABLE,
    ) as client:
        for attempt in range(max(config.fetch.retries, 0) + 1):
            started = time.perf_counter()
            try:
                with client.stream("GET", url) as response:
                    chunks: list[bytes] = []
                    total = 0
                    truncated = False
                    for chunk in response.iter_bytes():
                        if not chunk:
                            continue
                        remaining = config.fetch.max_bytes - total
                        if remaining <= 0:
                            truncated = True
                            break
                        if len(chunk) > remaining:
                            chunks.append(chunk[:remaining])
                            total += remaining
                            truncated = True
                            break
                        chunks.append(chunk)
                        total += len(chunk)

                    content = b"".join(chunks)
                    elapsed_ms = int((time.perf_counter() - started) * 1000)
                    content_type = response.headers.get("content-type")

                    if (
                        response.status_code in _RETRY_STATUSES
                        and attempt < config.fetch.retries
                    ):
                        wait = _retry_after_seconds(response)
                        time.sleep(wait if wait is not None else 0.4 * (2**attempt))
                        continue

                    return _build_result(
                        url=url,
                        final_url=str(response.url),
                        status=response.status_code,
                        content=content,
                        content_type=content_type,
                        elapsed_ms=elapsed_ms,
                        truncated=truncated,
                        config=config,
                    )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = exc
                if attempt < config.fetch.retries:
                    time.sleep(0.4 * (2**attempt))
                    continue
                break

    raise FetchError(
        f"failed to fetch {url}: {last_error}", url=url
    ) from last_error


def fetch_page(url: str, config: Config, mode: str | None = None) -> FetchResult:
    """Fetch a page, optionally falling back to a headless browser."""
    selected = (mode or config.fetch.render or "auto").strip().lower()
    if selected not in {"auto", "http", "browser"}:
        raise ValueError(f"unknown render mode: {selected}")
    if selected == "browser":
        if config.fetch.respect_robots:
            _assert_robots(url, config)
        from .renderer import fetch_browser

        return fetch_browser(url, config)

    result = fetch_http(url, config)
    if selected == "http":
        return result

    # auto: escalate to the browser for JS challenges, blocked responses and
    # empty SPA shells — but not for a normal short static page.
    text_len = visible_text_length(result.html)
    needs_browser = (
        result.challenge is not None
        or result.status in _ESCALATE_STATUSES
        or text_len < 50
        or (text_len < 300 and _looks_like_spa(result.html))
    )
    if needs_browser:
        try:
            from .renderer import fetch_browser

            browser_result = fetch_browser(url, config)
            if result.challenge:
                browser_result.warnings.append(
                    f"escalated to browser after {result.challenge} challenge"
                )
            return browser_result
        except Exception as exc:  # pragma: no cover - depends on optional dependency
            result.warnings.append(f"browser fallback unavailable: {exc}")
    return result


def _assert_robots(url: str, config: Config) -> None:
    with httpx.Client(
        follow_redirects=True,
        timeout=httpx.Timeout(config.fetch.timeout_s),
        headers=_request_headers(config),
        verify=config.fetch.verify_tls,
    ) as client:
        if not _robots_allowed(client, url, config):
            raise RobotsDenied(f"robots.txt disallows {url}", url=url)


def _looks_like_spa(html: str) -> bool:
    lowered = html.lower()
    markers = (
        'id="root"',
        "id='root'",
        'id="app"',
        "id='app'",
        "__next_data__",
        "data-reactroot",
        "ng-app",
        'id="__nuxt"',
        "window.__initial_state__",
    )
    return any(marker in lowered for marker in markers)


def visible_text_length(html: str) -> int:
    if not html:
        return 0
    try:
        from lxml import html as lxml_html

        tree = lxml_html.document_fromstring(html)
        for bad in tree.xpath("//script|//style|//noscript"):
            bad.drop_tree()
        return len(" ".join(tree.text_content().split()))
    except Exception:
        return len(html)
