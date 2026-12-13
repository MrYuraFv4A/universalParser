from __future__ import annotations

from urllib.parse import urljoin

from ..model.page import PageMeta
from ..utils.text import clean_text
from ..utils.urls import host_of, resolve
from .structured import StructuredData


def _first_text(tree, xpath: str) -> str | None:
    for el in tree.xpath(xpath):
        text = clean_text(el.text_content() if hasattr(el, "text_content") else str(el))
        if text:
            return text
    return None


def _meta_content(tree, xpath: str) -> str | None:
    for el in tree.xpath(xpath):
        value = el.get("content") or el.get("value")
        if value:
            text = clean_text(value)
            if text:
                return text
    return None


def extract_metadata(
    tree,
    base_url: str,
    structured: StructuredData | None = None,
) -> PageMeta:
    title = _first_text(tree, "//title")
    if not title:
        title = _meta_content(tree, "//meta[@property='og:title']")

    description = _meta_content(tree, "//meta[translate(@name,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')='description']")
    if not description:
        description = _meta_content(tree, "//meta[@property='og:description']")

    canonical_raw = None
    for el in tree.xpath("//link[translate(@rel,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')='canonical']"):
        canonical_raw = el.get("href")
        if canonical_raw:
            break
    canonical = resolve(base_url, canonical_raw) if canonical_raw else None

    lang = None
    html_el = tree
    if getattr(html_el, "tag", "").lower() != "html":
        html_el = tree.getroottree().getroot()
    if html_el is not None and getattr(html_el, "tag", "").lower() == "html":
        lang = (html_el.get("lang") or html_el.get("{http://www.w3.org/XML/1998/namespace}lang") or "").strip() or None
    if not lang:
        lang = _meta_content(tree, "//meta[@http-equiv='content-language']")
    if not lang:
        lang = _meta_content(tree, "//meta[@property='og:locale']")

    site_name = _meta_content(tree, "//meta[@property='og:site_name']")
    if not site_name:
        site_name = _meta_content(tree, "//meta[@name='application-name']")
    if not site_name:
        site_name = host_of(base_url) or None

    h1 = (
        _first_text(tree, "//main//h1")
        or _first_text(tree, "//article//h1")
        or _first_text(tree, "//h1")
    )

    og: dict[str, str] = {}
    for el in tree.xpath("//meta[@property or @name]"):
        key = (el.get("property") or el.get("name") or "").lower()
        if not key.startswith("og:") and not key.startswith("twitter:"):
            continue
        value = el.get("content")
        if value:
            og[key] = clean_text(value)
    image = og.get("og:image")
    if image:
        og["og:image"] = urljoin(base_url, image)

    return PageMeta(
        title=title,
        description=description,
        canonical=canonical,
        lang=lang,
        site_name=site_name,
        h1=h1,
        og=og,
        jsonld_types=structured.type_names if structured else [],
    )
