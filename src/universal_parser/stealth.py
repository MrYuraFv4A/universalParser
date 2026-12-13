"""Browser-fingerprint helpers: realistic headers, profiles, challenge detection.

Sites rarely block a parser because of one header. They combine signals:

* TLS/JA3-JA4 and HTTP/2 fingerprint (httpx does not look like Chrome);
* User-Agent plus the matching ``sec-ch-ua`` / ``Sec-Fetch-*`` header set;
* ``navigator.webdriver`` and other CDP traces in a headless browser;
* missing cookies/localStorage left behind by a JavaScript challenge.

This module provides the pure, testable parts; transports apply them in
``fetch/client.py`` (curl_cffi TLS impersonation) and ``fetch/renderer.py``
(Playwright stealth).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

DEFAULT_LOCALE = "ru-RU"
DEFAULT_ACCEPT_LANGUAGE = "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"
DEFAULT_TIMEZONE = "Europe/Moscow"

# A current desktop Chrome UA. Kept in sync with the sec-ch-ua builder below so
# the client hints do not contradict the User-Agent.
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_ACCEPT_DOCUMENT = (
    "text/html,application/xhtml+xml,application/xml;q=0.9,"
    "image/avif,image/webp,image/apng,*/*;q=0.8,"
    "application/signed-exchange;v=b3;q=0.7"
)


@dataclass(frozen=True)
class BrowserProfile:
    """A coherent set of fingerprint values for one browser family."""

    name: str
    user_agent: str
    impersonate: str
    accept_language: str = DEFAULT_ACCEPT_LANGUAGE
    platform: str = "Windows"
    mobile: bool = False
    # Chrome/Edge send User-Agent Client Hints; Firefox and Safari do not.
    client_hints: bool = True
    extra: dict[str, str] = field(default_factory=dict)


PROFILES: dict[str, BrowserProfile] = {
    "chrome": BrowserProfile(
        name="chrome",
        user_agent=DEFAULT_USER_AGENT,
        impersonate="chrome",
    ),
    "edge": BrowserProfile(
        name="edge",
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
        ),
        impersonate="edge101",
        client_hints=True,
    ),
    "firefox": BrowserProfile(
        name="firefox",
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) "
            "Gecko/20100101 Firefox/133.0"
        ),
        impersonate="firefox133",
        client_hints=False,
        extra={"Sec-GPC": "1"},
    ),
    "safari": BrowserProfile(
        name="safari",
        user_agent=(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15"
        ),
        impersonate="safari",
        platform="macOS",
        client_hints=False,
    ),
}


def resolve_profile(name: str | None) -> BrowserProfile:
    """Return a known profile, defaulting to Chrome."""
    if not name:
        return PROFILES["chrome"]
    key = name.strip().lower()
    return PROFILES.get(key, PROFILES["chrome"])


def _chrome_version(user_agent: str) -> str | None:
    match = re.search(r"(?:Chrome|Chromium|Edg)/(\d+)", user_agent)
    return match.group(1) if match else None


def client_hint_headers(user_agent: str, *, platform: str = "Windows") -> dict[str, str]:
    """Build ``sec-ch-ua*`` headers that match the Chrome major version in UA."""
    version = _chrome_version(user_agent)
    if version is None:
        return {}
    brand = "Microsoft Edge"
    if "Edg/" not in user_agent:
        brand = "Google Chrome"
    return {
        "sec-ch-ua": (
            f'"{brand}";v="{version}", "Chromium";v="{version}", '
            '"Not_A Brand";v="24"'
        ),
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": f'"{platform}"',
    }


def build_headers(
    user_agent: str,
    *,
    accept_language: str = DEFAULT_ACCEPT_LANGUAGE,
    referer: str | None = None,
    client_hints: bool = True,
    platform: str = "Windows",
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """Return a header set a real browser would send for a document request.

    ``Accept-Encoding`` is intentionally omitted: httpx/curl_cffi add exactly
    the encodings they are able to decode, and forcing ``br``/``zstd`` without
    the decoder returns raw compressed bytes.
    """
    headers: dict[str, str] = {
        "User-Agent": user_agent,
        "Accept": _ACCEPT_DOCUMENT,
        "Accept-Language": accept_language,
        "Cache-Control": "max-age=0",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none" if not referer else "same-origin",
        "Sec-Fetch-User": "?1",
        "Priority": "u=0, i",
    }
    if referer:
        headers["Referer"] = referer
    if client_hints:
        headers.update(client_hint_headers(user_agent, platform=platform))
    if extra:
        headers.update({str(k): str(v) for k, v in extra.items()})
    return headers


# --- Challenge / WAF detection -------------------------------------------------

# Provider name -> lowercase markers that appear in the interstitial page.
_CHALLENGE_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "cloudflare",
        (
            "__cf_chl",
            "cf_chl_opt",
            "/cdn-cgi/challenge-platform",
            "just a moment...",
            "just a moment",
            "checking your browser",
            "enable javascript and cookies to continue",
            "cf-browser-verification",
        ),
    ),
    (
        "ddos-guard",
        ("ddos-guard", "ddos guard", "please wait... | ddos-guard"),
    ),
    ("qrator", ("qrator", "qr_verify")),
    ("variti", ("variti", "_variti")),
    ("datadome", ("datadome", "geo.captcha-delivery.com", "captcha-delivery.com")),
    ("perimeterx", ("_pxcaptcha", "px-captcha", "perimeterx", "_px3")),
    ("akamai", ("akamai bot manager", "reference #18.", "reference&#32;#18.")),
    ("sucuri", ("sucuri website firewall",)),
    ("imperva", ("incapsula incident id", "_incapsula_resource")),
    (
        # Avito's firewall interstitial. It is either a short "checking your
        # browser" page (which can resolve on its own after a few seconds) or a
        # captcha/IP block page that needs a human.
        "avito-firewall",
        (
            "доступ ограничен: проблема с ip",
            "страница не загрузилась из-за проблем с ip",
            "нужна небольшая проверка браузера",
            "что не так с ip-адресом",
            "если и это не сработает, напишите в поддержку",
            "поставьте галочку и нажмите «продолжить»",
        ),
    ),
    (
        "captcha",
        ("g-recaptcha", "hcaptcha.com", "cf-turnstile", "recaptcha/api.js"),
    ),
)

# Status codes that usually mean "we think you are a bot".
# 439 is a non-standard code used by Avito's firewall.
_BLOCKED_STATUSES = {401, 403, 429, 439, 503}

_BLOCK_TEXT_MARKERS = (
    "access denied",
    "request blocked",
    "you have been blocked",
    "you don't have permission to access",
    "attention required",
    "403 forbidden",
    "too many requests",
)

_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_RE = re.compile(r"<(script|style|noscript)\b[^>]*>.*?</\1>", re.S | re.I)


def visible_text_length(html: str) -> int:
    """Rough visible-text size, used to tell a challenge shell from a real page."""
    if not html:
        return 0
    stripped = _SCRIPT_RE.sub(" ", html)
    stripped = _TAG_RE.sub(" ", stripped)
    return len(" ".join(stripped.split()))


def detect_challenge(status: int | None, html: str) -> str | None:
    """Return the anti-bot provider name, or ``None`` for a normal response.

    Captcha markers alone are not enough: many normal login pages embed
    reCAPTCHA. They only count when the document is a small interstitial.
    """
    if not html:
        return "empty-response" if status in _BLOCKED_STATUSES else None

    lowered = html[:300_000].lower()
    visible = visible_text_length(lowered)

    for name, markers in _CHALLENGE_MARKERS:
        if not any(marker in lowered for marker in markers):
            continue
        if name == "captcha" and visible > 3000:
            # A real page that merely embeds a captcha widget.
            continue
        return name

    if status in _BLOCKED_STATUSES:
        if any(marker in lowered for marker in _BLOCK_TEXT_MARKERS):
            return "waf"
        # Only a small shell is a block page; a long 403 document is a real
        # response (e.g. "authorization required"), not an interstitial.
        if visible < 1500:
            return f"http-{status}"
    return None


# --- Playwright stealth --------------------------------------------------------

BROWSER_LAUNCH_ARGS: tuple[str, ...] = (
    "--disable-blink-features=AutomationControlled",
    "--disable-features=IsolateOrigins,site-per-process,AutomationControlled",
    "--disable-infobars",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-dev-shm-usage",
    "--lang=ru-RU",
)

# Removes the obvious CDP/headless traces sites check in JavaScript.
STEALTH_INIT_SCRIPT = """
(() => {
  const defineGetter = (obj, prop, value) => {
    try {
      Object.defineProperty(obj, prop, { get: () => value, configurable: true });
    } catch (e) {}
  };
  defineGetter(Navigator.prototype, 'webdriver', undefined);
  defineGetter(Navigator.prototype, 'languages', ['ru-RU', 'ru', 'en-US', 'en']);
  defineGetter(Navigator.prototype, 'hardwareConcurrency', 8);
  defineGetter(Navigator.prototype, 'deviceMemory', 8);
  defineGetter(Navigator.prototype, 'platform', 'Win32');
  defineGetter(Navigator.prototype, 'vendor', 'Google Inc.');
  if (!window.chrome) {
    window.chrome = { runtime: {}, loadTimes: () => {}, csi: () => {} };
  }
  const originalQuery = window.navigator.permissions && window.navigator.permissions.query;
  if (originalQuery) {
    window.navigator.permissions.query = (parameters) =>
      parameters && parameters.name === 'notifications'
        ? Promise.resolve({ state: Notification.permission })
        : originalQuery(parameters);
  }
  try {
    Object.defineProperty(navigator, 'plugins', {
      get: () => [
        { name: 'Chrome PDF Plugin' },
        { name: 'Chrome PDF Viewer' },
        { name: 'Native Client' },
      ],
      configurable: true,
    });
  } catch (e) {}
  try {
    Object.defineProperty(navigator, 'mimeTypes', { get: () => [1, 2], configurable: true });
  } catch (e) {}
})();
"""
