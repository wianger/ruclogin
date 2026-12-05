from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from .auth import (
    CookieCheck,
    LoginSession,
    SessionState,
    WrongPasswordError,
    check_cookies_async,
    check_cookies_detailed,
)
from .credentials import (
    clear_credentials,
    get_username_and_password,
    update_username_and_password,
)
from .paths import LoginPaths
from .settings import load_settings, write_settings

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
    invoke_without_command=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _show_paths(paths: LoginPaths) -> None:
    table = Table("项目", "路径")
    table.add_row("配置", str(paths.config_file))
    table.add_row("状态", str(paths.state_dir))
    table.add_row("日志", str(paths.log_dir))
    table.add_row("jw cookies", str(paths.cookie_cache_path("jw")))
    table.add_row("jw storage_state", str(paths.storage_state_path("jw")))
    table.add_row("jw profile", str(paths.browser_profile_dir("jw")))
    table.add_row("v cookies", str(paths.cookie_cache_path("v")))
    table.add_row("v storage_state", str(paths.storage_state_path("v")))
    table.add_row("v profile", str(paths.browser_profile_dir("v")))
    console.print(table)


def _offer_to_store_credentials(paths: LoginPaths) -> None:
    """Ask for credentials once, if there are none and someone is there to ask.

    Signing in needs them, and a first run should not be a scavenger hunt for a
    second command: this is the moment the user is already thinking about
    signing in. Skippable, because signing in by hand at the browser remains a
    perfectly good answer.
    """
    username, password = get_username_and_password(paths)
    if (username and password) or not _has_a_terminal():
        return
    console.print(
        "[bold]还没有保存学号和密码。[/bold]保存后可以自动登录（包括识别验证码），"
        "运行中登录过期也能自动重新登录。\n"
        "[dim]直接按回车可以跳过，改为在浏览器里手动登录。[/dim]"
    )
    _ask_for_credentials(paths)


def _ask_for_credentials(paths: LoginPaths) -> None:
    """Prompt for both and save them. An empty answer saves nothing."""
    settings = load_settings(paths)
    name = typer.prompt(
        "学号", default=settings.username, show_default=bool(settings.username)
    )
    if not name:
        return
    secret = typer.prompt("密码", hide_input=True, default="", show_default=False)
    if not secret:
        return
    update_username_and_password(name, secret, paths=paths)


@app.command()
def login(
    domain: Annotated[
        str, typer.Option("--domain", help="jw（教务系统）或 v（微人大）。")
    ] = "jw",
    trace: Annotated[
        bool,
        typer.Option(
            "--trace",
            help="保存 Playwright 跟踪记录，用于排查问题。"
            "记录里有你输入的密码，logout 会删除。",
        ),
    ] = False,
    browser: Annotated[
        str | None,
        typer.Option("--browser", help="chromium（自带）、chrome 或 msedge。"),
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
    browser: str | None = None,
) -> None:
    """Everything `ruclogin login` does, for another CLI to offer as its own.

    `rucourse login` is this with `rucourse`'s own login directory, so a
    user of that tool never has to know there is a second one.
    """
    if browser:
        settings = load_settings(paths, {"browser": browser.lower()})
        write_settings(settings, paths)
    paths.ensure()
    _offer_to_store_credentials(paths)
    asyncio.run(_login(paths, domain=domain, trace=trace))


@app.command()
def credentials(
    username: Annotated[
        str | None,
        typer.Option("--username", help="学号，不填会提示输入。"),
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
    paths.ensure()
    name = username or os.environ.get(USERNAME_VARIABLE, "")
    password = os.environ.get(PASSWORD_VARIABLE, "")
    if not (name and password) and not _has_a_terminal():
        # Not "Aborted." A prompt with no terminal to prompt at reaches EOF the
        # instant it is opened, and the reason has to be said out loud or the
        # only clue is a one-word abort.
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
    console.print(f"已保存 [bold]{name}[/bold] 的学号和密码。")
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
    _show_paths(LoginPaths.create(config_dir))


@app.command()
def check(
    domain: Annotated[
        str, typer.Option("--domain", help="jw（教务系统）或 v（微人大）。")
    ] = "jw",
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="使用单独的状态目录。"),
    ] = None,
) -> None:
    """检查保存的登录状态是否还有效。"""
    paths = LoginPaths.create(config_dir)
    settings = load_settings(paths)
    session = LoginSession(paths=paths, settings=settings)
    result = asyncio.run(_check(session, domain, settings.check_timeout_seconds))
    if result.state is SessionState.UNREACHABLE:
        # "Sign in again" is the wrong advice when the check never got an
        # answer: the saved session was not given a chance to prove itself.
        console.print("[red]连不上服务器，没法检查登录状态，请检查网络后重试。[/red]")
        raise typer.Exit(2)
    if result.state is SessionState.EXPIRED:
        console.print("[red]未登录，请先运行 `ruclogin login`。[/red]")
        raise typer.Exit(1)
    console.print(result.message or "登录状态有效。")


@app.command("logout")
def logout_command(
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="使用单独的状态目录。"),
    ] = None,
) -> None:
    """删除保存的登录状态、浏览器数据、跟踪记录和学号密码。"""
    _logout(LoginPaths.create(config_dir))


def _logout(paths: LoginPaths) -> None:
    LoginSession(paths=paths).logout()
    clear_credentials(paths)
    console.print("已删除登录状态、跟踪记录和学号密码。")


async def _check(session: LoginSession, domain: str, timeout: float) -> CookieCheck:
    cookies = await session.saved_session(domain)
    if not cookies:
        # Nothing saved is not the server's verdict; there is nothing to check.
        return CookieCheck(state=SessionState.EXPIRED)
    return await check_cookies_detailed(cookies, domain, timeout=timeout)


async def _login(paths: LoginPaths, *, domain: str, trace: bool) -> None:
    settings = load_settings(paths)
    session = LoginSession(paths=paths, settings=settings)
    try:
        try:
            cookies = await session.interactive_login(domain=domain, trace=trace)
        except WrongPasswordError as exc:
            # The one place to put a new password in, now that it is not an
            # option: here, typed, where it stays out of the shell history.
            if not _has_a_terminal():
                raise
            console.print(f"[red]{exc}[/red]请重新输入。")
            _ask_for_credentials(paths)
            cookies = await LoginSession(paths=paths).interactive_login(
                domain=domain, trace=trace
            )
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/red]")
        # SystemExit, not typer.Exit: this is outside Click's runtime, which is
        # what turns a typer.Exit into an exit code. Raised here it simply
        # escapes, and the traceback it prints is the exact thing this function
        # exists to prevent.
        raise SystemExit(1) from None
    message = await check_cookies_async(
        cookies, domain, timeout=settings.check_timeout_seconds
    )
    console.print(message or "已保存登录状态，但检查接口没有返回可用的信息。")


# Failures a user can act on: a bad config file, an unreachable server, a
# browser that will not start. Not bugs.
EXPECTED_FAILURES = (ValueError, RuntimeError, TimeoutError, OSError)


def entry_point() -> None:
    """Run the CLI, keeping actionable failures off the traceback path."""
    try:
        app()
    except EXPECTED_FAILURES as exc:
        console.print(f"[red]{exc}[/red]")
        # SystemExit, not typer.Exit: this is outside Click's runtime, which is
        # what turns a typer.Exit into an exit code. Raised here it simply
        # escapes, and the traceback it prints is the exact thing this function
        # exists to prevent.
        raise SystemExit(1) from None
