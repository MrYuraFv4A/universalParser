from __future__ import annotations

from enum import StrEnum


class PageType(StrEnum):
    HOME = "home"
    CATEGORY = "category"
    PRODUCT = "product"
    ARTICLE = "article"
    PROFILE = "profile"
    CONTACTS = "contacts"
    ABOUT = "about"
    CART = "cart"
    CHECKOUT = "checkout"
    LOGIN = "login"
    SEARCH = "search"
    ERROR = "error"
    OTHER = "other"


class BlockKind(StrEnum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    KEY_VALUE = "key_value"
    TABLE = "table"
    PRICE = "price"
    CONTACT = "contact"
    QUOTE = "quote"
    CONTROL = "control"


class PriceKind(StrEnum):
    CURRENT = "current"
    OLD = "old"
    DISCOUNT = "discount"
    DELIVERY = "delivery"
    OTHER = "other"


class ContactType(StrEnum):
    PHONE = "phone"
    EMAIL = "email"
    ADDRESS = "address"
    SOCIAL = "social"
    OTHER = "other"


class SourceMethod(StrEnum):
    SEMANTIC = "semantic"
    STRUCTURED = "structured"
    REGEX = "regex"
    METADATA = "metadata"
    READABILITY = "readability"


class RenderMode(StrEnum):
    AUTO = "auto"
    HTTP = "http"
    BROWSER = "browser"
