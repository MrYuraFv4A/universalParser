from __future__ import annotations

import json
import threading
from decimal import Decimal
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from typer.testing import CliRunner

from universal_parser import parse_html
from universal_parser.cli import app
from universal_parser.config import load_config
from universal_parser.fetch.encoding import decode_html
from universal_parser.model.page import PageReport
from universal_parser.utils.money import extract_prices, format_price, parse_amount

FIXTURES = Path(__file__).parent / "fixtures"
PRODUCT_URL = "https://shop.example.com/catalog/noutbuk-acme-x1"


def _parse(name: str, url: str) -> PageReport:
    html = (FIXTURES / name).read_text(encoding="utf-8")
    return parse_html(html, url)


def _texts(report: PageReport) -> list[str]:
    return [block.text for block in report.blocks]


def test_product_page():
    report = _parse("product.html", PRODUCT_URL)
    assert report.classification.type.value == "product"
    assert report.classification.section == "Карточка товара"
    assert report.meta.title and "Acme X1" in report.meta.title
    assert report.meta.h1 == "Ноутбук Acme X1"

    texts = _texts(report)
    assert "Ноутбук Acme X1" in texts
    assert any("74 990" in text for text in texts)
    assert any("89 990" in text for text in texts)
    assert any("16,7" in text for text in texts)
    assert any("Intel Core i7" in cell for block in report.blocks for row in (block.payload.table_rows or []) for cell in row)
    assert any("В наличии" in text for text in texts)
    assert any("Картой онлайн" in text for text in texts)

    assert len(report.prices) >= 3
    assert any(price.amount == Decimal("74990") for price in report.prices)
    assert any(price.kind.value == "old" for price in report.prices)
    assert any(price.kind.value == "discount" for price in report.prices)
    assert {contact.type.value for contact in report.contacts} == {"phone", "email"}

    joined = "\n".join(texts)
    assert "Войти" not in joined
    assert "Каталог" not in joined
    assert "©" not in joined
    assert "Мы используем cookie" not in joined
    assert "Политика конфиденциальности" not in joined


def test_avito_firewall_page_is_not_reported_as_content():
    html = """
    <html><head><title>Доступ ограничен: проблема с IP</title></head><body>
      <div class="firewall__container">
        <h1 class="firewall__title">Нужна небольшая проверка браузера</h1>
        <p>Если и это не сработает, напишите в поддержку. В обращении укажите
        город, интернет-провайдера и IP-адрес — узнать его можно на сайте.</p>
      </div>
    </body></html>
    """
    report = parse_html(html, "https://www.avito.ru/", status=429)
    text = report.to_text(width=100)
    assert report.classification.type.value == "error"
    assert report.blocks == []
    assert "напишите в поддержку" not in text
    assert "Нужна небольшая проверка браузера" not in text
    assert any("avito-firewall" in warning for warning in report.warnings)


def test_labeled_old_price_is_not_lost():
    html = """
    <main>
      <h1>Ноутбук Acme X1</h1>
      <div>Цена 74 990 ₽</div>
      <div>Старая цена 89 990 ₽</div>
    </main>
    """
    report = parse_html(html, PRODUCT_URL)
    roles = {
        (str(price.amount), price.kind.value)
        for price in report.prices
        if price.amount is not None
    }
    assert ("74990", "current") in roles
    assert ("89990", "old") in roles


def test_category_keeps_prices_with_cards():
    report = _parse("category.html", "https://shop.example.com/catalog/laptops")
    assert report.classification.type.value == "category"
    assert report.classification.section == "Каталог / список"

    texts = _texts(report)
    first = texts.index("Ноутбук Acme X1")
    assert texts[first + 1].startswith("74 990")
    second = texts.index("Ноутбук Acme X2")
    assert second > first
    assert texts[second + 1].startswith("94 990")
    assert "Корзина" not in texts
    assert "Главная" not in texts


def test_article_page():
    report = _parse("article.html", "https://blog.example.com/blog/universal-parser")
    assert report.classification.type.value == "article"
    assert report.classification.section == "Статья / новость"
    texts = _texts(report)
    assert "Как работает универсальный парсер" in texts
    assert any("Плотность ссылок" in text for text in texts)
    assert any(block.kind.value == "quote" for block in report.blocks)
    assert "Главная" not in texts
    assert "©" not in "\n".join(texts)


def test_profile_page():
    report = _parse("profile.html", "https://example.com/user/ivan")
    assert report.classification.type.value == "profile"
    assert report.classification.section == "Страница пользователя"
    texts = _texts(report)
    assert "Иван Петров" in texts
    assert any(text.startswith("Подписчики:") for text in texts)
    assert "Настройки" not in texts


def test_login_page():
    report = _parse("login.html", "https://example.com/login")
    assert report.classification.type.value == "login"
    assert report.classification.section == "Вход / авторизация"
    texts = _texts(report)
    assert "Вход в личный кабинет" in texts
    assert "Главная" not in texts


def test_home_page():
    report = _parse("home.html", "https://shop.example.com/")
    assert report.classification.type.value == "home"
    assert report.classification.section == "Главная страница"
    texts = _texts(report)
    assert "Техника для работы и учёбы" in texts
    assert any("Бесплатная доставка" in text for text in texts)
    assert "©" not in "\n".join(texts)


def test_json_roundtrip():
    report = _parse("product.html", PRODUCT_URL)
    restored = PageReport.model_validate_json(report.to_json())
    assert restored.report_id == report.report_id
    assert [block.id for block in restored.blocks] == [block.id for block in report.blocks]
    assert restored.classification.type == report.classification.type
    assert restored.prices[0].amount == report.prices[0].amount


