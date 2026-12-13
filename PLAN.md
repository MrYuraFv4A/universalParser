# Universal Parser — план разработки и структура программы

> **Задача.** По ссылке на страницу сайта сформировать текстовый отчёт:
> 1. раздел страницы (главная, каталог, карточка товара, профиль пользователя и т.д.);
> 2. адрес страницы;
> 3. полезная информация построчно: названия, цены, оплата, доставка, характеристики, контакты, текст.
>
> Меню, навигация, футер, баннеры, кнопки действий и прочий «шум» — отбрасываются.
> Парсер должен работать на **любом сайте**, без ручных селекторов под конкретный домен.
>
> **Статус реализации:** рабочий MVP находится в `src/universal_parser`, инструкция —
> в `README.md`, примеры отчётов — в `samples/`. Ниже сохранён исходный проектный
> план; часть идей (trafilatura/readability, дедупликация повторяющихся блоков,
> полноценный Playwright-рендеринг) остаётся в дорожной карте.

---

## 1. Краткое резюме

Предлагается конвейер (pipeline) из независимых стадий:

```
URL → загрузка → разбор HTML → очистка DOM → поиск основного контента →
удаление «шума» → извлечение блоков → классификация раздела →
валидация модели → экспорт в TXT + JSON
```

Ключевые решения:

| Решение | Зачем |
|---|---|
| **Эвристики вместо селекторов под сайт** | Универсальность: link density, семантика тегов, повторяющиеся блоки, JSON-LD |
| **Структурированные данные в приоритете** | Если на странице есть Schema.org/JSON-LD — цены, товар, контакты берём оттуда с высоким доверием |
| **Pydantic-модель `PageReport`** | Валидация, JSON Schema, предсказуемая сериализация для стороннего программиста |
| **TXT — человекочитаемый отчёт, JSON — машинные данные** | TXT закрывает требование, JSON удобен для интеграций и отладки |
| **Provenance (источник) и confidence у каждого блока** | Видно, откуда взялась строка и насколько алгоритм уверен |
| **YAML-правила для языков и «шума»** | Расширение без изменения кода |
| **Playwright — опциональный fallback** | SPA/JS-сайты, но по умолчанию быстрый HTTP |

Целевой стек: **Python 3.11+, httpx, lxml + BeautifulSoup4 (или selectolax), pydantic v2, typer, PyYAML**, опционально **playwright**, **trafilatura** (как вспомогательный экстрактор), **charset-normalizer**.

---

## 2. Соответствие требованиям

| Требование | Где реализуется |
|---|---|
| 1. Раздел страницы | `classify/` → `PageReport.classification` (`section` + `type` + `confidence` + `evidence`) |
| 2. Адрес страницы | `PageReport.url`, `PageReport.fetch.final_url` (после редиректов) |
| 3. Полезная информация построчно | `PageReport.blocks` (упорядоченный список), `render/text.py` |
| Убрать меню/навигацию/кнопки действий | `dom/boilerplate.py` + правила `config/boilerplate.*.yml` |
| Универсальность | нет обязательных CSS-селекторов; всё на эвристиках и структурных данных |
| Удобство для стороннего программиста | типизированная модель, стабильные ID, enum-строки, JSON Schema, provenance |

---

## 3. Принципы универсальности

1. **Никаких обязательных селекторов под домен.** Домен может встречаться только в необязательном «профиле сайта» как ускоритель, но парсер обязан работать и без него.
2. **Согласованные источники информации.** Приоритет: JSON-LD/microdata → OpenGraph/meta → семантический HTML → эвристики по тексту.
3. **Сначала структура, потом текст.** Строим дерево блоков (заголовки, абзацы, списки, таблицы), а не «просто text/plain».
4. **Оценки, а не жёсткие решения.** У классификации и блоков есть `confidence`; при сомнении — `OTHER` и `warnings`, а не падение.
5. **Graceful degradation.** Если основной контент не найден — fallback на `<main>`, `<article>`, затем на `<body>` с отсечением ссылок. Если HTML битый — lxml recover.
6. **Детерминизм.** При одинаковом HTML и конфиге результат одинаков (кроме `fetched_at`/`report_id`).
7. **Локализуемость.** Ключевые слова «шума» и подписи цен — в YAML на русском и английском; язык определяется из `<html lang>`, meta и текста.

---

## 4. Архитектура и поток данных

