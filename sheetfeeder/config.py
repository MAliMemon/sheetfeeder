"""Loading and validating source YAML configs."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

SOURCES_DIR = Path(__file__).resolve().parent.parent / "sources"

DEFAULT_USER_AGENT = "SheetFeederBot/1.0 (+https://github.com/sheetfeeder/sheetfeeder)"


class FieldSpec(BaseModel):
    """Describes how to pull one output field out of an item element."""

    selector: str
    value_from: Literal["text", "attr"] = "text"
    attr: Optional[str] = None
    multiple: bool = False
    join_with: str = ", "

    @model_validator(mode="after")
    def attr_required_when_value_from_attr(self):
        if self.value_from == "attr" and not self.attr:
            raise ValueError("attr must be set when value_from == 'attr'")
        return self


class LinkDiscovery(BaseModel):
    """Discover a set of seed URLs from a page (e.g. category links) and
    attach a static context field (e.g. category name) to every item
    scraped underneath each discovered link."""

    selector: str
    field: str
    value_from: Literal["text", "attr"] = "text"
    attr: Optional[str] = None


class Pagination(BaseModel):
    next_selector: Optional[str] = None
    max_pages: int = 50


class ValidationRules(BaseModel):
    required: list[str] = Field(default_factory=list)
    types: dict[str, Literal["str", "float", "int", "bool"]] = Field(default_factory=dict)


class CleaningRules(BaseModel):
    price_fields: list[str] = Field(default_factory=list)
    rating_map: dict[str, int] = Field(default_factory=dict)
    rating_field: Optional[str] = None
    strip_fields: list[str] = Field(default_factory=list)


class SourceConfig(BaseModel):
    name: str
    description: str = ""
    engine: Literal["static", "playwright"] = "static"
    start_urls: list[str]
    user_agent: str = DEFAULT_USER_AGENT
    rate_limit_delay: float = 1.0
    max_retries: int = 3
    backoff_factor: float = 2.0
    concurrency: int = 1
    respect_robots: bool = True

    link_discovery: Optional[LinkDiscovery] = None
    item_selector: str
    pagination: Pagination = Field(default_factory=Pagination)
    fields: dict[str, FieldSpec]

    natural_key: list[str]
    sheet_tab: str

    validation: ValidationRules = Field(default_factory=ValidationRules)
    cleaning: CleaningRules = Field(default_factory=CleaningRules)

    @field_validator("natural_key")
    @classmethod
    def natural_key_non_empty(cls, v):
        if not v:
            raise ValueError("natural_key must contain at least one field name")
        return v

    @field_validator("start_urls")
    @classmethod
    def start_urls_non_empty(cls, v):
        if not v:
            raise ValueError("start_urls must contain at least one URL")
        return v


def load_source_file(path: Path) -> SourceConfig:
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    if not raw:
        raise ValueError(f"{path} is empty")
    return SourceConfig.model_validate(raw)


def load_all_sources(sources_dir: Path = SOURCES_DIR) -> dict[str, SourceConfig]:
    configs: dict[str, SourceConfig] = {}
    for path in sorted(sources_dir.glob("*.yaml")):
        cfg = load_source_file(path)
        configs[cfg.name] = cfg
    return configs


def load_source(name: str, sources_dir: Path = SOURCES_DIR) -> SourceConfig:
    for path in sorted(sources_dir.glob("*.yaml")):
        cfg = load_source_file(path)
        if cfg.name == name:
            return cfg
    raise FileNotFoundError(f"No source config named '{name}' found in {sources_dir}")