def test_combined_action_labels_are_noise():
    from universal_parser.config import load_boilerplate_rules
    from universal_parser.extract.blocks import _is_control_text

    rules = load_boilerplate_rules()
    assert _is_control_text("Become a Member Donate to the PSF", rules)
    assert _is_control_text("Can’t find what you’re looking for? Try our Help section", rules)
    assert not _is_control_text("Send order confirmation", rules)
    assert not _is_control_text("Learn more about our history", rules)
    assert not _is_control_text("Order processing and payment", rules)


def test_br_separated_key_values():
    report = parse_html(
        "<main><h1>Страна</h1><p>Capital: Paris<br>Population: 2 000 000<br>"
        "Area (km2): 105</p></main>",
        "https://example.com/country",
    )
    texts = _texts(report)
    assert "Capital: Paris" in texts
    assert "Population: 2 000 000" in texts
    assert "Area (km2): 105" in texts


def test_repeated_items_are_a_listing():
    items = "".join(
        f'<div class="country-item"><h3>Country {index}</h3>'
        f"<p>Capital: City {index}<br>Population: {1000 + index}</p></div>"
        for index in range(10)
    )
    report = parse_html(
        f"<main><h1>Countries</h1>{items}</main>",
        "https://example.com/countries",
    )
    assert report.classification.type.value == "category"
    assert any("Capital: City 0" in block.text for block in report.blocks)


def test_longform_page_is_an_article():
    body = " ".join(["This is a long paragraph with useful content."] * 20)
    report = parse_html(
        f"<main><h1>A story</h1><p>{body}</p></main>",
        "https://example.com/story",
    )
    assert report.classification.type.value == "article"


def test_include_controls_keeps_submit_input():
    config = load_config()
    config.extract.include_controls = True
    report = parse_html(
        '<main><h1>Форма</h1><div><input type="submit" value="Отправить заявку"></div></main>',
        "https://example.com/form",
        config=config,
    )
    assert any(
        block.kind.value == "control" and "Отправить заявку" in block.text
        for block in report.blocks
    )


def test_money_parsing():
    matches = extract_prices("Цена 74 990 ₽, старая 89 990 ₽")
    assert [match.amount for match in matches] == [Decimal("74990"), Decimal("89990")]
    assert all(match.currency == "RUB" for match in matches)

    prefixed = extract_prices("€1.299,00")
    assert len(prefixed) == 1
    assert prefixed[0].amount == Decimal("1299.00")
    assert prefixed[0].currency == "EUR"

    comma_thousands = extract_prices("$1,299.00")
    assert len(comma_thousands) == 1
    assert comma_thousands[0].amount == Decimal("1299.00")
    assert comma_thousands[0].currency == "USD"

    assert parse_amount("1 299,50") == Decimal("1299.50")
    assert format_price(Decimal("74990"), "RUB") == "74 990 ₽"


def test_debug_removed_collects_nodes():
    from universal_parser.pipeline import ParseDebug

    debug = ParseDebug()
    html = (FIXTURES / "product.html").read_text(encoding="utf-8")
    parse_html(html, PRODUCT_URL, debug=debug)
    assert debug.removed
    assert any("cookie" in node.get("selector", "") or "cookie" in node.get("text", "").lower() for node in debug.removed)


def test_decode_html_encodings():
    cp1251 = '<html><head><meta charset="windows-1251"></head><body>Привет, мир</body></html>'
    assert "Привет, мир" in decode_html(cp1251.encode("cp1251"))

    utf8 = "<p>Привет</p>".encode("utf-8")
    assert decode_html(utf8, "text/html") == "<p>Привет</p>"

    assert decode_html(b"", "text/html") == ""


def test_partial_config_override(tmp_path):
    path = tmp_path / "custom.toml"
    path.write_text("[extract]\ninclude_controls = true\n", encoding="utf-8")
    config = load_config(path)
    assert config.extract.include_controls is True
    assert config.fetch.timeout_s == 15.0
    assert config.output.txt_width == 84


def test_html_fragment():
    report = parse_html(
        "<p>Короткий, но полезный текст для проверки HTML-фрагмента.</p>",
        "https://example.com/fragment",
    )
    assert any("Короткий" in block.text for block in report.blocks)


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        return


@pytest.fixture()
def local_server():
    handler = partial(_QuietHandler, directory=str(FIXTURES))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_cli_local_http(local_server, tmp_path):
    output = tmp_path / "report.txt"
    json_out = tmp_path / "report.json"
    result = CliRunner().invoke(
        app,
        [
            f"{local_server}/product.html",
            "-o",
            str(output),
            "--json",
            str(json_out),
            "--quiet",
        ],
    )
    assert result.exit_code == 0, result.output
    assert output.exists() and json_out.exists()
    text = output.read_text(encoding="utf-8")
    assert "ОТЧЁТ О СТРАНИЦЕ" in text
    data = json.loads(json_out.read_text(encoding="utf-8"))
    assert data["classification"]["type"] == "product"
    assert data["stats"]["blocks_final"] > 0


def test_cli_include_controls(local_server, tmp_path):
    output = tmp_path / "report_controls.txt"
    result = CliRunner().invoke(
        app,
        [
            f"{local_server}/product.html",
            "-o",
            str(output),
            "--include-controls",
            "--quiet",
        ],
    )
    assert result.exit_code == 0, result.output
    text = output.read_text(encoding="utf-8")
    assert "КНОПКИ И ДЕЙСТВИЯ" in text
    assert "Купить" in text
