from __future__ import annotations

from pathlib import Path

import pytest
from keyring.errors import KeyringError

from ruclogin import credentials as credentials_module
from ruclogin.credentials import (
    clear_credentials,
    get_username_and_password,
    update_username_and_password,
)
from ruclogin.paths import LoginPaths
from ruclogin.settings import load_settings


class FakeKeyring:
    def __init__(self, *, working: bool = True) -> None:
        self.working = working
        self.store: dict[tuple[str, str], str] = {}

    def set_password(self, service: str, username: str, password: str) -> None:
        if not self.working:
            raise KeyringError("no backend")
        self.store[service, username] = password

    def get_password(self, service: str, username: str) -> str | None:
        if not self.working:
            raise KeyringError("no backend")
        return self.store.get((service, username))

    def delete_password(self, service: str, username: str) -> None:
        if not self.working:
            raise KeyringError("no backend")
        self.store.pop((service, username), None)


@pytest.fixture
def keyring(monkeypatch: pytest.MonkeyPatch) -> FakeKeyring:
    fake = FakeKeyring()
    monkeypatch.setattr(credentials_module, "keyring", fake)
    return fake


def test_password_goes_to_the_keyring_not_the_config_file(
    tmp_path: Path,
    keyring: FakeKeyring,
) -> None:
    paths = LoginPaths.create(tmp_path)
    update_username_and_password("student", "hunter2", paths=paths)

    assert keyring.store[("ruclogin", "student")] == "hunter2"
    assert "hunter2" not in paths.config_file.read_text(encoding="utf-8")
    assert get_username_and_password(paths) == ("student", "hunter2")


def test_no_keyring_refuses_to_write_the_password_in_the_clear(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The README promises this; without a test it is only a promise."""
    monkeypatch.setattr(credentials_module, "keyring", FakeKeyring(working=False))
    paths = LoginPaths.create(tmp_path)

    with pytest.raises(RuntimeError, match="allow-plaintext-password"):
        update_username_and_password("student", "hunter2", paths=paths)

    # Nothing was written at all, so there is nothing to leak.
    assert not paths.config_file.exists()
    assert load_settings(paths).password == ""


def test_plaintext_fallback_only_when_it_is_asked_for(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(credentials_module, "keyring", FakeKeyring(working=False))
    paths = LoginPaths.create(tmp_path)

    update_username_and_password(
        "student", "hunter2", allow_plaintext_fallback=True, paths=paths
    )

    assert load_settings(paths).password == "hunter2"


def test_clearing_removes_both_the_keyring_entry_and_the_username(
    tmp_path: Path,
    keyring: FakeKeyring,
) -> None:
    paths = LoginPaths.create(tmp_path)
    update_username_and_password("student", "hunter2", paths=paths)

    clear_credentials(paths)

    assert keyring.store == {}
    assert get_username_and_password(paths) == ("", "")


def test_a_broken_keyring_does_not_break_reading(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = LoginPaths.create(tmp_path)
    update_username_and_password("student", paths=paths)
    monkeypatch.setattr(credentials_module, "keyring", FakeKeyring(working=False))

    assert get_username_and_password(paths) == ("student", "")


def test_an_unknown_login_key_is_an_error(tmp_path: Path) -> None:
    paths = LoginPaths.create(tmp_path)
    paths.ensure()
    paths.config_file.write_text("[login]\nbrowsers = 'chrome'\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown setting") as caught:
        load_settings(paths)
    assert "browsers" in str(caught.value)
