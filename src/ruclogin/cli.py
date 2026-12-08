import asyncio
import os
import sys
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table
from rich.text import Text

from .auth import (
    LoginSession,
    SessionState,
    WrongPasswordError,
    check_cookies_detailed,
)
from .credentials import (
    clear_credentials,
    update_username_and_password,
)
from .paths import LoginPaths
from .settings import Browser, load_settings, write_settings


class Domain(StrEnum):
    JW = "jw"
    V = "v"


# A choice, so a typo is refused before anything is saved or asked for.
DomainOption = Annotated[
    Domain,
    typer.Option(
        "--domain", case_sensitive=False, help="jw（教务系统）或 v（微人大）。"
    ),
]

# Set these to store credentials without a terminal to type them at.
USERNAME_VARIABLE = "RUCLOGIN_USERNAME"
PASSWORD_VARIABLE = "RUCLOGIN_PASSWORD"


def _has_a_terminal() -> bool:
    """Whether there is anyone to prompt.

    A prompt opened without one reaches EOF at once and exits saying only
    "Aborted.", so every prompt asks this first and explains itself instead.
    """
    return sys.stdin.isatty()


console = Console()
app = typer.Typer(
    help="登录人大的系统，并保存登录状态给其他工具使用。",
    add_completion=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _offer_to_store_credentials(paths: LoginPaths) -> None:
    """Ask for credentials once, if there are none and someone is there to ask.

    Skippable: signing in by hand in the browser still works.
    """
    settings = load_settings(paths)
    if (settings.username and settings.password) or not _has_a_terminal():
        return
    # A rejected password is forgotten, but the username it went with is kept.
    missing, skip = (
        ("密码", "学号直接回车保留原来的；密码直接回车跳过")
        if settings.username
        else ("学号和密码", "直接按回车可以跳过")
    )
    console.print(
        f"[bold]还没有保存{missing}。[/bold]保存后可以自动登录（包括识别验证码），"
        "运行中登录过期也能自动重新登录。\n"
        f"[dim]{skip}，改为在浏览器里手动登录。[/dim]"
    )
    _ask_for_credentials(paths)


def _ask_for_credentials(paths: LoginPaths) -> bool:
    """Prompt for both and save them. An empty answer saves nothing."""
    settings = load_settings(paths)
    name = typer.prompt(
        "学号", default=settings.username, show_default=bool(settings.username)
    )
    if not name:
        return False
    secret = typer.prompt("密码", hide_input=True, default="", show_default=False)
    if not secret:
        return False
    update_username_and_password(name, secret, paths=paths)
    return True


@app.command()
def login(
    domain: DomainOption = Domain.JW,
    trace: Annotated[
        bool,
        typer.Option(
            "--trace",
            help="保存 Playwright 跟踪记录，用于排查问题。"
            "记录里有你输入的密码，logout 会删除。",
        ),
    ] = False,
    browser: Annotated[
        Browser | None,
        typer.Option(
            "--browser",
            case_sensitive=False,
            help="用 Playwright 下载的哪个浏览器登录，默认 chromium。会保存下来。",
        ),
    ] = None,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="使用单独的状态目录。"),
    ] = None,
) -> None:
    """登录并保存登录状态。"""
    sign_in(
        LoginPaths.create(config_dir),
        domain=domain,
        trace=trace,
        browser=browser,
    )


def sign_in(
    paths: LoginPaths,
    *,
    domain: str = "jw",
    trace: bool = False,
    browser: Browser | None = None,
) -> None:
    """Everything `ruclogin login` does, for another CLI (`rucourse`) to reuse."""
    if browser:
        settings = load_settings(paths)
        settings.browser = browser
        write_settings(settings, paths)
    _offer_to_store_credentials(paths)
    asyncio.run(_login(paths, domain=domain, trace=trace))


@app.command()
def credentials(
    username: Annotated[
        str | None,
        typer.Option(
            "--username",
            help="学号。不填时读环境变量 RUCLOGIN_USERNAME，再没有就在终端里问。",
        ),
    ] = None,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="使用单独的状态目录。"),
    ] = None,
) -> None:
    """保存自动登录用的学号和密码。

    保存在只有你能读的配置文件里。
    """
    paths = LoginPaths.create(config_dir)
    name = username or os.environ.get(USERNAME_VARIABLE, "")
    password = os.environ.get(PASSWORD_VARIABLE, "")
    if not (name and password) and not _has_a_terminal():
        console.print(
            "[red]当前没有终端可以输入。[/red]请在终端里运行，或者设置环境变量 "
            f"{USERNAME_VARIABLE} 和 {PASSWORD_VARIABLE}。\n"
            "[dim]建议在终端里输入：用其他方式传密码，容易留在命令历史或日志里。[/dim]"
        )
        raise typer.Exit(1)
    name = name or typer.prompt("学号")
    password = password or typer.prompt("密码", hide_input=True)
    update_username_and_password(
        name,
        password,
        paths=paths,
    )
    console.print(f"已保存 [bold]{escape(name)}[/bold] 的学号和密码。")
    console.print(
        "[dim]之后 `ruclogin login` 会先尝试自动登录，不成功再打开浏览器。[/dim]"
    )


