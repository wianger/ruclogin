from pathlib import Path

import pytest
from typer.testing import CliRunner

from ruclogin import LoginSession, WrongPasswordError
from ruclogin import cli as cli_module
from ruclogin.auth import CookieCheck, SessionState
from ruclogin.cli import app
from ruclogin.credentials import forget_password, update_username_and_password
from ruclogin.paths import LoginPaths
from ruclogin.settings import load_settings


def _args(tmp_path: Path) -> list[str]:
    return ["--config-dir", str(tmp_path)]


def test_doctor_without_a_session_exits_nonzero(tmp_path: Path) -> None:
    """It must say what to do, not open a browser to fix it by itself."""
    result = CliRunner().invoke(app, ["doctor", *_args(tmp_path)])
    assert result.exit_code == 1
    assert "ruclogin login" in result.output


def test_logout_clears_the_saved_session(tmp_path: Path) -> None:
    paths = LoginPaths.create(tmp_path)
    paths.ensure()
    cookies = paths.cookie_cache_path("jw")
    cookies.write_text('{"SESSION": "s", "token": "t"}', encoding="utf-8")
    trace = paths.trace_path("ruclogin-jw")
    trace.write_bytes(b"password inside")
    kept = paths.log_dir / "rucourse.log"
    kept.write_text("log", encoding="utf-8")

    result = CliRunner().invoke(app, ["logout", *_args(tmp_path)])

    assert result.exit_code == 0
    assert not cookies.exists()
    assert not trace.exists()
    assert kept.exists()


