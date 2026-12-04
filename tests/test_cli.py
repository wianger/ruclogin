from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from ruclogin import cli as cli_module
from ruclogin.auth import CookieCheck, SessionState
from ruclogin.cli import app
from ruclogin.paths import LoginPaths
from ruclogin.settings import load_settings


def _args(tmp_path: Path) -> list[str]:
    return ["--config-dir", str(tmp_path)]


def test_paths_command_lists_every_file_it_owns(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["paths", *_args(tmp_path)])
    assert result.exit_code == 0
    for expected in ["jw cookies", "jw storage_state", "jw profile"]:
        assert expected in result.output


def test_migrate_writes_a_config_once(tmp_path: Path) -> None:
    runner = CliRunner()
    first = runner.invoke(app, ["migrate", *_args(tmp_path)])
    second = runner.invoke(app, ["migrate", *_args(tmp_path)])
    assert first.exit_code == 0
    assert "Config written" in first.output
    assert "already exists" in second.output


def test_check_without_a_session_exits_nonzero(tmp_path: Path) -> None:
    """It must say what to do, not open a browser to fix it by itself."""
    result = CliRunner().invoke(app, ["check", *_args(tmp_path)])
    assert result.exit_code == 1
    assert "ruclogin login" in result.output


def test_check_reports_the_signed_in_user(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = LoginPaths.create(tmp_path)
    paths.ensure()
    paths.cookie_cache_path("jw").write_text(
        '{"SESSION": "s", "token": "t"}', encoding="utf-8"
    )

    async def signed_in(*_args: object, **_kwargs: object) -> CookieCheck:
        return CookieCheck(state=SessionState.VALID, message="Signed in as somebody")

    monkeypatch.setattr(cli_module, "check_cookies_detailed", signed_in)
    result = CliRunner().invoke(app, ["check", *_args(tmp_path)])

    assert result.exit_code == 0
    assert "Signed in as somebody" in result.output


def test_reset_clears_the_saved_session(tmp_path: Path) -> None:
    paths = LoginPaths.create(tmp_path)
    paths.ensure()
    cookies = paths.cookie_cache_path("jw")
    cookies.write_text('{"SESSION": "s", "token": "t"}', encoding="utf-8")

    result = CliRunner().invoke(app, ["reset", *_args(tmp_path)])

    assert result.exit_code == 0
    assert not cookies.exists()


def test_login_saves_the_browser_choice_before_signing_in(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_login(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(cli_module, "_login", no_login)
    result = CliRunner().invoke(app, ["login", "--browser", "edge", *_args(tmp_path)])

    assert result.exit_code == 0
    assert load_settings(LoginPaths.create(tmp_path)).browser == "msedge"


def test_login_rejects_an_unknown_browser(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app, ["login", "--browser", "netscape", *_args(tmp_path)]
    )
    assert result.exit_code != 0


def test_credentials_says_why_it_cannot_ask_without_a_terminal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A prompt with no terminal reaches EOF at once and aborts in one word.

    The same shape of bug as `rucourse collect` waiting on Enter: the fix is
    to say which of the two ways forward the user has, not to abort.
    """
    monkeypatch.delenv("RUCLOGIN_USERNAME", raising=False)
    monkeypatch.delenv("RUCLOGIN_PASSWORD", raising=False)

    result = CliRunner().invoke(
        app, ["credentials", "--config-dir", str(tmp_path)], input=""
    )

    assert result.exit_code == 1
    assert "No terminal" in result.output
    assert "RUCLOGIN_PASSWORD" in result.output


def test_credentials_can_be_set_from_the_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RUCLOGIN_USERNAME", "2021201212")
    monkeypatch.setenv("RUCLOGIN_PASSWORD", "hunter2")
    stored: dict[str, str] = {}

    def remember(name: str, password: str, **_kwargs: object) -> None:
        stored.update(username=name, password=password)

    monkeypatch.setattr(cli_module, "update_username_and_password", remember)

    result = CliRunner().invoke(app, ["credentials", "--config-dir", str(tmp_path)])

    assert result.exit_code == 0
    assert stored == {"username": "2021201212", "password": "hunter2"}
    # The password itself must not be echoed back at anyone.
    assert "hunter2" not in result.output


def _no_credentials(_paths: LoginPaths) -> tuple[str, str]:
    return ("", "")


async def _no_browser(*_args: object, **_kwargs: object) -> None:
    """The browser half has no business in a test about a prompt."""
    return


def test_login_asks_for_credentials_when_there_are_none(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A first run should not be a scavenger hunt for a second command.

    Signing in is the moment the user is already thinking about credentials,
    so that is where they are asked for -- skippably, because signing in by
    hand at the browser remains a perfectly good answer.
    """
    stored: dict[str, str] = {}

    def remember(name: str, password: str, **_kwargs: object) -> None:
        stored.update(username=name, password=password)

    monkeypatch.setattr(cli_module, "update_username_and_password", remember)
    monkeypatch.setattr(cli_module, "get_username_and_password", _no_credentials)
    monkeypatch.setattr(cli_module, "_has_a_terminal", lambda: True)
    monkeypatch.setattr(cli_module, "_login", _no_browser)

    result = CliRunner().invoke(
        app,
        ["login", "--config-dir", str(tmp_path)],
        input="2021201212\nhunter2\n",
    )

    assert result.exit_code == 0
    assert stored == {"username": "2021201212", "password": "hunter2"}


def test_login_takes_no_for_an_answer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enter at the prompt means "I will sign in at the browser, thanks"."""
    called: list[object] = []

    def remember(name: str, password: str, **_kwargs: object) -> None:
        called.append((name, password))

    monkeypatch.setattr(cli_module, "update_username_and_password", remember)
    monkeypatch.setattr(cli_module, "get_username_and_password", _no_credentials)
    monkeypatch.setattr(cli_module, "_has_a_terminal", lambda: True)
    monkeypatch.setattr(cli_module, "_login", _no_browser)

    result = CliRunner().invoke(
        app, ["login", "--config-dir", str(tmp_path)], input="\n"
    )

    assert result.exit_code == 0
    assert called == []


def test_a_missing_keyring_does_not_take_the_sign_in_down_with_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """There is no keyring on WSL or on a bare server, and it used to abort.

    Worse than aborting: it threw away the password that had just been typed
    and stopped the sign-in, when the browser behind the prompt would have
    worked perfectly well.
    """
    attempts: list[bool] = []

    def refuse_without_a_keyring(
        _name: str,
        _password: str,
        *,
        allow_plaintext_fallback: bool = False,
        **_kwargs: object,
    ) -> None:
        attempts.append(allow_plaintext_fallback)
        if not allow_plaintext_fallback:
            msg = "The system keyring is unavailable"
            raise RuntimeError(msg)

    monkeypatch.setattr(
        cli_module, "update_username_and_password", refuse_without_a_keyring
    )
    monkeypatch.setattr(cli_module, "get_username_and_password", _no_credentials)
    monkeypatch.setattr(cli_module, "_has_a_terminal", lambda: True)
    monkeypatch.setattr(cli_module, "_login", _no_browser)

    # Student number, password, then "no" to the config-file offer.
    result = CliRunner().invoke(
        app,
        ["login", "--config-dir", str(tmp_path)],
        input="2021201212\nhunter2\nn\n",
    )

    assert result.exit_code == 0, result.output
    assert "keyring" in result.output
    # Asked once, refused, and did not quietly write it anywhere.
    assert attempts == [False]
    assert "Traceback" not in result.output