```
                        ┌─────────────────────────────┐
URL ───────────────────►│ fetch/client.py             │
                        │ httpx, ретраи, кодировка,   │
                        │ robots.txt, лимит размера   │
                        └──────────────┬──────────────┘
                                       │ FetchResult(html, status, headers, timing)
                                       ▼
                        ┌─────────────────────────────┐
                        │ dom/build.py                │
                        │ lxml-дерево + базовые метрики│
                        └──────────────┬──────────────┘
                                       │
              ┌────────────────────────┼─────────────────────────┐
              ▼                        ▼                         ▼
   ┌────────────────────┐  ┌─────────────────────┐  ┌────────────────────┐
   │ extract/structured │  │ dom/sanitize.py     │  │ extract/metadata   │
   │ JSON-LD, microdata │  │ script/style/iframe │  │ title/og/canonical │
   │ OG, breadcrumbs    │  │ hidden, cookie      │  │ lang, h1           │
   └─────────┬──────────┘  └──────────┬──────────┘  └─────────┬──────────┘
             │                        ▼                         │
             │           ┌─────────────────────────┐            │
             │           │ dom/locate.py           │            │
             │           │ main / article / body   │            │
             │           └──────────┬──────────────┘            │
             │                      ▼                           │
             │           ┌─────────────────────────┐            │
             │           │ dom/boilerplate.py      │            │
             │           │ score → удаление шума   │            │
             │           └──────────┬──────────────┘            │
             │                      ▼                           │
             │           ┌─────────────────────────┐            │
             │           │ extract/blocks.py       │            │
             │           │ headings, p, li, kv,    │            │
             │           │ таблицы, дедупликация   │            │
             │           └──────────┬──────────────┘            │
             │                      │                           │
             ├──────────────────────┼───────────────────────────┤
             ▼                      ▼                           ▼
   ┌────────────────────┐  ┌─────────────────────┐  ┌────────────────────┐
   │ extract/prices.py  │  │ extract/contacts.py │  │ extract/tables.py  │
   │ цена, валюта, роль │  │ phone/email/address │  │ html → rows        │
   └─────────┬──────────┘  └──────────┬──────────┘  └─────────┬──────────┘
             └────────────────────────┼─────────────────────────┘
                                      ▼
                        ┌─────────────────────────────┐
                        │ classify/classifier.py      │
                        │ раздел + тип + уверенность  │
                        └──────────────┬──────────────┘
                                       ▼
                        ┌─────────────────────────────┐
                        │ model/page.py PageReport    │
                        │ pydantic-валидация          │
                        └──────────────┬──────────────┘
                                       │
                      ┌────────────────┴────────────────┐
                      ▼                                 ▼
          ┌───────────────────────┐         ┌───────────────────────┐
          │ render/text.py → .txt │         │ render/json.py → .json│
          └───────────────────────┘         └───────────────────────┘
```

**Важно:** структурированные данные (`JSON-LD`, `microdata`, `meta`) читаются из **исходного** DOM до удаления скриптов и «шума». Блоки контента извлекаются уже из очищенного дерева.

Стадии — чистые функции над контекстом:

```python
@dataclass
class ParseContext:
    url: str
    config: Config
    fetch: FetchResult | None = None
    tree: HtmlElement | None = None
    metadata: PageMeta | None = None
    structured: list[dict] = field(default_factory=list)
    blocks: list[ContentBlock] = field(default_factory=list)
    removed: list[RemovedNode] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
```

`pipeline.py` вызывает их по порядку, логирует тайминги и собирает `PageReport`. Любую стадию можно заменить в тестах (dependency injection).

---

## 5. Структура проекта

```
universal-parser/
├─ pyproject.toml                 # зависимости, entry point `uparse`
├─ README.md                      # быстрый старт
├─ PLAN.md                        # этот документ
├─ config/
│  ├─ default.toml                # настройки по умолчанию
│  ├─ boilerplate.ru.yml          # словари «шума» (русский)
│  ├─ boilerplate.en.yml          # словари «шума» (английский)
│  ├─ page_types.yml              # признаки разделов, URL-паттерны
│  └─ profiles/                   # НЕОБЯЗАТЕЛЬНЫЕ профили доменов
│     └─ example.com.yml
├─ src/universal_parser/
│  ├─ __init__.py                 # публичный API: parse_url, parse_html
│  ├─ __main__.py                 # python -m universal_parser
│  ├─ cli.py                      # typer CLI
│  ├─ config.py                   # загрузка TOML/YAML → Config
│  ├─ pipeline.py                 # оркестратор стадий
│  ├─ errors.py                   # FetchError, ParseError, RobotsDenied...
│  ├─ fetch/
│  │  ├─ client.py                # httpx, ретраи, редиректы, лимит байт
│  │  ├─ renderer.py              # http | browser (Playwright) | auto
│  │  └─ encoding.py              # charset-normalizer, meta charset
│  ├─ dom/
│  │  ├─ build.py                 # bytes → lxml, безопасный recover
│  │  ├─ sanitize.py              # удаление script/style/iframe/hidden
│  │  ├─ locate.py                # поиск main/article/body
│  │  └─ boilerplate.py           # оценка и удаление «шума»
│  ├─ extract/
│  │  ├─ metadata.py              # title, description, canonical, og
│  │  ├─ structured.py            # JSON-LD, microdata, breadcrumbs
│  │  ├─ blocks.py                # DOM → ContentBlock[]
│  │  ├─ tables.py                # <table> → rows (spec/layout)
│  │  ├─ prices.py                # цены, валюта, роль, regex + структура
│  │  └─ contacts.py              # телефон, email, адрес, соцсети
│  ├─ classify/
│  │  ├─ signals.py               # сбор признаков
│  │  └─ classifier.py            # взвешенная модель → Classification
│  ├─ model/
│  │  ├─ enums.py                 # PageType, BlockKind, ...
│  │  ├─ page.py                  # PageReport и вложенные модели
│  │  └─ serialization.py         # JSON Schema, загрузка/сохранение
│  ├─ render/
│  │  ├─ text.py                  # PageReport → человекочитаемый TXT
│  │  └─ json.py                  # PageReport → JSON
│  └─ utils/
│     ├─ text.py                  # нормализация, хеши, похожесть
│     ├─ urls.py                  # домен, путь, классификация URL
│     └─ logging.py               # структурные логи стадий
├─ tests/
│  ├─ unit/                       # тесты экстракторов на мини-HTML
│  ├─ fixtures/html/              # сохранённые страницы
│  ├─ golden/                     # эталонные .json/.txt
│  └─ test_pipeline.py
└─ samples/
   ├─ product_page.txt            # пример выходного файла
   └─ product_page.json           # пример внутренних данных
```

