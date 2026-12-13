from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .enums import BlockKind, ContactType, PageType, PriceKind


class StrictModel(BaseModel):
    """Base model: unknown fields are an error, never silently ignored."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class SourceRef(StrictModel):
    """Where a block came from: useful for debugging and trust."""

    method: Literal["semantic", "structured", "regex", "metadata", "readability"]
    selector: str | None = None
    xpath: str | None = None


class BlockPayload(StrictModel):
    """Kind-specific payload. Only the fields relevant to ``kind`` are filled."""

    amount: Decimal | None = None
    currency: str | None = None
    price_role: PriceKind | None = None
    key: str | None = None
    value: str | None = None
    table_rows: list[list[str]] | None = None
    contact_type: ContactType | None = None
    # Product/card URL the block belongs to (price cards on listing pages).
    url: str | None = None


class ContentBlock(StrictModel):
    id: str = ""
    order: int = Field(default=0, ge=0)
    kind: BlockKind
    text: str
    group: str | None = None
    heading_level: int | None = Field(default=None, ge=1, le=6)
    payload: BlockPayload = Field(default_factory=BlockPayload)
    source: SourceRef
    confidence: float = Field(ge=0.0, le=1.0)


class PriceItem(StrictModel):
    block_id: str
    amount: Decimal | None = None
    currency: str | None = None
    raw: str
    kind: PriceKind
    label: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)


class ContactItem(StrictModel):
    block_id: str
    type: ContactType
    value: str
    raw: str
    confidence: float = Field(ge=0.0, le=1.0)


class Evidence(StrictModel):
    page_type: PageType
    signal: str
    weight: float = Field(ge=0.0, le=1.0)
    detail: str | None = None


class Classification(StrictModel):
    section: str
    type: PageType
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[Evidence] = Field(default_factory=list)


class PageMeta(StrictModel):
    title: str | None = None
    description: str | None = None
    canonical: str | None = None
    lang: str | None = None
    site_name: str | None = None
    h1: str | None = None
    og: dict[str, str] = Field(default_factory=dict)
    jsonld_types: list[str] = Field(default_factory=list)


class FetchInfo(StrictModel):
    requested_url: str
    final_url: str
    status: int = 200
    content_type: str | None = None
    size_bytes: int | None = None
    elapsed_ms: int | None = None
    renderer: Literal["http", "browser", "cache"] = "http"


class ExtractionStats(StrictModel):
    nodes_total: int = 0
    boilerplate_removed: int = 0
    blocks_extracted: int = 0
    blocks_deduped: int = 0
    blocks_final: int = 0


class PageReport(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    report_id: str
    url: str
    fetched_at: datetime
    fetch: FetchInfo
    classification: Classification
    meta: PageMeta
    blocks: list[ContentBlock]
    prices: list[PriceItem] = Field(default_factory=list)
    contacts: list[ContactItem] = Field(default_factory=list)
    structured_data: list[dict[str, Any]] = Field(default_factory=list)
    stats: ExtractionStats = Field(default_factory=ExtractionStats)
    warnings: list[str] = Field(default_factory=list)

    @property
    def page_type(self) -> PageType:
        return self.classification.type

    def to_json(self, indent: int = 2) -> str:
        return self.model_dump_json(indent=indent)

    def to_text(self, width: int = 84) -> str:
        from ..render.text import render_text

        return render_text(self, width=width)
