from __future__ import annotations

from enum import StrEnum
from typing import Any

import tomli_w
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .paths import LoginPaths, restrict_to_owner
from .toml_settings import build, read_table


class Browser(StrEnum):
    """Only browsers Playwright downloads itself: their versions always match it."""

    CHROMIUM = "chromium"
    FIREFOX = "firefox"
    WEBKIT = "webkit"


BROWSERS = tuple(Browser)


class LoginSettings(BaseModel):
    username: str = ""
    password: str = Field(default="", repr=False)
    browser: str = "chromium"
    login_timeout_seconds: int = 300
    check_timeout_seconds: float = 15.0

    # Unknown keys are errors: a misspelt or renamed key must not silently
    # leave its setting at the default.
    model_config = ConfigDict(extra="forbid")

    @field_validator("browser")
    @classmethod
    def normalize_browser(cls, value: str) -> str:
        browser = value.lower().strip()
        if browser not in BROWSERS:
            msg = "browser 只能是 " + "、".join(BROWSERS)
            raise ValueError(msg)
        return browser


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
    # Owner-only before the password goes in, not after.
    paths.config_file.touch(mode=0o600)
    restrict_to_owner(paths.config_file)
    paths.config_file.write_text(tomli_w.dumps({"login": data}), encoding="utf-8")
