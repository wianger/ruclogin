from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any, cast

import httpx
from playwright.async_api import (
    BrowserContext,
    Page,
    Playwright,
    Response,
    async_playwright,
)
from playwright.async_api import Error as PlaywrightError
from rich.console import Console

from .credentials import get_username_and_password
from .paths import LoginPaths, normalize_domain, restrict_to_owner
from .settings import LoginSettings, load_settings

V_LOGIN_URL = "https://v.ruc.edu.cn/auth/login"
JW_LOGIN_URL = (
    "https://v.ruc.edu.cn/auth/login?&proxy=true&redirect_uri="
    "https%3A%2F%2Fv.ruc.edu.cn%2Foauth2%2Fauthorize%3Fresponse_type%3Dcode%26"
    "scope%3Dall%26state%3Dyourstate%26client_id%3D5d25ae5b90f4d14aa601ede8.ruc%26"
    "redirect_uri%3Dhttps%3A%2F%2Fjw.ruc.edu.cn%2FsecService%2Foauthlogin"
)
JW_CHECK_URL = (
    "https://jw.ruc.edu.cn/resService/jwxtpt/v1/xsd/cjgl_xsxdsq/"
    "professionalRankingQuery"
)
V_CHECK_URL = "https://v.ruc.edu.cn/v3/api/me/roles"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
)


def gen_semester_codes() -> str:
    now_year = datetime.now().year
    codes = [
        f"{year - 1}-{year}-{semester}"
        for year in [now_year - 3, now_year - 2, now_year - 1, now_year]
        for semester in [1, 2, 4]
    ]
    return ",".join(codes)


def semester2code(text: str = "2023-2024学年春季学期") -> str:
    """Convert a semester label such as 2023-2024学年春季学期 to 2023-2024-1."""
    year = text[:9]
    semester = "春夏秋冬".index(text[11]) + 1
    return f"{year}-{semester}"


def code2semester(code: str = "2023-2024-1") -> str:
    """Convert a semester code such as 2023-2024-1 to its display label."""
    year = code[:9]
    semester = int(code[10])
    return f"{year}学年{'春夏秋冬'[semester - 1]}季学期"


def _login_url(domain: str) -> str:
    return JW_LOGIN_URL if normalize_domain(domain) == "jw" else V_LOGIN_URL


def _cookie_map(raw_cookies: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    return {
        str(cookie["name"]): str(cookie["value"])
        for cookie in raw_cookies
        if "name" in cookie and "value" in cookie
    }


def parse_set_cookie_headers(headers: Sequence[str]) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for header in headers:
        simple_cookie = SimpleCookie()
        with suppress(Exception):
            simple_cookie.load(header)
        for name, morsel in simple_cookie.items():
            cookies[name] = morsel.value
    return cookies


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as file:
        data = cast(object, json.load(file))
    return cast(dict[str, Any], data) if isinstance(data, dict) else {}


def load_cookie_cache(paths: LoginPaths, domain: str) -> dict[str, str]:
    data = _load_json(paths.cookie_cache_path(domain))
    return {str(key): str(value) for key, value in data.items()}


def load_storage_cookies(paths: LoginPaths, domain: str) -> dict[str, str]:
    data = _load_json(paths.storage_state_path(domain))
    cookies = cast(object, data.get("cookies", []))
    if not isinstance(cookies, list):
        return {}
    cookie_items = cast(list[object], cookies)
    return _cookie_map(
        [
            cast(Mapping[str, Any], cookie)
            for cookie in cookie_items
            if isinstance(cookie, dict)
        ]
    )


def write_cookie_cache(paths: LoginPaths, domain: str, cookies: dict[str, str]) -> None:
    paths.ensure()
    path = paths.cookie_cache_path(domain)
    with path.open("w", encoding="utf-8") as file:
        json.dump(cookies, file, ensure_ascii=False, indent=2, sort_keys=True)
    restrict_to_owner(path)


def has_required_cookies(cookies: Mapping[str, str], domain: str) -> bool:
    domain = normalize_domain(domain)
    if domain == "jw":
        return bool(cookies.get("SESSION") and cookies.get("token"))
    return any(cookies.get(key) for key in ["access_token", "session", "tiup_uid"])


async def _try_prefill(page: Page, username: str, password: str) -> None:
    if not username and not password:
        return
    username_selectors = [
        'input[name="username"]',
        'input[type="text"]',
        "xpath=/html/body/div/form/div[3]/input",
    ]
    password_selectors = [
        'input[name="password"]',
        'input[type="password"]',
        "xpath=/html/body/div/form/div[4]/input",
    ]
    for selector in username_selectors:
        try:
            await page.locator(selector).first.fill(username, timeout=1_000)
            break
        except Exception:
            continue
    for selector in password_selectors:
        try:
            await page.locator(selector).first.fill(password, timeout=1_000)
            break
        except Exception:
            continue


async def _capture_response_cookies(
    response: Response,
    captured_cookies: dict[str, str],
) -> None:
    if not any(host in response.url for host in ["jw.ruc.edu.cn", "v.ruc.edu.cn"]):
        return
    try:
        headers = await response.header_values("set-cookie")
    except PlaywrightError:
        return
    captured_cookies.update(parse_set_cookie_headers(headers))


async def _launch_persistent_context(
    playwright: Playwright,
    *,
    user_data_dir: Path,
    launch_options: dict[str, Any],
    browser_name: str,
    console: Console,
    announce_fallback: bool = True,
) -> BrowserContext:
    try:
        return await playwright.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            **launch_options,
        )
    except PlaywrightError:
        if "channel" not in launch_options:
            raise
        if announce_fallback:
            console.print(
                f"Browser channel {browser_name!r} is unavailable; "
                "falling back to Playwright's bundled Chromium."
            )
        fallback_options = dict(launch_options)
        fallback_options.pop("channel", None)
        return await playwright.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            **fallback_options,
        )