def test_login_saves_the_browser_choice_before_signing_in(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_login(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(cli_module, "_login", no_login)
    result = CliRunner().invoke(
        app, ["login", "--browser", "Firefox", *_args(tmp_path)]
    )

    assert result.exit_code == 0
    assert load_settings(LoginPaths.create(tmp_path)).browser == "firefox"


def test_login_rejects_an_unknown_browser(tmp_path: Path) -> None:
    """Named as the option's mistake, with the choices -- not the config file's."""
    result = CliRunner().invoke(app, ["login", "--browser", "chrome", *_args(tmp_path)])
    assert result.exit_code == 2
    assert "chromium" in result.output
    assert "webkit" in result.output
    assert "设置有误" not in result.output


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

    result = CliRunner().invoke(app, ["credentials", *_args(tmp_path)], input="")

    assert result.exit_code == 1
    assert "没有终端" in result.output
    assert "RUCLOGIN_USERNAME" in result.output
    assert "RUCLOGIN_PASSWORD" in result.output

    # Only what is still missing is asked for.
    result = CliRunner().invoke(
        app, ["credentials", "--username", "2021201212", *_args(tmp_path)], input=""
    )
    assert result.exit_code == 1
    assert "RUCLOGIN_PASSWORD" in result.output
    assert "RUCLOGIN_USERNAME" not in result.output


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

    result = CliRunner().invoke(app, ["credentials", *_args(tmp_path)])

    assert result.exit_code == 0
    assert stored == {"username": "2021201212", "password": "hunter2"}
    # The password itself must not be echoed back at anyone.
    assert "hunter2" not in result.output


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
    monkeypatch.setattr(cli_module, "_has_a_terminal", lambda: True)
    monkeypatch.setattr(cli_module, "_login", _no_browser)

    result = CliRunner().invoke(
        app,
        ["login", *_args(tmp_path)],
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
    monkeypatch.setattr(cli_module, "_has_a_terminal", lambda: True)
    monkeypatch.setattr(cli_module, "_login", _no_browser)

    result = CliRunner().invoke(app, ["login", *_args(tmp_path)], input="\n")

    assert result.exit_code == 0
    assert called == []


def test_a_forgotten_password_is_asked_for_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The username survives a rejected password, and Enter keeps it."""
    paths = LoginPaths.create(tmp_path)
    update_username_and_password("2021201212", "wrong", paths=paths)
    forget_password("wrong", paths)
    monkeypatch.setattr(cli_module, "_has_a_terminal", lambda: True)
    monkeypatch.setattr(cli_module, "_login", _no_browser)

    result = CliRunner().invoke(app, ["login", *_args(tmp_path)], input="\n\n")

    assert result.exit_code == 0
    assert "还没有保存密码" in result.output
    assert "学号直接回车保留原来的" in result.output
    assert not load_settings(paths).password


def test_a_wrong_password_is_asked_for_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rejected password is asked for again here, and the new one saved."""
    paths = LoginPaths.create(tmp_path)
    update_username_and_password("2021201212", "old", paths=paths)
    tries: list[str] = []

    async def sign_in(self: LoginSession, **_kwargs: object) -> dict[str, str]:
        tries.append(load_settings(self.paths).password)
        if len(tries) == 1:
            raise WrongPasswordError
        return {"SESSION": "s", "token": "t"}

    async def accepted(*_args: object, **_kwargs: object) -> CookieCheck:
        return CookieCheck(SessionState.VALID, "已登录")

    monkeypatch.setattr(LoginSession, "interactive_login", sign_in)
    monkeypatch.setattr(cli_module, "check_cookies_detailed", accepted)
    monkeypatch.setattr(cli_module, "_has_a_terminal", lambda: True)

    result = CliRunner().invoke(app, ["login", *_args(tmp_path)], input="\nnew\n")

    assert result.exit_code == 0, result.output
    assert tries == ["old", "new"]
    assert "学号或密码错误" in result.output


def test_a_session_the_server_refuses_is_not_a_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Saved is not signed in: the server has the last word, as in `doctor`."""

    async def sign_in(*_args: object, **_kwargs: object) -> dict[str, str]:
        return {"SESSION": "s", "token": "t"}

    async def refused(*_args: object, **_kwargs: object) -> CookieCheck:
        return CookieCheck(SessionState.EXPIRED)

    monkeypatch.setattr(LoginSession, "interactive_login", sign_in)
    monkeypatch.setattr(cli_module, "check_cookies_detailed", refused)
    monkeypatch.setattr(cli_module, "_has_a_terminal", lambda: False)

    result = CliRunner().invoke(app, ["login", *_args(tmp_path)])

    assert result.exit_code == 1
    assert "仍然说未登录" in result.output
    assert "已保存登录状态" not in result.output


def test_an_empty_answer_after_a_wrong_password_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rejected password must not be sent a second time."""
    update_username_and_password("2021201212", "old", paths=LoginPaths.create(tmp_path))
    tries: list[object] = []

    async def sign_in(self: LoginSession, **_kwargs: object) -> dict[str, str]:
        tries.append(self)
        raise WrongPasswordError

    monkeypatch.setattr(LoginSession, "interactive_login", sign_in)
    monkeypatch.setattr(cli_module, "_has_a_terminal", lambda: True)

    result = CliRunner().invoke(app, ["login", *_args(tmp_path)], input="\n\n")

    assert result.exit_code == 1
    assert len(tries) == 1
    assert "没有输入新密码" in str(result.exception)


def test_an_error_is_printed_as_it_is(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Pydantic's "[type=..., input_value=...]" is not markup, and "[/x]" in an
    error must not crash the printing of it."""
    paths = LoginPaths.create(tmp_path)
    paths.ensure()
    paths.config_file.write_text(
        '[login]\nusername = "[/x]"\npassword = 1\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(cli_module.console, "width", 300)
    monkeypatch.setattr("sys.argv", ["ruclogin", "doctor", *_args(tmp_path)])

    with pytest.raises(SystemExit):
        cli_module.entry_point()

    assert (
        "[type=string_type, input_value=1, input_type=int]" in capsys.readouterr().out
    )


def test_a_wrong_password_is_answered_with_this_tools_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The library says what is wrong; which command fixes it is the CLI's."""

    async def refused(*_args: object, **_kwargs: object) -> dict[str, str]:
        raise WrongPasswordError

    monkeypatch.setattr(LoginSession, "interactive_login", refused)
    monkeypatch.setattr(cli_module, "_has_a_terminal", lambda: False)
    monkeypatch.setattr("sys.argv", ["ruclogin", "login", *_args(tmp_path)])

    with pytest.raises(SystemExit):
        cli_module.entry_point()

    out = capsys.readouterr().out
    assert "学号或密码错误" in out
    assert "ruclogin credentials" in out


def test_doctor_prints_what_the_server_says_as_it_is(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = LoginPaths.create(tmp_path / "[/x]")
    paths.ensure()
    paths.cookie_cache_path("jw").write_text(
        '{"SESSION": "s", "token": "t"}', encoding="utf-8"
    )

    async def signed_in(*_args: object, **_kwargs: object) -> CookieCheck:
        return CookieCheck(state=SessionState.VALID, message="已登录：[b]某人[/x]")

    monkeypatch.setattr(cli_module, "check_cookies_detailed", signed_in)
    result = CliRunner().invoke(app, ["doctor", "--config-dir", str(tmp_path / "[/x]")])

    assert result.exit_code == 0
    assert "已登录：[b]某人[/x]" in result.output


def test_an_unknown_domain_is_refused_before_anything_is_asked(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app,
        [
            "login",
            "--domain",
            "foo",
            "--browser",
            "firefox",
            "--config-dir",
            str(tmp_path),
        ],
        input="2021201212\nhunter2\n",
    )

    assert result.exit_code == 2
    assert "学号" not in result.output
    assert not LoginPaths.create(tmp_path).config_file.exists()
