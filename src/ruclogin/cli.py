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
    check_cookies_async,
    check_cookies_detailed,
)
from .credentials import (
    clear_credentials,
    get_username_and_password,
    update_username_and_password,
)
from .paths import LoginPaths
from .settings import load_settings, migrate_settings, write_settings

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
    help="Sign in to RUC services and keep the session for other tools.",
    add_completion=False,
    invoke_without_command=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _show_paths(paths: LoginPaths) -> None:
    table = Table("Item", "Path")
    table.add_row("config", str(paths.config_file))
    table.add_row("state", str(paths.state_dir))
    table.add_row("logs", str(paths.log_dir))
    table.add_row("jw cookies", str(paths.cookie_cache_path("jw")))
    table.add_row("jw storage_state", str(paths.storage_state_path("jw")))
    table.add_row("jw profile", str(paths.browser_profile_dir("jw")))
    table.add_row("v cookies", str(paths.cookie_cache_path("v")))
    table.add_row("v storage_state", str(paths.storage_state_path("v")))
    table.add_row("v profile", str(paths.browser_profile_dir("v")))
    console.print(table)


def _offer_to_store_credentials(paths: LoginPaths, *, allow_plaintext: bool) -> None:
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
        "[bold]No credentials stored.[/bold] With them, signing in happens on "
        "its own -- including the captcha -- and a session that expires during "
        "a run can be renewed without you.\n"
        "[dim]Press Enter at either prompt to skip and sign in at the browser "
        "instead.[/dim]"
    )
    name = username or typer.prompt("Student number", default="", show_default=False)
    if not name:
        return
    secret = typer.prompt("Password", hide_input=True, default="", show_default=False)
    if not secret:
        return
    try:
        update_username_and_password(
            name,
            secret,
            allow_plaintext_fallback=allow_plaintext,
            paths=paths,
        )
    except RuntimeError:
        # No keyring -- common on WSL and on a bare server. Offering the choice
        # here spends the password that was just typed; aborting throws it away
        # and, worse, takes the whole sign-in down with it, when the browser
        # sitting behind this prompt would have worked fine.
        console.print(
            "[yellow]No system keyring available to store the password in."
            "[/yellow]\n"
            f"[dim]It can go in {paths.config_file} instead, readable only by "
            "you (mode 600). Anyone who can read that file, or a backup of it, "
            "can read the password.[/dim]"
        )
        if not typer.confirm("Store it in the config file?", default=False):
            console.print(
                "[dim]Not stored. Signing in at the browser instead; automatic "
                "sign-in will stay unavailable until a password is saved.[/dim]"
            )
            return
        update_username_and_password(
            name,
            secret,
            allow_plaintext_fallback=True,
            paths=paths,
        )


