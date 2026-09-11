"""One TOML table into one pydantic settings model, with a readable error.

Both packages keep their settings this way; the loading is the same, and
so is the error a person needs when a key in the file is wrong -- which
key, in which file -- rather than pydantic's report of a field.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

from pydantic import ValidationError
from pydantic_settings import BaseSettings


def read_table(path: Path, table: str) -> dict[str, Any]:
    """The named table of a TOML file, or its top level when there is none."""
    if not path.exists():
        return {}
    with path.open("rb") as file:
        data = cast(object, tomllib.load(file))
    if not isinstance(data, dict):
        return {}
    data_map = cast(Mapping[str, Any], data)
    section = data_map.get(table, data_map)
    if not isinstance(section, dict):
        return {}
    return dict(cast(Mapping[str, Any], section))


def build[SettingsT: BaseSettings](
    model: type[SettingsT],
    data: dict[str, Any],
    overrides: Mapping[str, Any] | None,
    config_file: Path,
) -> SettingsT:
    """The model from the file's data and any overrides, or a ValueError
    that names the key and the file."""
    if overrides:
        data.update({k: v for k, v in overrides.items() if v is not None})
    try:
        return model(**data)
    except ValidationError as exc:
        raise _settings_error(exc, config_file, model) from exc


def _settings_error(
    exc: ValidationError, config_file: Path, model: type[BaseSettings]
) -> ValueError:
    unknown = [
        str(error["loc"][0])
        for error in exc.errors()
        if error["type"] == "extra_forbidden" and error["loc"]
    ]
    if unknown:
        known = ", ".join(model.model_fields)
        return ValueError(
            f"Unknown setting(s) {', '.join(unknown)} in {config_file}. "
            f"Remove or rename them. Known settings: {known}"
        )
    return ValueError(f"Invalid settings in {config_file}:\n{exc}")