@app.command()
def paths(
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="使用单独的状态目录。"),
    ] = None,
) -> None:
    """显示登录状态和配置文件的位置。"""
    login_paths = LoginPaths.create(config_dir)
    browser = load_settings(login_paths).browser
    table = Table("项目", "路径")
    for name, path in [
        ("配置", login_paths.config_file),
        ("状态", login_paths.state_dir),
        ("日志", login_paths.log_dir),
        ("jw cookies", login_paths.cookie_cache_path("jw")),
        ("jw storage_state", login_paths.storage_state_path("jw")),
        ("jw profile", login_paths.browser_profile_dir("jw", browser)),
        ("v cookies", login_paths.cookie_cache_path("v")),
        ("v storage_state", login_paths.storage_state_path("v")),
        ("v profile", login_paths.browser_profile_dir("v", browser)),
    ]:
        # Text, not a string: a cell's string is read as markup.
        table.add_row(name, Text(str(path)))
    console.print(table)


@app.command()
def doctor(
    domain: DomainOption = Domain.JW,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="使用单独的状态目录。"),
    ] = None,
) -> None:
    """检查保存的登录状态是否还有效。"""
    paths = LoginPaths.create(config_dir)
    # Nothing saved is checked as nothing: expired, without going online.
    cookies = asyncio.run(LoginSession(paths=paths).saved_session(domain)) or {}
    result = asyncio.run(check_cookies_detailed(cookies, domain))
    if result.state is SessionState.UNREACHABLE:
        # "Sign in again" is the wrong advice when the check never got an
        # answer: the saved session was not given a chance to prove itself.
        console.print("[red]连不上服务器，没法检查登录状态，请检查网络后重试。[/red]")
        raise typer.Exit(2)
    if result.state is SessionState.EXPIRED:
        console.print("[red]未登录，请先运行 `ruclogin login`。[/red]")
        raise typer.Exit(1)
    # What the server says about the student, printed as it is.
    console.print(result.message or "登录状态有效。", markup=False)


@app.command("logout")
def logout_command(
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="使用单独的状态目录。"),
    ] = None,
) -> None:
    """删除保存的登录状态、浏览器数据、跟踪记录和学号密码。"""
    paths = LoginPaths.create(config_dir)
    LoginSession(paths=paths).logout()
    clear_credentials(paths)
    console.print("已删除登录状态、跟踪记录和学号密码。")


async def _login(paths: LoginPaths, *, domain: str, trace: bool) -> None:
    try:
        cookies = await LoginSession(paths=paths).interactive_login(
            domain=domain, trace=trace
        )
    except WrongPasswordError:
        # Typed at a prompt, so the new password stays out of shell history.
        if not _has_a_terminal():
            raise
        console.print("[red]学号或密码错误，[/red]请重新输入。")
        if not _ask_for_credentials(paths):
            # Sending the rejected password again only brings a lockout closer.
            msg = "没有输入新密码，已停止登录。"
            raise RuntimeError(msg) from None
        cookies = await LoginSession(paths=paths).interactive_login(
            domain=domain, trace=trace
        )
    check = await check_cookies_detailed(cookies, domain)
    if check.state is SessionState.EXPIRED:
        console.print(
            "[red]登录后服务器仍然说未登录，请重新运行 `ruclogin login`。[/red]"
        )
        raise typer.Exit(1)
    console.print(
        check.message or "已保存登录状态，但检查接口没有返回可用的信息。",
        markup=False,
    )


def print_error(exc: BaseException) -> None:
    """An error as it is: its text may hold brackets that are not markup."""
    console.print(Text(str(exc), style="red"))


# Failures a user can act on: a bad config file, an unreachable server, a
# browser that will not start. Not bugs.
EXPECTED_FAILURES = (ValueError, RuntimeError, OSError)


def entry_point() -> None:
    """Run the CLI, keeping actionable failures off the traceback path."""
    try:
        app()
    except EXPECTED_FAILURES as exc:
        print_error(exc)
        # SystemExit, not typer.Exit: outside Click's runtime a typer.Exit
        # escapes with a traceback.
        raise SystemExit(1) from None