async def check_cookies_async(
    cookies: dict[str, str],
    domain: str = "v",
    *,
    timeout: float = 15.0,
) -> str | None:
    domain = normalize_domain(domain)
    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            if domain == "v":
                response = await client.get(V_CHECK_URL, cookies=cookies)
                response.raise_for_status()
                role = response.json()["data"][-1]
                return f"Signed in as {role['departmentname']} {role['username']}"
            if "SESSION" not in cookies or "token" not in cookies:
                return None
            response = await client.post(
                JW_CHECK_URL,
                params={
                    "resourceCode": "XSMH0527",
                    "apiCode": (
                        "jw.xsd.xsdInfo.controller.CjglKccjckController."
                        "professionalRankingQuery"
                    ),
                },
                cookies={"SESSION": cookies["SESSION"]},
                headers={
                    "Accept": "application/json, text/plain, */*",
                    "TOKEN": cookies["token"],
                    "User-Agent": USER_AGENT,
                },
                json={"jczy013id": gen_semester_codes()},
            )
            response.raise_for_status()
            row = response.json()["data"][0]
            template = (
                "Signed in as {} {} -- {} credits over {} courses, "
                "GPA {}, ranked {} in the major"
            )
            return template.format(
                row["ndzy_name"],
                row["xs_name"],
                row["sdxf"],
                row["countnum"],
                row["pjxfjd"],
                row["pm"],
            )
    except Exception:
        return None
    return None


