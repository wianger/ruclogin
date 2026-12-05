from __future__ import annotations

from .paths import LoginPaths
from .settings import LoginSettings, load_settings, write_settings


def get_username_and_password(
    paths: LoginPaths | None = None,
    settings: LoginSettings | None = None,
) -> tuple[str, str]:
    settings = settings or load_settings(paths)
    return settings.username, settings.password


def update_username_and_password(
    username: str = "", password: str = "", *, paths: LoginPaths | None = None
) -> None:
    """Save either or both, in a config file only its owner can read."""
    settings = load_settings(paths)
    settings.username = username or settings.username
    settings.password = password or settings.password
    write_settings(settings, paths)


def clear_credentials(paths: LoginPaths | None = None) -> None:
    settings = load_settings(paths)
    settings.username = settings.password = ""
    write_settings(settings, paths)


def forget_password(rejected: str, paths: LoginPaths | None = None) -> bool:
    """Drop the saved password if it is the one the page just rejected.

    Kept, it would be submitted again on every later sign-in, and enough
    wrong passwords lock the account.
    """
    settings = load_settings(paths)
    if not rejected or settings.password != rejected:
        return False
    settings.password = ""
    write_settings(settings, paths)
    return True
