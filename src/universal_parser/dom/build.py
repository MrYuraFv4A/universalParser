from __future__ import annotations

from lxml import html as lxml_html

from ..errors import EmptyDocumentError


def build_tree(html_text: str, base_url: str | None = None):
    if not html_text or not html_text.strip():
        raise EmptyDocumentError("empty HTML document")
    parser = lxml_html.HTMLParser(recover=True, remove_comments=False, encoding="utf-8")
    try:
        tree = lxml_html.document_fromstring(html_text, parser=parser)
    except Exception as exc:
        raise EmptyDocumentError(f"cannot parse HTML: {exc}") from exc
    if base_url:
        try:
            tree.base_url = base_url
        except Exception:
            pass
    _unwrap_fragment(tree)
    return tree


def _unwrap_fragment(tree) -> None:
    """Ensure the document has an ``html`` root with a ``body``."""
    if tree.tag and tree.tag.lower() == "html":
        if tree.find("body") is None:
            body = lxml_html.Element("body")
            for child in list(tree):
                if child.tag and child.tag.lower() in {"head", "script", "style"}:
                    continue
                body.append(child)
            tree.append(body)
        return
    html = lxml_html.Element("html")
    body = lxml_html.SubElement(html, "body")
    body.append(tree)
    parent = tree.getparent()
    if parent is not None:
        parent.replace(tree, html)


def count_nodes(tree) -> int:
    try:
        return len(tree.xpath("//*"))
    except Exception:
        return 0