---

## 6. Модули: что делает каждый

### 6.1 `fetch/`

| Модуль | Ответственность | Вход → Выход |
|---|---|---|
| `client.py` | HTTP-запрос с таймаутом, 2 ретраями, follow-redirects, ограничением размера (5 МБ), `User-Agent`, проверкой `robots.txt` (настраиваемо). Возвращает финальный URL, статус, заголовки, байты, время. | URL, `FetchConfig` → `FetchResult` |
| `renderer.py` | Выбор движка: `http` (быстро), `browser` (Playwright: SPA, lazy content), `auto` (HTTP; если текста мало или найден маркер SPA — повтор через браузер). | URL, `RenderMode` → `FetchResult` |
| `encoding.py` | Определение кодировки: BOM → HTTP charset → `<meta charset>` → charset-normalizer. Декодирование без «кракозябр». | bytes, headers, частичный HTML → str |

Ошибки: таймаут, 403/429, слишком большой документ → `FetchError` с понятным кодом; CLI печатает сообщение, а не traceback.

### 6.2 `dom/`

| Модуль | Ответственность | Вход → Выход |
|---|---|---|
| `build.py` | `lxml.html.fromstring` с `recover=True`; нормализация комментариев, `base href`, абсолютных ссылок. Считает базовые метрики (число узлов, текста). | HTML → дерево |
| `sanitize.py` | Удаляет `script`, `style`, `noscript`, `template`, `svg`, `iframe`, `object`, `canvas`, `form`-служебное, элементы с `hidden`, `aria-hidden="true"`, `display:none` (если стиль inline). Cookie-баннеры по ключевым словам. | дерево → дерево + `removed[]` |
| `locate.py` | Выбирает корень контента: `<main>` → `<article>` → узел с максимальным «content score» → `<body>`. Не даёт потереться контенту в нестандартной вёрстке. | дерево → `content_root` |
| `boilerplate.py` | Главный «антишум». Для каждого кандидата считает score (см. § 8.2) и удаляет меню, навигацию, футер, сайдбары, хлебные крошки, пагинацию, соцкнопки, рекламу, подписки. Возвращает также журнал удалённого для `--debug-removed`. | `content_root` → очищенное дерево |

### 6.3 `extract/`

| Модуль | Ответственность | Вход → Выход |
|---|---|---|
| `metadata.py` | `title`, `meta description`, `canonical`, `lang`, `og:*`, `twitter:*`, `h1`, имя сайта (og:site_name / домен). | дерево → `PageMeta` |
| `structured.py` | Парсит все `<script type="application/ld+json">` (включая `@graph`), microdata (`itemprop`), хлебные крошки. Приводит к списку dict + индексу по `@type`. | дерево → `list[dict]`, индексы |
| `blocks.py` | Обходит очищенное дерево в порядке DOM, создаёт `ContentBlock`: заголовки `h1–h4`, абзацы, элементы списков, key-value пары, цитаты, таблицы, цены, контакты. Дедупликация и склейка разорванных абзацев. | дерево, structured → `ContentBlock[]` |
| `tables.py` | `<table>` → `rows: list[list[str]]`; отличает таблицу характеристик (2 колонки, много строк, внутри main) от вёрсточной/навигационной (отбрасывается). | узел → `TableData | None` |
| `prices.py` | Приоритет: JSON-LD `offers.price/priceCurrency/availability` → microdata `itemprop=price` → `meta[property=product:price:*]` → regex по тексту. Определяет роль: текущая, старая, скидка, доставка; валюту (₽, $, €, ₸, BYN, коды RUB/USD…), форматы `1 000`, `1,000.00`, `от 990 ₽`, `/мес`. | blocks + structured → `PriceItem[]` |
| `contacts.py` | `tel:`, `mailto:`, regex телефонов (E.164-совместимый), email, адрес из JSON-LD `PostalAddress`, часы работы (по ключевым словам). | blocks + structured → `ContactItem[]` |

