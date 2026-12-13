from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator

from .stealth import (
    DEFAULT_ACCEPT_LANGUAGE,
    DEFAULT_LOCALE,
    DEFAULT_TIMEZONE,
    DEFAULT_USER_AGENT,
)


class FetchConfig(BaseModel):
    timeout_s: float = 15.0
    retries: int = 2
    max_bytes: int = 5_000_000
    respect_robots: bool = True
    # A browser-like UA by default: sites treat "UniversalParser/0.1" as a bot.
    user_agent: str = DEFAULT_USER_AGENT
    render: Literal["auto", "http", "browser"] = "auto"
    verify_tls: bool = True

    # --- anti-bot / fingerprint settings ---
    # Send the same header set a real browser sends (Sec-Fetch-*, sec-ch-ua, ...).
    browser_headers: bool = True
    accept_language: str = DEFAULT_ACCEPT_LANGUAGE
    referer: str | None = None
    # curl_cffi TLS/HTTP2 impersonation target ("chrome", "firefox", "safari",
    # "chrome131", ...). Empty/None disables it and falls back to httpx.
    impersonate: str | None = "chrome"
    # Playwright stealth: hide navigator.webdriver and other CDP traces.
    stealth: bool = True
    headless: bool = True
    locale: str = DEFAULT_LOCALE
    timezone: str = DEFAULT_TIMEZONE
    # A persistent Chromium profile keeps cookies/clearance obtained after a
    # JavaScript challenge, so subsequent requests do not start from zero.
    browser_profile_dir: str | None = None
    # How long to wait for a JS challenge (Cloudflare/DDoS-Guard) to resolve.
    challenge_wait_s: float = 12.0

    @field_validator("impersonate", "referer", "browser_profile_dir", mode="before")
    @classmethod
    def _blank_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value


class ExtractConfig(BaseModel):
    min_block_chars: int = 20
    max_blocks: int = 2000
    include_controls: bool = False
    dedupe: bool = True
    dedupe_similarity: float = 0.9


class BoilerplateConfig(BaseModel):
    noise_threshold: float = 0.75
    protect_main: bool = True
    min_blocks_before_fallback: int = 3
    max_text_for_class_removal: int = 1200


class ClassifyConfig(BaseModel):
    min_confidence: float = 0.35


class OutputConfig(BaseModel):
    lang: str = "ru"
    txt_width: int = 84
    save_json: bool = Field(default=True, alias="json")
    debug_removed: bool = False

    model_config = {"populate_by_name": True}


class Config(BaseModel):
    fetch: FetchConfig = Field(default_factory=FetchConfig)
    extract: ExtractConfig = Field(default_factory=ExtractConfig)
    boilerplate: BoilerplateConfig = Field(default_factory=BoilerplateConfig)
    classify: ClassifyConfig = Field(default_factory=ClassifyConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)


@dataclass
class BoilerplateRules:
    tags: set[str] = field(default_factory=set)
    class_tokens: set[str] = field(default_factory=set)
    text_patterns: list[str] = field(default_factory=list)
    control_phrases: set[str] = field(default_factory=set)


@dataclass
class PageTypeRules:
    labels: dict[str, str] = field(default_factory=dict)
    jsonld_types: dict[str, list[str]] = field(default_factory=dict)
    url_patterns: dict[str, list[str]] = field(default_factory=dict)
    heading_keywords: dict[str, list[str]] = field(default_factory=dict)


def config_dir() -> Path:
    """User-editable config directory (optional)."""
    env = os.environ.get("UNIVERSAL_PARSER_CONFIG_DIR")
    if env:
        return Path(env)
    return Path.cwd() / "config"


def find_config_file(explicit: str | Path | None = None) -> Path | None:
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise FileNotFoundError(f"config file not found: {path}")
        return path
    candidate = config_dir() / "default.toml"
    return candidate if candidate.exists() else None


def load_config(path: str | Path | None = None) -> Config:
    target = find_config_file(path)
    if target is None:
        return Config()
    with target.open("rb") as fh:
        data = tomllib.load(fh)
    return Config.model_validate(data)


def _builtin_yaml(name: str) -> dict[str, Any]:
    try:
        ref = resources.files("universal_parser.rules").joinpath(name)
        with ref.open("r", encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}
    except (FileNotFoundError, ModuleNotFoundError):
        return {}


def _user_yaml(pattern: str) -> list[dict[str, Any]]:
    directory = config_dir()
    if not directory.is_dir():
        return []
    result: list[dict[str, Any]] = []
    for path in sorted(directory.glob(pattern)):
        with path.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
            if isinstance(data, dict):
                result.append(data)
    return result


def load_boilerplate_rules() -> BoilerplateRules:
    rules = BoilerplateRules()
    for name in ("boilerplate.ru.yml", "boilerplate.en.yml"):
        _merge_boilerplate(rules, _builtin_yaml(name))
    for data in _user_yaml("boilerplate*.yml"):
        _merge_boilerplate(rules, data)
    return rules


def _merge_boilerplate(rules: BoilerplateRules, data: dict[str, Any]) -> None:
    rules.tags.update(str(x).lower() for x in data.get("tags", []) or [])
    rules.class_tokens.update(str(x).lower() for x in data.get("class_tokens", []) or [])
    rules.text_patterns.extend(str(x).lower() for x in data.get("text_patterns", []) or [])
    rules.control_phrases.update(str(x).lower() for x in data.get("control_phrases", []) or [])


def load_page_type_rules() -> PageTypeRules:
    base = _builtin_yaml("page_types.yml")
    for data in _user_yaml("page_types*.yml"):
        base = _deep_merge(base, data)
    return PageTypeRules(
        labels={str(k): str(v) for k, v in (base.get("labels") or {}).items()},
        jsonld_types={
            str(k): [str(x).lower() for x in (v or [])]
            for k, v in (base.get("jsonld_types") or {}).items()
        },
        url_patterns={
            str(k): [str(x) for x in (v or [])]
            for k, v in (base.get("url_patterns") or {}).items()
        },
        heading_keywords={
            str(k): [str(x).lower() for x in (v or [])]
            for k, v in (base.get("heading_keywords") or {}).items()
        },
    )


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result
