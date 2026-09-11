from __future__ import annotations

from typing import Any

import tomli_w
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .paths import LoginPaths, restrict_to_owner
from .toml_settings import build, read_table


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


def load_settings(
    paths: LoginPaths | None = None,
    overrides: dict[str, Any] | None = None,
) -> LoginSettings:
    paths = paths or LoginPaths.create()
    paths.ensure()
    data = read_table(paths.config_file, "login")
    return build(LoginSettings, data, overrides, paths.config_file)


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
