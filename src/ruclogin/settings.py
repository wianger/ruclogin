from enum import StrEnum
from typing import Any

import tomli_w
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .paths import LoginPaths, write_atomically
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
    browser: Browser = Browser.CHROMIUM

    # Unknown keys are errors: a misspelt or renamed key must not silently
    # leave its setting at the default.
    model_config = ConfigDict(extra="forbid")

    @field_validator("browser", mode="before")
    @classmethod
    def normalize_browser(cls, value: object) -> Browser:
        """Any case and spacing; the error in our words, not pydantic's."""
        try:
            return Browser(str(value).lower().strip())
        except ValueError:
            msg = "browser 只能是 " + "、".join(BROWSERS)
            raise ValueError(msg) from None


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
    # Only what differs from the defaults: a default written down would
    # outlive a change to it, and a removed setting would be left behind.
    data = settings.model_dump(mode="json", exclude_defaults=True)
    # Whole or not at all: cut short, it would take the password with it.
    write_atomically(paths.config_file, tomli_w.dumps({"login": data}))