### 6.4 `classify/`

| Модуль | Ответственность |
|---|---|
| `signals.py` | Собирает независимые признаки: `@type` из JSON-LD, `og:type`, URL-паттерны, DOM-маркеры (форма логина, кнопка «в корзину», список товарных карточек, `<article>`, аватар, табы профиля), заголовки. |
| `classifier.py` | Взвешивает признаки, возвращает `Classification(section, type, confidence, evidence)`. Правила и веса — в `config/page_types.yml`. При низкой уверенности — `other` + причина. |

### 6.5 `model/`

| Модуль | Ответственность |
|---|---|
| `enums.py` | `PageType`, `BlockKind`, `PriceKind`, `ContactType`, `SourceMethod`, `RenderMode`. Значения — стабильные строки (`"product"`, `"phone"`), чтобы JSON не зависел от Python-кода. |
| `page.py` | Модели `PageReport`, `ContentBlock`, `PriceItem`, `ContactItem`, `Classification`, `PageMeta`, `FetchInfo`, `ExtractionStats`. Валидация, ограничения, методы `to_text()`, `to_json()`. |
| `serialization.py` | Экспорт JSON Schema (`PageReport.model_json_schema()`), загрузка отчёта из JSON, миграции версий. |

### 6.6 `render/`

| Модуль | Ответственность |
|---|---|
| `text.py` | Собирает TXT: шапка (раздел, URL, заголовок, метаданные запроса), затем группы блоков в человеческом порядке (`Основное` → `Цена и оплата` → `Характеристики` → `Контакты`), в конце — статистика. Ширина 80–100 символов, UTF-8, перенос длинных строк. |
| `json.py` | `report.model_dump_json(indent=2)`; опционально компактный режим. |

### 6.7 `pipeline.py`, `cli.py`, `config.py`

- `pipeline.py` — единственное место, где стадии собраны вместе. Умеет `parse_url(url)`, `parse_html(html, base_url)`, тайминги, обработку ошибок, сбор `warnings`.
- `cli.py` — `uparse URL -o report.txt --json report.json`; коды возврата 0/1/2; `--debug-removed` для разбора ложных удалений.
- `config.py` — TOML + YAML, значения по умолчанию, валидация pydantic. Все пороги настраиваемы.

Публичный API:

```python
from universal_parser import parse_url

report = parse_url("https://shop.example.com/catalog/noutbuk-acme-x1")
print(report.classification.section)   # Карточка товара
print(report.to_text())
open("report.json", "w", encoding="utf-8").write(report.to_json())
```

---

## 7. Модель данных

Данные внутри программы — **только pydantic-модели**, без lxml-объектов, без «сырых» словарей в бизнес-логике. Это даёт валидацию, JSON Schema и предсказуемость.

```python
# src/universal_parser/model/enums.py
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
    CONTROL = "control"        # только при include_controls=True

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
```

```python
# src/universal_parser/model/page.py
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .enums import BlockKind, ContactType, PageType, PriceKind


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class SourceRef(StrictModel):
    """Откуда взялся блок: для отладки и доверия."""
    method: Literal["semantic", "structured", "regex", "metadata", "readability"]
    selector: str | None = None
    xpath: str | None = None


class BlockPayload(StrictModel):
    """Типизированная полезная нагрузка блока (поля зависят от kind)."""
    amount: Decimal | None = None
    currency: str | None = None
    price_role: PriceKind | None = None
    key: str | None = None
    value: str | None = None
    table_rows: list[list[str]] | None = None
    contact_type: ContactType | None = None


class ContentBlock(StrictModel):
    id: str                                   # стабильный "b-001"
    order: int = Field(ge=1)                  # порядок в отчёте
    kind: BlockKind
    text: str
    group: str | None = None                  # "Цена и оплата"
    heading_level: int | None = Field(default=None, ge=1, le=6)
    payload: BlockPayload = Field(default_factory=BlockPayload)
    source: SourceRef
    confidence: float = Field(ge=0.0, le=1.0)


class PriceItem(StrictModel):
    block_id: str                             # ссылка на ContentBlock
    amount: Decimal | None = None
    currency: str | None = None               # ISO-4217, если определена
    raw: str                                  # как на странице: "74 990 ₽"
    kind: PriceKind
    label: str | None = None                  # "Цена", "Старая цена"
    confidence: float = Field(ge=0.0, le=1.0)


class ContactItem(StrictModel):
    block_id: str
    type: ContactType
    value: str                                # нормализованное: "+74951234567"
    raw: str
    confidence: float = Field(ge=0.0, le=1.0)


class Evidence(StrictModel):
    signal: str                               # "jsonld:Product"
    weight: float = Field(ge=0.0, le=1.0)
    detail: str | None = None


class Classification(StrictModel):
    section: str                              # по-русски: "Карточка товара"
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
    status: int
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
    stats: ExtractionStats
    warnings: list[str] = Field(default_factory=list)

    @property
    def page_type(self) -> PageType:
        return self.classification.type

    def to_json(self, indent: int = 2) -> str:
        return self.model_dump_json(indent=indent)

    def to_text(self) -> str:
        from ..render.text import render_text
        return render_text(self)
```

