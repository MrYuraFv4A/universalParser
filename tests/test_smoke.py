from __future__ import annotations

from pathlib import Path

from universal_parser import parse_html

FIXTURES = Path(__file__).parent / "fixtures"


def test_smoke_product(tmp_path):
    html = (FIXTURES / "product.html").read_text(encoding="utf-8")
    report = parse_html(html, "https://shop.example.com/catalog/noutbuk-acme-x1")
    (tmp_path / "report.txt").write_text(report.to_text(), encoding="utf-8")
    (tmp_path / "report.json").write_text(report.to_json(), encoding="utf-8")
    assert report.classification.type.value == "product"
    assert report.classification.section == "Карточка товара"
    assert report.blocks
    texts = [block.text for block in report.blocks]
    assert "Ноутбук Acme X1" in texts
    assert any("74 990" in text for text in texts)
    assert any("Intel Core i7" in row[1] for block in report.blocks if block.payload.table_rows for row in block.payload.table_rows)
    assert any(contact.type.value == "phone" for contact in report.contacts)
    all_text = "\n".join(texts)
    assert "Каталог" not in all_text
    assert "Войти" not in all_text
    assert "©" not in all_text
    assert "cookie" not in all_text.lower()