@dataclass(slots=True)
class LoginSession:
    paths: LoginPaths = field(default_factory=LoginPaths.create)
    settings: LoginSettings | None = None
    console: Console = field(default_factory=Console)

    def __post_init__(self) -> None:
        self.paths.ensure()
        if self.settings is None:
            self.settings = load_settings(self.paths)

    async def interactive_login(
        self,
        domain: str = "jw",
        *,
        trace: bool = False,
        headless: bool | None = None,
        username: str = "",
        password: str = "",
    ) -> dict[str, str]:
        domain = normalize_domain(domain)
        assert self.settings is not None
        username = username or self.settings.username
        if not password:
            _, password = get_username_and_password(self.paths, self.settings)
        state_path = self.paths.storage_state_path(domain)
        profile_dir = self.paths.browser_profile_dir(domain)
        trace_path = self.paths.trace_path(f"ruclogin-{domain}")

        async with async_playwright() as playwright:
            browser_name = self.settings.browser.lower()
            launch_options: dict[str, Any] = {
                "headless": self.settings.headless if headless is None else headless
            }
            if browser_name in {"chrome", "msedge"}:
                launch_options["channel"] = browser_name
            context = await _launch_persistent_context(
                playwright,
                user_data_dir=profile_dir,
                launch_options=launch_options,
                browser_name=browser_name,
                console=self.console,
            )
            captured_cookies: dict[str, str] = {}
            capture_tasks: set[asyncio.Task[None]] = set()

            def on_response(response: Response) -> None:
                task = asyncio.create_task(
                    _capture_response_cookies(response, captured_cookies)
                )
                capture_tasks.add(task)
                task.add_done_callback(capture_tasks.discard)

            context.on("response", on_response)
            if trace:
                await context.tracing.start(
                    screenshots=True,
                    snapshots=True,
                    sources=True,
                )
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto(_login_url(domain), wait_until="domcontentloaded")
            await _try_prefill(page, username, password)
            self.console.print(
                "[bold]Complete the single sign-on in the browser window.[/bold]\n"
                "Captchas, QR codes and 2FA are all yours to handle. The session "
                "is saved automatically the moment it becomes valid -- there is "
                "nothing to confirm here, and the browser closes on its own."
            )
            # The session is detected by polling, so there is no Enter to press.
            # Anything the user has to do twice is a step worth deleting.
            deadline = time.monotonic() + self.settings.login_timeout_seconds
            cookies: dict[str, str] = {}
            with self.console.status("Waiting for sign-in...") as status:
                while time.monotonic() < deadline:
                    try:
                        raw_cookies = await context.cookies(
                            ["https://v.ruc.edu.cn", "https://jw.ruc.edu.cn"]
                        )
                        cookies = _cookie_map(raw_cookies)
                        cookies.update(captured_cookies)
                    except PlaywrightError:
                        cookies = await self._recover_cookies_from_closed_browser(
                            playwright=playwright,
                            domain=domain,
                            profile_dir=profile_dir,
                            state_path=state_path,
                            launch_options=launch_options,
                            browser_name=browser_name,
                        )
                        if cookies:
                            break
                        msg = (
                            "The browser was closed before a valid session could "
                            "be read. SESSION/token are session cookies and do "
                            "not survive it. Re-run `ruclogin login` and let the "
                            "browser close itself once you are signed in."
                        )
                        raise RuntimeError(msg) from None
                    if has_required_cookies(cookies, domain):
                        await context.storage_state(path=str(state_path))
                        restrict_to_owner(state_path)
                        write_cookie_cache(self.paths, domain, cookies)
                        break
                    remaining = int(deadline - time.monotonic())
                    status.update(
                        f"Waiting for sign-in... ({remaining}s before timeout)"
                    )
                    await asyncio.sleep(1)
                else:
                    await context.close()
                    msg = "Timed out waiting for sign-in to complete in the browser."
                    raise TimeoutError(msg)
            if trace:
                with suppress(PlaywrightError):
                    await context.tracing.stop(path=str(trace_path))
                    self.console.print(f"Playwright trace saved to {trace_path}")
            with suppress(PlaywrightError):
                await context.close()
            return cookies

    async def _recover_cookies_from_closed_browser(
        self,
        *,
        playwright: Playwright,
        domain: str,
        profile_dir: Path,
        state_path: Path,
        launch_options: dict[str, Any],
        browser_name: str,
    ) -> dict[str, str]:
        assert self.settings is not None
        recovery_options = dict(launch_options)
        recovery_options["headless"] = True
        context = await _launch_persistent_context(
            playwright,
            user_data_dir=profile_dir,
            launch_options=recovery_options,
            browser_name=browser_name,
            console=self.console,
            announce_fallback=False,
        )
        try:
            deadline = time.monotonic() + 20
            page = context.pages[0] if context.pages else await context.new_page()
            with suppress(PlaywrightError):
                await page.goto(_login_url(domain), wait_until="domcontentloaded")
            while time.monotonic() < deadline:
                raw_cookies = await context.cookies(
                    ["https://v.ruc.edu.cn", "https://jw.ruc.edu.cn"]
                )
                cookies = _cookie_map(raw_cookies)
                if has_required_cookies(cookies, domain):
                    await context.storage_state(path=str(state_path))
                    restrict_to_owner(state_path)
                    write_cookie_cache(self.paths, domain, cookies)
                    return cookies
                await asyncio.sleep(1)
            return {}
        finally:
            await context.close()

    async def get_cookies(
        self,
        *,
        cache: bool = True,
        domain: str = "v",
        interactive: bool = True,
    ) -> dict[str, str]:
        """Return a usable session, signing in if there is not one.

        Pass ``interactive=False`` for read-only callers such as `check`:
        popping up a browser window is a surprising answer to "am I signed
        in?", so they get an empty mapping instead.
        """
        domain = normalize_domain(domain)
        assert self.settings is not None
        if cache:
            for cookies in [
                load_cookie_cache(self.paths, domain),
                load_storage_cookies(self.paths, domain),
            ]:
                if has_required_cookies(cookies, domain):
                    write_cookie_cache(self.paths, domain, cookies)
                    return cookies
        if not interactive:
            return {}
        return await self.interactive_login(domain=domain)

    def reset(self) -> None:
        for domain in ["v", "jw"]:
            for path in [
                self.paths.cookie_cache_path(domain),
                self.paths.storage_state_path(domain),
            ]:
                with suppress(FileNotFoundError):
                    path.unlink()
            profile_dir = self.paths.browser_profile_dir(domain)
            if profile_dir.exists():
                import shutil

                shutil.rmtree(profile_dir)
