# Universal Parser

Универсальный парсер веб-страниц: по URL строит текстовый отчёт с разделом страницы,
адресом и полезной информацией — без меню, навигации, футера, cookie-баннеров и
кнопок действий. Дополнительно сохраняет машиночитаемый JSON.

```
URL → загрузка → HTML → JSON-LD/метаданные → классификация →
очистка DOM → поиск основного контента → удаление «шума» →
блоки → цены/контакты → валидация PageReport → TXT + JSON
```

Главный принцип — **никаких селекторов под конкретный сайт**. Используются
семантика тегов, плотность ссылок, словари классов, Schema.org/JSON-LD,
OpenGraph, эвристики цены/контактов и структура DOM.

## Установка

Требуется Python 3.11+ (проект проверен на 3.14).

```powershell
python -m pip install -e .
```

Опционально — рендеринг SPA через Playwright:

```powershell
python -m pip install -e ".[browser]"
python -m playwright install chromium
```

Для сайтов с антиботом (Cloudflare, Akamai, DataDome и т. п.) рекомендуется
подмена TLS/HTTP2-отпечатка через `curl_cffi`:

```powershell
python -m pip install -e ".[impersonate]"
```

Всё сразу (Playwright + `curl_cffi` + HTTP/2) ставится extra-зависимостью
`stealth`:

```powershell
python -m pip install -e ".[stealth]"
python -m playwright install chromium
```

## Быстрый старт (CLI)

```powershell
uparse https://example.com -o report.txt --json report.json
```

Или без установки консольной команды:

```powershell
python -m universal_parser https://example.com -o report.txt
```

> Если команда `uparse` не найдена (на Windows каталог `Scripts` может быть не
> добавлен в `PATH`), используйте `python -m universal_parser ...` или добавьте
> каталог `...\Python\...\Scripts` в `PATH`.

Основные опции:

| Опция | Назначение |
|---|---|
| `-o, --output PATH` | путь к TXT-отчёту (по умолчанию `report_<host>_<time>.txt`) |
| `--json PATH` | дополнительно сохранить JSON |
| `--render auto\|http\|browser` | режим загрузки; `browser` требует Playwright |
| `--impersonate BROWSER` | TLS-отпечаток `curl_cffi` (`chrome`, `firefox`, `safari`, …) |
| `--user-agent UA` | переопределить User-Agent |
| `--headful` | показать окно браузера (Playwright) |
| `--no-stealth` | отключить антидетект-патчи Playwright |
| `--browser-profile-dir PATH` | постоянный профиль Chromium (сохраняет cookies после проверки) |
| `--challenge-wait SECONDS` | сколько ждать прохождения JS-проверки антибота |
| `--include-controls` | добавить кнопки/действия в отдельную группу |
| `--debug-removed PATH` | JSONL со всеми удалёнными узлами (для настройки эвристик) |
| `--config PATH` | альтернативный TOML-конфиг |
| `--timeout SECONDS` | таймаут HTTP |
| `--ignore-robots` | не проверять `robots.txt` |
| `--quiet` | не печатать отчёт в консоль |

Примеры отчётов лежат в `samples/`:

- `product_page.txt` / `.json` — карточка товара;
- `category_page.*` — каталог: название и цена каждой карточки рядом;
- `article_page.*` — статья/новость;
- `profile_page.*` — профиль пользователя;
- `login_page.*` — вход/авторизация;
- `home_page.*` — главная;
- `example_com.*`, `books_product.*`, `books_category.*`, `wiki_article.*`,
  `python_about.*`, `countries_list.*`, `httpbin_article.*` — отчёты по реальным
  сайтам.

## Антибот-защита: как парсер выглядит как браузер

Сайты проверяют не одну подпись, а набор сигналов: TLS/JA3-JA4 и HTTP/2
отпечаток, заголовки `Sec-Fetch-*`/`sec-ch-ua` вместе с User-Agent, наличие
`navigator.webdriver` у headless-браузера и cookies, оставленные JS-проверкой.
Парсер закрывает эти слои по умолчанию:

1. **Браузерные заголовки.** Вместо `UniversalParser/0.1` отправляется
   актуальный Chrome UA, `Accept`, `Accept-Language`, `Sec-Fetch-*`, `Priority`
   и согласованные `sec-ch-ua*`. Управляется `[fetch] browser_headers`,
   `accept_language`, `referer`, `user_agent`.
2. **TLS/HTTP2-отпечаток.** Если установлен `curl_cffi`, запрос имитирует
   реальный браузер на уровне TLS (`impersonate = "chrome"`). Без пакета
   используется обычный httpx — код продолжает работать.
3. **Playwright-stealth.** Скрывается `navigator.webdriver`, подменяются
   `languages`, `plugins`, `chrome.runtime`, выставляются согласованные
   viewport/locale/timezone и отключаются флаги автоматизации.
4. **Ожидание JS-проверки.** После навигации парсер ждёт до
   `challenge_wait_s` секунд, пока Cloudflare/DDoS-Guard/Avito firewall
   пропустит браузер.
