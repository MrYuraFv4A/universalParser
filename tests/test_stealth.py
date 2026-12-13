from __future__ import annotations

from universal_parser.config import FetchConfig, load_config
from universal_parser.fetch import client as client_mod
from universal_parser.fetch.renderer import _context_options
from universal_parser.stealth import (
    DEFAULT_USER_AGENT,
    build_headers,
    client_hint_headers,
    detect_challenge,
    resolve_profile,
    visible_text_length,
)

CLOUDFLARE_SHELL = """
<!DOCTYPE html><html><head><title>Just a moment...</title></head>
<body><div id="cf-chl-widget"></div><script>
window._cf_chl_opt = {cvId: '3', cZone: 'example.com'};
</script><noscript>Enable JavaScript and cookies to continue</noscript></body></html>
"""

AVITO_FIREWALL = """
<!DOCTYPE html><html><head><title>Доступ ограничен: проблема с IP</title></head>
<body>
  <div class="firewall__container">
    <h1 class="firewall__title">Нужна небольшая проверка браузера</h1>
    <ul class="firewall__list">
      <li>Отключить AdBlock или другие блокировщики рекламы, если они есть</li>
      <li>Перезагрузить роутер</li>
    </ul>
    <p>Если и это не сработает, напишите в поддержку. В обращении укажите
    город, интернет-провайдера и IP-адрес — узнать его можно на сайте.</p>
    <form class="js-firewall-form"></form>
  </div>
</body></html>
"""


def test_default_config_looks_like_a_browser():
    config = load_config()
    ua = config.fetch.user_agent
    assert ua == DEFAULT_USER_AGENT
    assert ua.startswith("Mozilla/5.0")
    assert "Chrome/" in ua
    assert "UniversalParser" not in ua
    assert config.fetch.browser_headers is True
    assert config.fetch.impersonate == "chrome"


def test_browser_headers_include_client_hints_and_fetch_metadata():
    headers = build_headers(DEFAULT_USER_AGENT)
    assert headers["User-Agent"] == DEFAULT_USER_AGENT
    assert headers["Sec-Fetch-Dest"] == "document"
    assert headers["Sec-Fetch-Mode"] == "navigate"
    assert headers["Sec-Fetch-Site"] == "none"
    assert headers["Upgrade-Insecure-Requests"] == "1"
    assert headers["Accept-Language"].startswith("ru-RU")
    version = DEFAULT_USER_AGENT.split("Chrome/")[1].split(".")[0]
    assert f'v="{version}"' in headers["sec-ch-ua"]
    assert headers["sec-ch-ua-platform"] == '"Windows"'
    # Never force an encoding the transport may not be able to decode.
    assert "Accept-Encoding" not in headers


def test_firefox_profile_omits_client_hints():
    profile = resolve_profile("firefox")
    headers = build_headers(
        profile.user_agent,
        client_hints=profile.client_hints,
        platform=profile.platform,
    )
    assert "sec-ch-ua" not in headers
    assert headers["Sec-Fetch-Mode"] == "navigate"


def test_custom_user_agent_keeps_client_hint_version_in_sync():
    ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
    hints = client_hint_headers(ua)
    assert 'v="124"' in hints["sec-ch-ua"]


def test_referer_changes_fetch_site_and_is_sent():
    headers = build_headers(DEFAULT_USER_AGENT, referer="https://example.com/page")
    assert headers["Referer"] == "https://example.com/page"
    assert headers["Sec-Fetch-Site"] == "same-origin"


def test_detects_cloudflare_interstitial():
    assert detect_challenge(403, CLOUDFLARE_SHELL) == "cloudflare"
    assert detect_challenge(200, CLOUDFLARE_SHELL) == "cloudflare"


def test_detects_avito_firewall_interstitial():
    assert detect_challenge(200, AVITO_FIREWALL) == "avito-firewall"
    assert detect_challenge(429, AVITO_FIREWALL) == "avito-firewall"


def test_detects_plain_waf_block_and_rate_limit():
    assert detect_challenge(403, "<h1>Access Denied</h1>") == "waf"
    assert detect_challenge(429, "<h1>429</h1>") == "http-429"
    assert detect_challenge(439, "<h1>439</h1>") == "http-439"