### Почему такая модель удобна стороннему программисту

1. **Один вход — один выход.** `PageReport` содержит всё; не нужно лазить по HTML.
2. **Стабильные строковые enum'ы.** `type == "product"` не сломается при рефакторинге Python-кода.
3. **`blocks` — канонический линейный порядок.** Отчёт читается сверху вниз, как текст. `prices` и `contacts` — индексы с `block_id` для быстрого поиска, без потери контекста.
4. **`source` + `confidence`.** Понятно, откуда строка и можно ли ей доверять; удобно для отладки и для ML-дообучения.
5. **`schema_version`.** Формат можно развивать, не ломая потребителей.
6. **`extra="forbid"`.** Опечатки в данных ловятся сразу, а не молча теряются.
7. **JSON Schema генерируется автоматически** — валидация в других языках и документация «бесплатно».
8. **Decimal и UTC-время.** Нет ошибок округления цен и часовых поясов; в JSON цены — строки.
9. **Никаких объектов парсера в модели.** Отчёт можно сохранить, передать по сети, сравнить в git.

---

## 8. Алгоритмы

### 8.1 Поиск основного контента

1. Если есть `<main>` с текстом ≥ 200 символов — берём его.
2. Иначе `<article>`.
3. Иначе считаем `content_score` для крупных `div/section`:
   `score = text_len − 3 × link_text_len + 25 × commas + 10 × paragraphs`.
4. Fallback — `<body>` (с последующей очисткой).

### 8.2 Удаление «шума» (boilerplate)

Каждый кандидат получает штрафной score:

```
noise = 1.8 × link_density
      + 1.2 × class_token_hit
      + 1.0 × semantic_penalty   # nav/header/footer/aside
      + 0.8 × repeated_block_similarity
      − 0.7 × text_quality       # длина, пунктуация, доля кириллицы
```

где `link_density = len(текст ссылок) / len(всего текста)`.

Удаляем, если `noise > threshold` (по умолчанию 0.75) **или** сработало жёсткое правило:

- теги `nav`, `footer`, `aside`; `header`, если он не содержит `<h1>`/основного текста;
- `class`/`id` содержит токены из словарей: `menu, navbar, nav-, breadcrumb, sidebar, footer, header, cookie, banner, promo, advertising, social, share, pagination, pager, subscribe, modal, popup, search-form, toolbar, tabs-nav`;
- блок состоит в основном из ссылок (`link_density > 0.5`) и короче 200 символов;
- повторяющийся однотипный список ссылок (меню) — сравнение соседних блоков по структуре и тексту;
- скрытые элементы (`hidden`, `aria-hidden`, `display:none`, `visibility:hidden`).

Защита от переусердствования:

- `<main>`/`<article>` никогда не удаляются целиком;
- если после очистки осталось < 3 блоков, откатываемся к версии «до очистки» и добавляем `warning`;
- пороги настраиваются, `--debug-removed` показывает, что и почему удалено.

### 8.3 Извлечение блоков

- `h1–h4` → `heading` (с `heading_level`).
- `p`, `div` с преимущественно текстом → `paragraph`.
- `li` → `list_item`, кроме пунктов меню/пагинации.
- `dl`, пары «подпись — значение», строки таблицы из 2 колонок → `key_value`.
- `table` → `table` c `payload.table_rows`.
- Цены и контакты дополнительно получают `kind = price/contact`.
- Текст нормализуется: пробелы, неразрывные пробелы, переносы, `&nbsp;`, удаление пустых скобок и дублей.
- Дедупликация: хеш нормализованного текста; для почти одинаковых — коэффициент Жаккара по шинглам (порог 0.9).

### 8.4 Цены

1. JSON-LD: `Product.offers.price`, `priceCurrency`, `availability`, `priceValidUntil`, `AggregateOffer.lowPrice/highPrice`.
2. Microdata: `itemprop="price"`, `priceCurrency`.
3. Meta: `product:price:amount`, `product:price:currency`.
4. Regex по тексту: `(от\s*)?\d[\d\s.,]*\s*(₽|руб\.?|р\.|$|€|₸|BYN|RUB|USD|EUR)`.
5. Роль определяется по ближайшей подписи: «старая», «скидка», «экономия», «доставка», «в месяц».
6. Дубликаты схлопываются по `(amount, currency, kind)`.

### 8.5 Контакты