5. **Постоянный профиль.** `--browser-profile-dir .browser-profile` сохраняет
   cookies и clearance между запусками, поэтому повторные запросы не проходят
   проверку заново.
6. **Детект и эскалация.** В режиме `auto` страница-заглушка
   (`Just a moment…`, `cf_chl_opt`, `DDoS-Guard`, `Access Denied`,
   `Нужна небольшая проверка браузера`, HTTP 403/429) распознаётся, и загрузка
   автоматически повторяется через браузер.

```powershell
# TLS-отпечаток Chrome для HTTP-загрузки
uparse https://site.example/page --impersonate chrome

# Полный браузерный рендер с сохранением cookies после проверки
uparse https://site.example/page --render browser --browser-profile-dir .browser-profile

# Если браузер упирается в ручную проверку: один раз пройти её в окне
uparse https://site.example/page --render browser --headful --challenge-wait 30 --browser-profile-dir .browser-profile

# Диагностика: видно, какая именно защита сработала
uparse https://site.example/page --render auto
```

Если защита всё же не пройдена, в `warnings` отчёта и в stderr появляется
строка `anti-bot challenge detected: <cloudflare|ddos-guard|avito-firewall|waf|...>`
и подсказка, что включить. Текст самой заглушки («проверка браузера», «напишите
в поддержку») в блоки отчёта не попадает. Парсер **не решает капчи, не обходит
paywall и не игнорирует robots.txt**; при непреодолимой проверке он честно
сообщает об этом.

## Python API

```python
from universal_parser import parse_url, parse_html

report = parse_url("https://example.com/page")

print(report.classification.type)      # PageType.PRODUCT / ARTICLE / ...
print(report.classification.section)   # «Карточка товара»
print(report.classification.confidence)
print(report.to_text())
print(report.to_json())
```

Разбор уже загруженного HTML (удобно для тестов и пайплайнов):

```python
from universal_parser import parse_html

report = parse_html(html, "https://example.com/page")
for block in report.blocks:
    print(block.id, block.kind, block.group, block.text)
```

Диагностика удалённых узлов:

```python
from universal_parser import parse_url, ParseDebug

debug = ParseDebug()
report = parse_url(url, debug=debug)
for node in debug.removed:
    print(node["reason"], node["selector"], node["text"])
```

## Формат TXT-отчёта

1. **Шапка**: раздел, код типа, уверенность, адрес, title, description, сайт,
   язык, время загрузки, HTTP-статус, размер и время ответа.
2. **Группы блоков**:
   - `ОСНОВНОЕ` — заголовки, описание, списки, карточки каталога;
   - `ЦЕНА И ОПЛАТА` — цена, старая цена, скидка, наличие, оплата, доставка;
   - `ХАРАКТЕРИСТИКИ` — таблицы и пары «ключ — значение»;
   - `КОНТАКТЫ` — телефоны, e-mail, адреса;
   - `ОТЗЫВЫ` — отзывы, если размечены заголовком;
   - `КНОПКИ И ДЕЙСТВИЯ` — только с `--include-controls`;
   - `ПРОЧЕЕ` — всё остальное.
3. **Итоги**: число блоков, удалённых узлов и дубликатов, версия и версия схемы.

На страницах-каталогах, поиска и главной цены **не** выносятся в отдельную группу:
название, ссылка и цена каждой карточки остаются рядом, в порядке страницы. Если у
элемента есть цена, парсер сохраняет название товара в `text` и ссылку в
`payload.url` (в TXT — строкой `Ссылка:`); цены читаются из отдельных узлов, чтобы
соседние числа не склеивались (`Наушники Pro 2` + `503 ₽`, а не `2 503 ₽`).

## JSON и модель данных

`PageReport` — строгая pydantic-модель (`extra="forbid"`), схема `1.0`.
Ключевые поля:

- `report_id`, `url`, `fetched_at`, `schema_version`;
- `fetch` — исходный/финальный URL, HTTP-статус, content-type, размер, время, рендерер;
- `classification` — `section`, `type`, `confidence`, `evidence` (какие сигналы сработали; у каждого есть `page_type`, `signal`, `weight`, `detail`);
- `meta` — title, description, canonical, lang, site_name, h1, OpenGraph, JSON-LD-типы;
- `blocks` — канонический линейный отчёт: `id`, `order`, `kind`, `text`, `group`,
  `heading_level`, `payload`, `source`, `confidence`; в `payload` карточки товара
  есть `amount`, `currency`, `price_role` и `url` (ссылка на товар);
- `prices` — индекс цен: `block_id`, `amount`, `currency`, `raw`, `kind`, `label`;
- `contacts` — индекс контактов: `block_id`, `type`, `value`, `raw`;
- `structured_data` — исходные JSON-LD-объекты;
- `stats`, `warnings`.