@app.command()
def login(
    domain: Annotated[
        str, typer.Option("--domain", help="jw (academic system) or v (portal).")
    ] = "jw",
    trace: Annotated[
        bool, typer.Option("--trace", help="Record a Playwright trace for debugging.")
    ] = False,
    username: Annotated[
        str | None,
        typer.Option("--username", help="Save this username before signing in."),
    ] = None,
    password: Annotated[
        str | None,
        typer.Option("--password", help="Save this password to the system keyring."),
    ] = None,
    browser: Annotated[
        str | None,
        typer.Option("--browser", help="chromium (bundled), chrome or msedge."),
    ] = None,
    allow_plaintext_password: Annotated[
        bool,
        typer.Option(
            "--allow-plaintext-password",
            help="Fall back to the config file when no keyring is available.",
        ),
    ] = False,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Sign in through the browser and save the session."""
    sign_in(
        LoginPaths.create(config_dir),
        domain=domain,
        trace=trace,
        username=username,
        password=password,
        browser=browser,
        allow_plaintext_password=allow_plaintext_password,
    )


def sign_in(
    paths: LoginPaths,
    *,
    domain: str = "jw",
    trace: bool = False,
    username: str | None = None,
    password: str | None = None,
    browser: str | None = None,
    allow_plaintext_password: bool = False,
) -> None:
    """Everything `ruclogin login` does, for another CLI to offer as its own.

    `ruccourse login` is this with `ruccourse`'s own login directory, so a
    user of that tool never has to know there is a second one.
    """
    if browser:
        settings = load_settings(paths, {"browser": browser.lower()})
        write_settings(settings, paths)
    if username or password:
        update_username_and_password(
            username=username or "",
            password=password or "",
            allow_plaintext_fallback=allow_plaintext_password,
            paths=paths,
        )
    paths.ensure()
    _offer_to_store_credentials(paths, allow_plaintext=allow_plaintext_password)
    asyncio.run(_login(paths, domain=domain, trace=trace))


@app.command()
def credentials(
    username: Annotated[
        str | None,
        typer.Option("--username", help="Student number. Prompted for if omitted."),
    ] = None,
    allow_plaintext_password: Annotated[
        bool,
        typer.Option(
            "--allow-plaintext-password",
            help="Store the password in the config file when no keyring exists.",
        ),
    ] = False,
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Store the username and password that automatic sign-in uses.

    Without these, signing in is always a person at a browser -- which is fine
    until a session expires in the middle of an unattended run. The password
    goes to the system keyring; it is only ever written to the config file if
    you ask for that explicitly.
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
            "[red]No terminal to ask on.[/red] Run this in a terminal, or set "
            f"{USERNAME_VARIABLE} and {PASSWORD_VARIABLE} in the environment.\n"
            "[dim]Prefer the terminal: a password passed any other way tends to "
            "end up in a shell history or a log.[/dim]"
        )
        raise typer.Exit(1)
    name = name or typer.prompt("Student number")
    password = password or typer.prompt("Password", hide_input=True)
    update_username_and_password(
        name,
        password,
        allow_plaintext_fallback=allow_plaintext_password,
        paths=paths,
    )
    console.print(f"Saved credentials for [bold]{name}[/bold].")
    console.print(
        "[dim]`ruclogin login` will now try to sign in on its own, and fall "
        "back to the browser if it cannot.[/dim]"
    )


@app.command()
def paths(
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Show where the session state and config live."""
    _show_paths(LoginPaths.create(config_dir))


@app.command()
def migrate(
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Write a config file with the current (default) values."""
    changed = migrate_settings(LoginPaths.create(config_dir))
    console.print("Config written." if changed else "Config already exists.")


@app.command()
def check(
    domain: Annotated[
        str, typer.Option("--domain", help="jw (academic system) or v (portal).")
    ] = "jw",
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Verify the saved session is still valid."""
    paths = LoginPaths.create(config_dir)
    settings = load_settings(paths)
    session = LoginSession(paths=paths, settings=settings)
    result = asyncio.run(_check(session, domain, settings.check_timeout_seconds))
    if result.state is SessionState.UNREACHABLE:
        # "Sign in again" is the wrong advice when the check never got an
        # answer: the saved session was not given a chance to prove itself.
        console.print(
            "[red]Could not reach the server to verify the session; "
            "check the network and try again.[/red]"
        )
        raise typer.Exit(2)
    if result.state is SessionState.EXPIRED:
        console.print("[red]Not signed in. Run `ruclogin login` first.[/red]")
        raise typer.Exit(1)
    console.print(result.message or "Session accepted by the server.")


@app.command("reset")
def reset_command(
    config_dir: Annotated[
        Path | None,
        typer.Option("--config-dir", help="Use a self-contained state directory."),
    ] = None,
) -> None:
    """Delete the saved session, browser profile and credentials."""
    _reset(LoginPaths.create(config_dir))


def _reset(paths: LoginPaths) -> None:
    LoginSession(paths=paths).reset()
    clear_credentials(paths)
    console.print("Saved session state and credentials removed.")


async def _check(session: LoginSession, domain: str, timeout: float) -> CookieCheck:
    cookies = await session.get_cookies(cache=True, domain=domain, interactive=False)
    if not cookies:
        # Nothing saved is not the server's verdict; there is nothing to check.
        return CookieCheck(state=SessionState.EXPIRED)
    return await check_cookies_detailed(cookies, domain, timeout=timeout)


async def _login(paths: LoginPaths, *, domain: str, trace: bool) -> None:
    settings = load_settings(paths)
    session = LoginSession(paths=paths, settings=settings)
    try:
        cookies = await session.interactive_login(domain=domain, trace=trace)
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
    console.print(
        message
        or "Session saved, but the verification endpoint returned nothing usable."
    )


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
