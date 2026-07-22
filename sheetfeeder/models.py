"""Per-source row validation models, built dynamically from YAML config."""

from __future__ import annotations

from typing import Any, Optional, Type

from pydantic import BaseModel, ConfigDict, create_model

from sheetfeeder.config import SourceConfig

_TYPE_MAP: dict[str, type] = {"str": str, "float": float, "int": int, "bool": bool}


def build_row_model(source: SourceConfig) -> Type[BaseModel]:
    """Build a pydantic model that validates one scraped-and-cleaned row
    for this source, based on its `validation` block."""

    field_names = set(source.fields.keys())
    if source.link_discovery:
        field_names.add(source.link_discovery.field)

    required = set(source.validation.required)
    type_hints = source.validation.types

    fields: dict[str, Any] = {}
    for name in sorted(field_names):
        py_type = _TYPE_MAP.get(type_hints.get(name, "str"), str)
        if name in required:
            fields[name] = (py_type, ...)
        else:
            fields[name] = (Optional[py_type], None)

    model = create_model(
        f"{source.name.title().replace('_', '')}Row",
        __config__=ConfigDict(extra="allow"),
        **fields,
    )
    return model