- `tel:`/`mailto:` ссылки — самый надёжный источник.
- Regex телефонов: `+7 (999) 123-45-67`, `8 800 000-00-00`, международные.
- Email — regex + `mailto:`.
- Адрес — JSON-LD `PostalAddress`, иначе строка с индексом/городом/улицей рядом с «адрес».
- Соцсети — домены vk.com, t.me, youtube.com и т.п.

### 8.6 Классификация раздела

Признаки и веса (пример):

| Признак | Вес |
|---|---|
| JSON-LD `@type`: Product / Article / ProfilePage / CollectionPage / ContactPage / CheckoutPage / SearchResultsPage | 0.85–0.95 |
| `og:type`: product / article / profile | 0.60 |
| URL: `/` → home; `/catalog/`, `/category/`, `/collection/` → category; `/product/`, `/item/`, `/p/` → product; `/user/`, `/profile/`, `/u/` → profile; `/cart`, `/checkout`, `/login`, `/search`, `/contacts`, `/about` | 0.50–0.70 |
| DOM: несколько товарных карточек → category; цена + «в корзину» → product; `<article>` + дата → article; аватар + табы → profile; поле пароля → login; пустой результат → search/error | 0.40–0.60 |
| Заголовок/H1: «Корзина», «Вход», «Личный кабинет», «Контакты», «О нас» | 0.55 |

Итог — взвешенная сумма с насыщением; `confidence` = нормированная уверенность. Все сработавшие признаки попадают в `evidence`, поэтому решение объяснимо. При `< 0.35` — `other` + `warnings`.

Пример: JSON-LD `Product` (0.95) + URL `/catalog/slug` (0.60) + цена (0.50) → `product`, 0.94.

---

## 9. Форматы вывода

### TXT (основной deliverable)

```
================================================================================
ОТЧЁТ О СТРАНИЦЕ
================================================================================
Раздел:            Карточка товара
Тип раздела (код): product
Уверенность:       0.94
Адрес:             https://shop.example.com/catalog/noutbuk-acme-x1
Заголовок (title): Ноутбук Acme X1 14" — купить в Example Shop
Сайт:              Example Shop
Язык страницы:     ru
Загружено:         2026-12-05 14:22:31 UTC
HTTP:              200 · text/html · 184.2 КБ · 812 мс · http
================================================================================

ОСНОВНОЕ
--------------------------------------------------------------------------------
Ноутбук Acme X1
Лёгкий 14-дюймовый ноутбук для работы и учёбы.
• Вес 1,2 кг, корпус из магниевого сплава
• Автономность до 14 часов
• Экран 2.8K 120 Гц, 100 % sRGB

ЦЕНА И ОПЛАТА
--------------------------------------------------------------------------------
Цена:              74 990 ₽
Старая цена:       89 990 ₽
Скидка:            −16,7 %
Наличие:           В наличии, 12 шт.
Оплата:            Картой онлайн, при получении, в рассрочку 0-0-6
Доставка:          Бесплатно, завтра

ХАРАКТЕРИСТИКИ
--------------------------------------------------------------------------------
Процессор          Intel Core i7-1360P
Память             16 ГБ LPDDR5
Накопитель         512 ГБ SSD
Экран              14", 2880×1800, 120 Гц
ОС                 Windows 11 Pro
Гарантия           24 месяца

КОНТАКТЫ
--------------------------------------------------------------------------------
Телефон            +7 (495) 123-45-67
E-mail             support@example.com

================================================================================
Всего блоков: 14 · Отброшено узлов (меню, навигация, реклама): 118 · Дубликатов: 7
Отчёт создан universal-parser 0.1.0 · схема 1.0
================================================================================
```

Кнопки действий (`Купить`, `Войти`, `Отправить`) по умолчанию **не выводятся**. Если они нужны (например, для аудита), включается `--include-controls`: тогда они попадают в JSON как `kind="control"` и в отдельный раздел TXT, но не смешиваются с полезной информацией.

### JSON (внутренние данные)

- UTF-8, `indent=2`, ключи в стабильном порядке (порядок объявления модели).
- Цены — строки (`"74990.00"`), чтобы не терять точность.
- Время — ISO 8601 UTC.
- `schema_version` + автоматическая JSON Schema.

---

## 10. Пример выходного файла

Полный пример лежит в [`samples/product_page.txt`](samples/product_page.txt). Он сгенерирован из тех же данных, что и `samples/product_page.json`, поэтому TXT и JSON согласованы.

Ключевые свойства примера:

- в шапке — раздел, тип, уверенность, адрес, title, сайт, язык, параметры загрузки;
- тело разбито на группы, внутри — только полезные строки;
- нет меню, хлебных крошек, футера, кнопок «Купить/Войти»;
- в конце — статистика очистки (сколько узлов отброшено) для контроля качества.

---

## 11. Пример внутренних данных

Полный JSON — [`samples/product_page.json`](samples/product_page.json). Фрагмент:

