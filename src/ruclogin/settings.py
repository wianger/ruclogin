from __future__ import annotations

import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import tomli_w
from pydantic import Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .paths import LoginPaths, restrict_to_owner


class LoginSettings(BaseSettings):
    username: str = ""
    password: str = Field(default="", repr=False)
    browser: str = "chromium"
    headless: bool = False
    login_timeout_seconds: int = 300
    check_timeout_seconds: float = 15.0

    # An unknown key is an error, not something to skip past. Ignoring one
    # means a config file that says `gap = 3` after a rename keeps its default
    # of 5 in silence, and the only symptom is a round that opens at the wrong
    # minute -- days later, in the dark, on the one night it mattered.
    model_config = SettingsConfigDict(
        env_prefix="RUCLOGIN_",
        extra="forbid",
    )

    @field_validator("browser")
    @classmethod
    def normalize_browser(cls, value: str) -> str:
        browser = value.lower().strip()
        aliases = {
            "chromium": "chromium",
            "chrome": "chrome",
            "google-chrome": "chrome",
            "edge": "msedge",
            "msedge": "msedge",
        }
        if browser not in aliases:
            msg = "browser must be one of: chromium, chrome, msedge"
            raise ValueError(msg)
        return aliases[browser]


def _read_toml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("rb") as file:
        data = cast(object, tomllib.load(file))
    if not isinstance(data, dict):
        return {}
    data_map = cast(Mapping[str, Any], data)
    login_data = data_map.get("login", data_map)
    if not isinstance(login_data, dict):
        return {}
    return dict(cast(Mapping[str, Any], login_data))


def load_settings(
    paths: LoginPaths | None = None,
    overrides: dict[str, Any] | None = None,
) -> LoginSettings:
    paths = paths or LoginPaths.create()
    paths.ensure()
    data = _read_toml(paths.config_file)
    if overrides:
        data.update(
            {key: value for key, value in overrides.items() if value is not None}
        )
    try:
        return LoginSettings(**data)
    except ValidationError as exc:
        raise _settings_error(exc, paths.config_file) from exc


def _settings_error(exc: ValidationError, config_file: Path) -> ValueError:
    """Say which key is wrong and where it lives, not just that one is."""
    unknown = [
        str(error["loc"][0])
        for error in exc.errors()
        if error["type"] == "extra_forbidden" and error["loc"]
    ]
    if unknown:
        known = ", ".join(LoginSettings.model_fields)
        return ValueError(
            f"Unknown setting(s) {', '.join(unknown)} in {config_file}. "
            f"Remove or rename them. Known settings: {known}"
        )
    return ValueError(f"Invalid settings in {config_file}:\n{exc}")


def write_settings(settings: LoginSettings, paths: LoginPaths | None = None) -> None:
    paths = paths or LoginPaths.create()
    paths.ensure()
    data = settings.model_dump()
    if not data.get("password"):
        data.pop("password", None)
    with paths.config_file.open("wb") as file:
        tomli_w.dump({"login": data}, file)
    # May hold a plaintext password when no keyring is available.
    restrict_to_owner(paths.config_file)


def migrate_settings(paths: LoginPaths | None = None) -> bool:
    paths = paths or LoginPaths.create()
    paths.ensure()
    if paths.config_file.exists():
        return False
    write_settings(LoginSettings(), paths)
    return True