Типы блоков: `heading`, `paragraph`, `list_item`, `key_value`, `table`, `price`,
`contact`, `quote`, `control`.
Виды цен: `current`, `old`, `discount`, `delivery`, `other`.
Типы контактов: `phone`, `email`, `address`, `social`, `other`.

Каждый блок хранит происхождение (`source.method`, CSS-путь и XPath) и
`confidence`, поэтому сторонний программист видит, откуда взялась строка.

Получить JSON Schema:

```powershell
python -c "import json; from universal_parser.model.serialization import json_schema; print(json.dumps(json_schema(), ensure_ascii=False, indent=2))"
```

## Структура проекта

```
src/universal_parser/
  model/        PageReport и строгие модели, сериализация
  fetch/        httpx/curl_cffi-загрузка, браузерный отпечаток, Playwright
  stealth.py    браузерные заголовки, профили, детект антибот-заглушек
  dom/          построение дерева, очистка, поиск контента, удаление «шума»
  extract/      метаданные, JSON-LD, блоки, таблицы, цены, контакты
  classify/     сигналы и взвешенная классификация типа страницы
  render/       TXT- и JSON-рендеринг
  rules/        встроенные YAML-правила (RU/EN)
  config.py     TOML-конфиг и загрузка правил
  pipeline.py   оркестратор parse_url / parse_html
  cli.py        команда uparse
tests/          pytest: фикстуры страниц, классификация, цены, JSON, CLI
samples/        примеры TXT/JSON
config/         пользовательский default.toml
```

### Как принимаются решения

- **Классификация** — взвешенная комбинация JSON-LD-типов, URL-паттернов,
  OpenGraph, полей формы (password → login), количества карточек, цены/наличия,
  заголовков и статуса 404/410. Уверенность < 0.35 → «Другая страница».
- **Очистка** — удаляются `script/style/noscript/iframe`, скрытые элементы,
  `nav/footer/aside`, меню, хлебные крошки, cookie-баннеры, пагинация, соцкнопки;
  блоки с высокой плотностью ссылок отбрасываются, но карточки товаров защищены
  наличием цены, изображения или микроразметки.
- **Основной контент** — `main`/`article`, иначе лучший `div/section` по тексту,
  абзацам, запятым и плотности ссылок, иначе `body`.
- **Цены** — регулярные выражения для ₽/руб./$/€/₸/₴/£ и др., плюс JSON-LD
  `Offer`/`AggregateOffer`; поддержаны старая цена и скидка.
- **Контакты** — `tel:`/`mailto:`, микроразметка, JSON-LD, телефоны/e-mail в тексте.

## Конфигурация

`config/default.toml`:

```toml
[fetch]
timeout_s = 15
retries = 2
max_bytes = 5000000
respect_robots = true
user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 ... Chrome/131.0.0.0 Safari/537.36"
render = "auto"
verify_tls = true

# антибот / отпечаток браузера
browser_headers = true
accept_language = "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"
impersonate = "chrome"        # TLS-отпечаток curl_cffi; пусто — выключено
stealth = true
headless = true
locale = "ru-RU"
timezone = "Europe/Moscow"
# browser_profile_dir = ".browser-profile"
challenge_wait_s = 12

[extract]
min_block_chars = 20
include_controls = false

[boilerplate]
noise_threshold = 0.75

[classify]
min_confidence = 0.35

[output]
lang = "ru"
txt_width = 84
```

Правила «шума», управляющих фраз и URL/заголовочных паттернов лежат в
`src/universal_parser/rules/*.yml`. Пользовательские файлы
`config/boilerplate*.yml` и `config/page_types*.yml` дополняют встроенные.
Каталог конфига можно задать через `UNIVERSAL_PARSER_CONFIG_DIR`.

## Тесты

```powershell
python -m pytest -q
```

Покрыто: карточка товара, каталог (цена рядом с названием), карточки листинга
(название + ссылка + цена, в том числе разбитые по `<span>`), статья, профиль,
вход, главная, JSON-roundtrip, разбор цен (включая `$1,299.00` и `€1.299,00`),
удаление «шума», сбор диагностики, CLI на локальном HTTP-сервере,
`--include-controls`, строки «ключ — значение» через `<br>`, повторяющиеся
карточки в списке и длинные текстовые страницы.

## Ограничения

- Парсер не решает капчи и не обходит paywall; для JS-проверок антибота есть
  браузерный рендер, stealth и ожидание прохождения проверки.
- Сильно JS-зависимые страницы требуют `--render browser` и установленного
  Playwright; по умолчанию используется быстрый HTTP.
- Универсальные эвристики не гарантируют 100 % точности на любой вёрстке;
  для сложных случаев есть `--debug-removed`, provenance и confidence.
- Соблюдайте `robots.txt`, условия сайта и законодательство; по умолчанию
  проверка `robots.txt` включена.
- `structured_data` хранит исходные JSON-LD-объекты; вложенные сущности
  (автор статьи, offer) не используются как самостоятельные сигналы типа страницы.