```json
{
  "schema_version": "1.0",
  "report_id": "rp_20261205_4f1c9a7e",
  "url": "https://shop.example.com/catalog/noutbuk-acme-x1",
  "fetched_at": "2026-12-05T14:22:31Z",
  "classification": {
    "section": "Карточка товара",
    "type": "product",
    "confidence": 0.94,
    "evidence": [
      { "signal": "jsonld:Product", "weight": 0.95, "detail": "JSON-LD содержит Product с offers" },
      { "signal": "url:/catalog/<slug>", "weight": 0.6, "detail": "путь /catalog/ + один товарный сегмент" }
    ]
  },
  "blocks": [
    {
      "id": "b-001",
      "order": 1,
      "kind": "heading",
      "text": "Ноутбук Acme X1",
      "group": "Основное",
      "heading_level": 1,
      "payload": {},
      "source": { "method": "semantic", "selector": "main h1", "xpath": null },
      "confidence": 0.99
    },
    {
      "id": "b-006",
      "order": 6,
      "kind": "price",
      "text": "74 990 ₽",
      "group": "Цена и оплата",
      "payload": { "amount": "74990.00", "currency": "RUB", "price_role": "current" },
      "source": { "method": "structured", "selector": "[itemprop=price]", "xpath": null },
      "confidence": 0.97
    }
  ],
  "prices": [
    {
      "block_id": "b-006",
      "amount": "74990.00",
      "currency": "RUB",
      "raw": "74 990 ₽",
      "kind": "current",
      "label": "Цена",
      "confidence": 0.97
    }
  ],
  "contacts": [],
  "stats": {
    "nodes_total": 1240,
    "boilerplate_removed": 118,
    "blocks_extracted": 21,
    "blocks_deduped": 7,
    "blocks_final": 14
  },
  "warnings": []
}
```

Работа с данными у потребителя:

```python
import json
report = json.loads(open("report.json", encoding="utf-8").read())

print(report["classification"]["section"])          # Карточка товара
for b in report["blocks"]:
    print(b["kind"], "|", b["text"])

current = next(p for p in report["prices"] if p["kind"] == "current")
print(current["amount"], current["currency"])       # 74990.00 RUB
```

---

## 12. CLI и конфигурация

```bash
# базовый запуск: рядом появятся report.txt и report.json
uparse https://example.com/page

# явные пути и режим рендера
uparse https://example.com/page -o out/report.txt --json out/report.json --render auto

# показать, что и почему удалено (отладка)
uparse https://example.com/page --debug-removed out/removed.jsonl

# включить кнопки/действия в вывод
uparse https://example.com/page --include-controls

# библиотека
python -c "from universal_parser import parse_url; print(parse_url('https://example.com').to_text())"
```

`config/default.toml`:

```toml
[fetch]
timeout_s = 15
retries = 2
max_bytes = 5_000_000
respect_robots = true
user_agent = "UniversalParser/0.1 (+https://example.org/bot)"
render = "auto"          # auto | http | browser

[extract]
min_block_chars = 20
max_blocks = 2000
include_controls = false
dedupe = true
dedupe_similarity = 0.9

[boilerplate]
noise_threshold = 0.75
protect_main = true
min_blocks_before_fallback = 3

[classify]
min_confidence = 0.35

[output]
lang = "ru"
txt_width = 84
json = true
debug_removed = false
```

Правила «шума» (`config/boilerplate.ru.yml`) — расширяемый список токенов и паттернов:

```yaml
class_tokens:
  - menu
  - navbar
  - nav-
  - breadcrumb
  - sidebar
  - footer
  - header
  - cookie
  - banner
  - promo
  - advertising
  - social
  - share
  - pagination
  - pager
  - subscribe
  - modal
  - popup
tags: [nav, footer, aside]
url_patterns:
  - "/login"
  - "/cart"
  - "/search"
```

---

## 13. План разработки

| Этап | Содержание | Результат | Оценка |
|---|---|---|---|
| 0. Каркас | `pyproject.toml`, CLI-заглушка, модели `PageReport`, рендеры TXT/JSON на фикстуре | `uparse` запускается на локальном HTML, отчёт валиден | 1 д |
| 1. Загрузка | httpx, ретраи, кодировки, лимит байт, robots, тайминги, fallback Playwright (заглушка) | стабильно скачивает 95 % тестовых страниц | 1–2 д |
| 2. DOM и очистка | build, sanitize, locate, boilerplate + YAML-правила | меню/футер/баннеры исчезают, контент сохраняется | 3 д |
| 3. Блоки | headings/paragraphs/lists/key-value/tables, нормализация, дедупликация | линейный массив `ContentBlock` | 2 д |
| 4. Структура и спецданные | metadata, JSON-LD/microdata, цены, контакты, таблицы | цены и контакты в приоритете из структуры | 2 д |
| 5. Классификация | сигналы, веса, evidence, YAML `page_types` | 12+ типов разделов, объяснимость | 2 д |
| 6. Вывод и UX | группировка TXT, статистика, `--debug-removed`, коды ошибок | отчёт читается человеком | 1 д |
| 7. Качество | корпус 30–50 URL разных типов, разметка, метрики, тюнинг порогов | зафиксированные метрики в CI | 3–5 д |
| 8. Hardening | Playwright-рендер, обработка битого HTML, документация, упаковка | MVP ready | 2 д |

