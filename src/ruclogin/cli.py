from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from .auth import LoginSession, check_cookies_async
from .credentials import clear_credentials, update_username_and_password
from .paths import LoginPaths
from .settings import load_settings, migrate_settings, write_settings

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
    paths = LoginPaths.create(config_dir)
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
    asyncio.run(_login(paths, domain=domain, trace=trace))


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
    message = asyncio.run(_check(session, domain, settings.check_timeout_seconds))
    if not message:
        console.print("[red]Not signed in. Run `ruclogin login` first.[/red]")
        raise typer.Exit(1)
    console.print(message)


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


async def _check(session: LoginSession, domain: str, timeout: float) -> str | None:
    cookies = await session.get_cookies(cache=True, domain=domain, interactive=False)
    if not cookies:
        return None
    return await check_cookies_async(cookies, domain, timeout=timeout)


async def _login(paths: LoginPaths, *, domain: str, trace: bool) -> None:
    settings = load_settings(paths)
    session = LoginSession(paths=paths, settings=settings)
    try:
        cookies = await session.interactive_login(domain=domain, trace=trace)
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None
    message = await check_cookies_async(
        cookies, domain, timeout=settings.check_timeout_seconds
    )
    console.print(
        message
        or "Session saved, but the verification endpoint returned nothing usable."
    )


def entry_point() -> None:
    app()
