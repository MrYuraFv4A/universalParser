from __future__ import annotations

from universal_parser import parse_html
from universal_parser.model.page import PageReport

OZON_STYLE_LISTING = """
<div data-widget="searchResultsV2">
  <div class="tile-root">
    <a href="/product/naushniki-apple-airpods-pro-2-123456/?at=xyz" class="tile-clickable-element">
      <img alt="Наушники Apple AirPods Pro 2" src="a.jpg">
      <span class="tsBody500Medium">Наушники Apple AirPods Pro 2</span>
      <div class="price"><span>503 ₽</span><span>7 000 ₽</span><span>−92%</span></div>
      <div class="rating">4.9 · 23 697 отзывов</div>
    </a>
  </div>
  <div class="tile-root">
    <a href="/product/robot-pylesos-789/" class="tile-clickable-element">
      <img alt="Робот-пылесос Xiaomi Vacuum X10" src="b.jpg">
      <span class="tsBody500Medium">Робот-пылесос Xiaomi Vacuum X10</span>
      <div class="price"><span>21 990 ₽</span><span>32 000 ₽</span><span>−31%</span></div>
      <div class="rating">4.8 · 6 399 отзывов</div>
    </a>
  </div>
</div>
"""


def _parse_listing() -> PageReport:
    return parse_html(
        OZON_STYLE_LISTING,
        "https://www.ozon.ru/search/?text=airpods",
    )


def test_listing_card_keeps_name_and_link_with_price():
    report = _parse_listing()
    names = [block for block in report.blocks if "Наушники" in block.text]
    assert names, [block.text for block in report.blocks]
    name_block = names[0]
    assert name_block.kind.value == "paragraph"
    assert name_block.text == "Наушники Apple AirPods Pro 2"
    assert (
        name_block.payload.url
        == "https://www.ozon.ru/product/naushniki-apple-airpods-pro-2-123456/?at=xyz"
    )

    second = next(block for block in report.blocks if "Робот-пылесос" in block.text)
    assert second.text == "Робот-пылесос Xiaomi Vacuum X10"
    assert second.payload.url == "https://www.ozon.ru/product/robot-pylesos-789/"


def test_listing_card_prices_are_read_per_span_not_merged():
    report = _parse_listing()
    prices = [
        block
        for block in report.blocks
        if block.kind.value == "price" and block.payload.amount is not None
    ]
    amounts = {(str(block.payload.amount), block.payload.price_role.value) for block in prices}
    assert ("503", "current") in amounts
    assert ("7000", "old") in amounts
    assert ("21990", "current") in amounts
    assert ("32000", "old") in amounts
    # The classic failure: "Pro 2" + "503 ₽" merged into "2 503 ₽".
    assert not any("2 503" in block.text for block in report.blocks)
    assert not any("Наушники" in block.text and "₽" in block.text for block in report.blocks)


def test_listing_keeps_prices_next_to_names():
    report = _parse_listing()
    relevant = [block for block in report.blocks if "Наушники" in block.text or "503" in block.text]
    assert relevant
    assert all(block.group == "Основное" for block in relevant)


def test_report_text_contains_card_link():
    text = _parse_listing().to_text(width=100)
    assert "Наушники Apple AirPods Pro 2" in text
    assert "Ссылка:" in text
    assert "https://www.ozon.ru/product/naushniki-apple-airpods-pro-2-123456/?at=xyz" in text
    assert "Цена:" in text and "503 ₽" in text


def test_card_with_price_beside_link_outside_anchor():
    html = """
    <main>
      <h1>Каталог</h1>
      <div class="tile-root">
        <a href="/catalog/tovar-1/">Товар один</a>
        <div class="price">1 000 ₽</div>
      </div>
      <div class="tile-root">
        <a href="/catalog/tovar-2/">Товар два</a>
        <div class="price">2 000 ₽</div>
      </div>
    </main>
    """
    report = parse_html(html, "https://shop.example.com/catalog/")
    names = [block for block in report.blocks if block.text in {"Товар один", "Товар два"}]
    assert {block.text for block in names} == {"Товар один", "Товар два"}
    assert all(block.payload.url for block in names)
    assert any(
        block.kind.value == "price"
        and block.payload.amount is not None
        and str(block.payload.amount) == "1000"
        for block in report.blocks
    )


def test_card_uses_image_alt_when_link_text_is_only_a_price():
    html = """
    <main>
      <h1>Каталог</h1>
      <div class="card"><a href="/p/42/"><img alt="Пылесос Dyson V15"></a>45 990 ₽</div>
      <div class="card"><a href="/p/43/"><img alt="Пылесос Dyson V12"></a>35 990 ₽</div>
    </main>
    """
    report = parse_html(html, "https://shop.example.com/catalog/vacuum/")
    names = [block.text for block in report.blocks]
    assert "Пылесос Dyson V15" in names
    assert "Пылесос Dyson V12" in names
