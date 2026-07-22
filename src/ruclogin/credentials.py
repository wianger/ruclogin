from __future__ import annotations

from contextlib import suppress

import keyring
from keyring.errors import KeyringError

from .paths import LoginPaths
from .settings import LoginSettings, load_settings, write_settings

SERVICE_NAME = "ruclogin"


def get_username_and_password(
    paths: LoginPaths | None = None,
    settings: LoginSettings | None = None,
) -> tuple[str, str]:
    paths = paths or LoginPaths.create()
    settings = settings or load_settings(paths)
    username = settings.username
    password = ""
    if username:
        try:
            password = keyring.get_password(SERVICE_NAME, username) or ""
        except KeyringError:
            password = ""
    return username, password or settings.password


def update_username_and_password(
    username: str = "",
    password: str = "",
    *,
    allow_plaintext_fallback: bool = False,
    paths: LoginPaths | None = None,
) -> None:
    paths = paths or LoginPaths.create()
    settings = load_settings(paths)
    if username:
        settings.username = username
    if password and settings.username:
        try:
            keyring.set_password(SERVICE_NAME, settings.username, password)
            settings.password = ""
        except KeyringError as exc:
            if not allow_plaintext_fallback:
                msg = (
                    "The system keyring is unavailable, so the password was not "
                    "saved. Configure a keyring, or pass "
                    "--allow-plaintext-password to store it in the config file."
                )
                raise RuntimeError(msg) from exc
            settings.password = password
    write_settings(settings, paths)


def clear_credentials(paths: LoginPaths | None = None) -> None:
    paths = paths or LoginPaths.create()
    settings = load_settings(paths)
    username = settings.username
    if username:
        with suppress(KeyringError):
            keyring.delete_password(SERVICE_NAME, username)
    settings.username = ""
    settings.password = ""
    write_settings(settings, paths)