**Итого MVP: ~9–13 рабочих дней** (один разработчик; без учёта сбора большого корпуса сайтов).

Порядок важен: сначала каркас с моделями и рендерами (этап 0), чтобы видеть результат на каждом шаге; затем самое рискованное — очистка DOM (этап 2); классификация — после блоков, когда есть на чём строить признаки.

---

## 14. Тестирование и метрики

**Unit-тесты** (pytest) на мини-HTML: по 5–10 фикстур на каждый экстрактор (цены, телефоны, таблицы, JSON-LD, меню).

**Golden-тесты:** сохранённые страницы → эталонный `report.json`; сравнение с нормализацией (игнорируем `report_id`, `fetched_at`, `elapsed_ms`).

**Метрики на корпусе:**

| Метрика | Цель MVP |
|---|---|
| Доля страниц без ошибок | ≥ 90 % |
| Шум в TXT (строки меню/навигации) | ≤ 10 % строк |
| Полнота ключевых полей (title, цена, контакты — где есть) | ≥ 85 % |
| Точность цен (нет выдуманных) | ≥ 95 % |
| Время обработки | ≤ 3 с медиана |
| Память | ≤ 300 МБ |

**Fuzz-тесты:** случайный/битый HTML не должен приводить к исключению — только к отчёту с `warnings`.

**E2E:** локальный HTTP-сервер с фикстурами; сетевые тесты — отдельным маркером, не в CI по умолчанию.

**Ручная приёмка:** 10 реальных сайтов (магазин, новости, профиль, каталог, контакты, логин, корзина, лендинг, вики, SPA) — просмотр TXT.

---

## 15. Расширяемость

- **Языки.** Добавить `config/boilerplate.<lang>.yml` и подписи цен/контактов — код не меняется.
- **Профили домена (необязательно).** `config/profiles/example.com.yml` может задать `main_selector`, `remove_selectors`, `price_pattern`. Парсер использует их как подсказки, но не требует.
- **Плагины экстракторов.** Реестр `EXTRACTORS` + `register_extractor(fn)` для нестандартных данных (например, «курс валют», «расписание»).
- **Новые форматы вывода.** `render/markdown.py`, `render/csv.py` — по тому же `PageReport`.
- **Пакетная обработка.** `parse_urls([...])` с `asyncio`/пулом потоков и ограничением rate-limit — после MVP.

---

## 16. Ограничения, риски и правовые аспекты

| Риск | Митигация |
|---|---|
| SPA/JS-контент | `render=auto` → Playwright; ждать `networkidle`/селектор с таймаутом |
| Антибот, 403/429, Cloudflare | вежливый UA, rate-limit, ретраи с backoff; **не обходить** капчу/защиту; сообщать ошибку |
| Огромные страницы | лимит 5 МБ, `max_blocks`, обрезка с `warning` |
| Ложное удаление контента | защита `<main>/<article>`, пороги, fallback, `--debug-removed` |
| Ложная классификация | `confidence` + `evidence`, `OTHER` вместо выдумки |
| Противоречивые JSON-LD | приоритет структуре, но при конфликте с текстом — оба варианта + `warning` |
| Мультиязычность | lang-детект, словари ru/en, расширяемость |
| Верстка таблицами | отличать spec-таблицы от layout по link density и позиции |
| Изменения сайтов | эвристики не привязаны к вёрстке; golden-корпус в CI |

**Право и этика:** уважать `robots.txt` (флаг `respect_robots`), не превышать разумный rate-limit, не обходить авторизацию, paywall и капчу, не собирать персональные данные сверх явно опубликованных. Для массового сбора — согласование с ToS сайта.

---

## 17. Итог

Предложенная архитектура даёт универсальный парсер без селекторов под конкретные сайты:

- **раздел** определяется взвешенной моделью с объяснением (`evidence`);
- **адрес** и метаданные фиксируются в шапке;
- **полезная информация** извлекается как типизированные блоки в порядке чтения;
- **меню, навигация, футер, баннеры и кнопки действий** удаляются эвристиками и YAML-правилами;
- **внутренние данные** — строгая `PageReport`-модель с provenance и версией схемы, удобная для интеграций;
- **TXT** — готовый человекочитаемый отчёт, **JSON** — машинный формат того же отчёта.

Следующий шаг — реализовать этапы 0–2 (каркас, загрузка, очистка DOM) и проверить на 10 разнотипных страницах, после чего тюнить пороги на корпусе.