def test_long_page_with_recaptcha_is_not_a_challenge():
    body = "<p>" + ("Полезный текст статьи. " * 400) + "</p>"
    html = f"<html><body>{body}<script src='https://www.google.com/recaptcha/api.js'></script></body></html>"
    assert visible_text_length(html) > 3000
    assert detect_challenge(200, html) is None


def test_normal_page_is_not_a_challenge():
    html = "<html><body><h1>Hello</h1><p>Useful content here.</p></body></html>"
    assert detect_challenge(200, html) is None


def test_blank_impersonate_disables_curl_cffi():
    config = FetchConfig(impersonate="   ")
    assert config.impersonate is None


def test_context_options_are_consistent():
    config = load_config()
    options = _context_options(config)
    assert options["user_agent"] == config.fetch.user_agent
    assert options["viewport"] == {"width": 1366, "height": 768}
    assert options["timezone_id"] == config.fetch.timezone
    assert options["locale"] == config.fetch.locale
    assert options["extra_http_headers"]["sec-ch-ua"].startswith('"Google Chrome"')
    assert "Sec-Fetch-Dest" not in options["extra_http_headers"]
    assert "Accept" not in options["extra_http_headers"]


def test_firefox_browser_mode_disables_chrome_client_hints():
    from universal_parser.fetch.renderer import _launch_args

    args = _launch_args(load_config(), resolve_profile("firefox"))
    assert any("UserAgentClientHint" in arg for arg in args)

    chrome_args = _launch_args(load_config(), resolve_profile("chrome"))
    assert not any("UserAgentClientHint" in arg for arg in chrome_args)
    assert any("AutomationControlled" in arg for arg in chrome_args)


def test_curl_cffi_path_is_used_when_available(monkeypatch):
    import sys
    import types

    calls: dict = {}

    class FakeResponse:
        status_code = 200
        url = "https://example.com"
        content = b"<html><body>ok</body></html>"
        headers = {"content-type": "text/html"}

    class FakeSession:
        def __init__(self, impersonate=None):
            calls["impersonate"] = impersonate

        def get(self, url, **kwargs):
            calls["url"] = url
            calls["kwargs"] = kwargs
            return FakeResponse()

        def close(self):
            calls["closed"] = True

    fake_requests = types.ModuleType("curl_cffi.requests")
    fake_requests.Session = FakeSession
    fake_module = types.ModuleType("curl_cffi")
    fake_module.requests = fake_requests
    monkeypatch.setitem(sys.modules, "curl_cffi", fake_module)
    monkeypatch.setitem(sys.modules, "curl_cffi.requests", fake_requests)

    config = load_config()
    config.fetch.respect_robots = False
    result = client_mod.fetch_http("https://example.com", config)

    assert result.status == 200
    assert result.challenge is None
    assert calls["impersonate"] == "chrome"
    assert calls["url"] == "https://example.com"
    assert calls["kwargs"]["allow_redirects"] is True
    assert calls["kwargs"]["verify"] is True
    assert calls["kwargs"]["headers"]["Sec-Fetch-Mode"] == "navigate"
    assert calls["closed"] is True


def test_auto_mode_escalates_to_browser_on_challenge(monkeypatch):
    config = load_config()
    config.fetch.respect_robots = False
    config.fetch.impersonate = None

    http_result = client_mod.FetchResult(
        requested_url="https://example.com",
        final_url="https://example.com",
        status=403,
        content=b"blocked",
        html=CLOUDFLARE_SHELL,
        challenge="cloudflare",
    )
    browser_result = client_mod.FetchResult(
        requested_url="https://example.com",
        final_url="https://example.com",
        status=200,
        content=b"<html>ok</html>",
        html="<html>ok</html>",
        renderer="browser",
    )

    monkeypatch.setattr(client_mod, "_fetch_httpx", lambda url, cfg: http_result)
    monkeypatch.setattr(
        "universal_parser.fetch.renderer.fetch_browser",
        lambda url, cfg: browser_result,
    )

    result = client_mod.fetch_page("https://example.com", config)
    assert result.renderer == "browser"
    assert any("escalated to browser" in warning for warning in result.warnings)
