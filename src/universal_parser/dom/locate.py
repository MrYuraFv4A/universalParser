from __future__ import annotations

from ..utils.text import link_density, text_of


def content_score(el) -> float:
    text = text_of(el)
    if len(text) < 50:
        return -1.0
    paragraphs = len(el.xpath(".//p"))
    commas = text.count(",") + text.count("，")
    return len(text) - 3.0 * len(text) * link_density(el) + 25.0 * commas + 10.0 * paragraphs


def locate_content(tree):
    """Pick the most likely main content root: main → article → best block → body."""
    body = tree.find("body")
    if body is None:
        body = tree

    candidates = [el for el in tree.xpath("//main|//article") if len(text_of(el)) >= 200]
    if candidates:
        best = max(candidates, key=content_score)
        if content_score(best) > 200:
            return best

    body_score = content_score(body)
    blocks = [
        el
        for el in tree.xpath("//div|//section")
        if len(text_of(el)) >= 300
    ]
    if blocks:
        best = max(blocks, key=content_score)
        best_score = content_score(best)
        if best_score > 300 and best_score >= body_score * 0.6:
            return best

    return body
