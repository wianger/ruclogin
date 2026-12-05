from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import tempfile
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from enum import Enum
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any, cast

import httpx
from filelock import AsyncFileLock
from playwright.async_api import (
    BrowserContext,
    Page,
    Playwright,
    Response,
    async_playwright,
)
from playwright.async_api import Error as PlaywrightError
from rich.console import Console

from .captcha import (
    CaptchaReader,
    Refusal,
    classify_refusal,
    decode_image_source,
)
from .credentials import get_username_and_password
from .paths import LoginPaths, normalize_domain
from .semesters import gen_semester_codes
from .settings import LoginSettings, load_settings
from .voice import ConsoleVoice, Voice

LOGGER = logging.getLogger("ruclogin")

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
    try:
        with path.open("r", encoding="utf-8") as file:
            data = cast(object, json.load(file))
    except (ValueError, UnicodeDecodeError):
        # Unreadable is as good as absent: signing in again writes a new one.
        LOGGER.warning("%s 已损坏，当作没有保存", path)
        return {}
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


def _write_private(path: Path, data: object) -> None:
    """Write JSON only the owner can read, renamed into place so another tool
    never reads half of it."""
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    scratch = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=2, sort_keys=True)
        for attempt in range(5):
            try:
                scratch.replace(path)
                break
            except PermissionError:
                # Windows refuses while another process has the file open.
                if attempt == 4:
                    raise
                time.sleep(0.1)
    finally:
        scratch.unlink(missing_ok=True)


def write_cookie_cache(paths: LoginPaths, domain: str, cookies: dict[str, str]) -> None:
    paths.ensure()
    _write_private(paths.cookie_cache_path(domain), cookies)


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


# Selectors for the sign-on form, in the order they appear on it.
CAPTCHA_INPUT = "xpath=/html/body/div/form/div[6]/input"
CAPTCHA_IMAGE = "xpath=/html/body/div/form/div[7]/img"
LOGIN_BUTTON = "xpath=/html/body/div/form/div[12]/button"
LOGIN_ALERT = "xpath=/html/body/div/form/div[11]"

# How many *guesses* may be submitted. Small on purpose, and nothing like the
# twenty the original tool allowed: a misread costs nothing because the image
# is simply refreshed and read again, whereas a submission is the only thing
# that is ever counted against an account.
MAX_SUBMISSIONS = 3
# How many times to ask for a fresh image while looking for a readable one.
# Free -- it is a client-side click -- so the only cost of a high number is
# seconds.
MAX_REFRESHES = 20
# Long enough for cookies to settle after an automatic sign-in, and no longer.
# Nothing waits for a person on this path -- see `wait_for_human`.
SETTLE_SECONDS = 8.0
# What an attempt with nobody to finish it may take in all.
AUTOMATIC_SIGN_IN_SECONDS = 60.0


async def _read_a_code(page: Page, reader: CaptchaReader) -> str | None:
    """Refresh the captcha until it reads as a code, or give up.

    Never submits anything: this is the free half of the loop.
    """
    for _ in range(MAX_REFRESHES):
        try:
            source = await page.locator(CAPTCHA_IMAGE).first.get_attribute(
                "src", timeout=2_000
            )
        except PlaywrightError:
            return None
        if not source:
            return None
        code = reader.read(decode_image_source(source))
        if code is not None:
            return code
        with suppress(PlaywrightError):
            # A new image, at no cost and against nobody's counter.
            await page.locator(CAPTCHA_IMAGE).first.click(timeout=2_000)
            await asyncio.sleep(0.2)
    return None


async def _refusal_text(page: Page) -> str:
    with suppress(PlaywrightError):
        return (await page.locator(LOGIN_ALERT).first.inner_text(timeout=1_000)).strip()
    return ""


class WrongPasswordError(RuntimeError):
    """The page said the username or password is wrong."""

    def __init__(self) -> None:
        super().__init__("学号或密码错误，请修改保存的学号和密码后再登录")


async def _try_automatic_login(
    page: Page,
    *,
    username: str,
    password: str,
    reader: CaptchaReader,
    signed_in: Callable[[], Awaitable[bool]],
) -> bool:
    """Fill the form and submit, at most `MAX_SUBMISSIONS` times.

    Retries only a refusal the page positively identifies as the captcha. A
    wrong password is never submitted twice, and neither is a complaint we do
    not recognise -- guessing "probably the captcha" when the page said
    something else is exactly how an account ends up locked.
    """
    if not username or not password:
        return False
    for attempt in range(MAX_SUBMISSIONS):
        code = await _read_a_code(page, reader)
        if code is None:
            LOGGER.debug("Could not read a captcha worth submitting.")
            return False
        try:
            await _try_prefill(page, username, password)
            await page.locator(CAPTCHA_INPUT).first.fill(code, timeout=2_000)
            await page.locator(LOGIN_BUTTON).first.click(timeout=2_000)
        except PlaywrightError:
            return False
        await asyncio.sleep(1.5)
        if await signed_in():
            LOGGER.info("第 %s 次自动登录成功。", attempt + 1)
            return True
        refusal = classify_refusal(await _refusal_text(page))
        if refusal is Refusal.CREDENTIALS:
            raise WrongPasswordError
        if refusal is not Refusal.CAPTCHA:
            LOGGER.warning(
                "自动登录被拒绝（%s），改为手动登录。",
                refusal.value,
            )
            return False
    return False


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
    voice: Voice,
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
            voice.say(
                f"找不到浏览器 {browser_name!r}，改用 Playwright 自带的 Chromium。"
            )
        fallback_options = dict(launch_options)
        fallback_options.pop("channel", None)
        return await playwright.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            **fallback_options,
        )


class _BrowserClosedError(Exception):
    """The window went away under the poll."""


@dataclass(frozen=True, slots=True)
class _LaunchPlan:
    """How to launch the browser: channel, window or not, and whose profile."""

    browser_name: str
    options: dict[str, Any]
    profile_dir: Path

    @classmethod
    def from_settings(
        cls, settings: LoginSettings, *, headless: bool | None, profile_dir: Path
    ) -> _LaunchPlan:
        browser_name = settings.browser.lower()
        options: dict[str, Any] = {
            "headless": settings.headless if headless is None else headless
        }
        if browser_name in {"chrome", "msedge"}:
            options["channel"] = browser_name
        return cls(browser_name=browser_name, options=options, profile_dir=profile_dir)


def _capture_cookies(context: BrowserContext) -> dict[str, str]:
    """Collect cookies from `Set-Cookie` headers as responses arrive.

    Some of the session cookies never reach the context's own jar in time to
    be read; the headers are the surer source.
    """
    captured: dict[str, str] = {}
    tasks: set[asyncio.Task[None]] = set()

    def on_response(response: Response) -> None:
        task = asyncio.create_task(_capture_response_cookies(response, captured))
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    context.on("response", on_response)
    return captured


async def _session_cookies(
    context: BrowserContext, captured: Mapping[str, str]
) -> dict[str, str]:
    raw = await context.cookies(["https://v.ruc.edu.cn", "https://jw.ruc.edu.cn"])
    cookies = _cookie_map(raw)
    cookies.update(captured)
    return cookies


async def _has_session(
    context: BrowserContext, captured: Mapping[str, str], domain: str
) -> bool:
    with suppress(PlaywrightError):
        return has_required_cookies(await _session_cookies(context, captured), domain)
    return False


class SessionState(Enum):
    """What a session check found. Exactly one of these is true.

    This used to be three fields -- ``message``, ``reachable`` and a ``valid``
    derived from whether the message was None -- which callers decoded by
    implication, differently in each place. The distinction that matters is
    between EXPIRED and UNREACHABLE: a timeout looks exactly like a dead
    session to anyone reading ``message is None``, and acting on it by forcing
    a sign-in opens a browser mid-run over a network blip.
    """

    VALID = "valid"
    EXPIRED = "expired"
    UNREACHABLE = "unreachable"


@dataclass(slots=True, frozen=True)
class CookieCheck:
    """Outcome of a session check: a state, plus who the session belongs to."""

    state: SessionState
    message: str | None = None
    """Who is signed in, when the state is VALID. Detail, never a signal."""


# How the academic system says "not signed in": HTTP 200, and this in the body.
JW_UNAUTHORISED = "security.httpstatu.401"


async def check_cookies_detailed(
    cookies: dict[str, str],
    domain: str = "v",
    *,
    timeout: float = 15.0,
) -> CookieCheck:
    """Whether the server still accepts a session.

    EXPIRED only when the server says so. Anything else that is not an answer --
    a timeout, a 502, a maintenance page -- is no verdict on the session.
    """
    domain = normalize_domain(domain)
    if not has_required_cookies(cookies, domain):
        return CookieCheck(SessionState.EXPIRED)
    try:
        response = await _ask_who_this_is(cookies, domain, timeout=timeout)
        # The portal sends a stranger to its sign-on page.
        if response.status_code in {401, 403} or response.is_redirect:
            return CookieCheck(SessionState.EXPIRED)
        response.raise_for_status()
        body = cast(dict[str, Any], response.json())
        if str(body.get("errorCode", "")).startswith(JW_UNAUTHORISED):
            return CookieCheck(SessionState.EXPIRED)
        return CookieCheck(SessionState.VALID, _describe(body, domain))
    except (httpx.HTTPError, ValueError, AttributeError, LookupError):
        return CookieCheck(SessionState.UNREACHABLE)


async def check_cookies_async(
    cookies: dict[str, str],
    domain: str = "v",
    *,
    timeout: float = 15.0,
) -> str | None:
    return (await check_cookies_detailed(cookies, domain, timeout=timeout)).message


async def _ask_who_this_is(
    cookies: dict[str, str], domain: str, *, timeout: float
) -> httpx.Response:
    # Cookies go on the client, not the request: httpx deprecated the per-request
    # form because its persistence rules were ambiguous.
    async with httpx.AsyncClient(
        timeout=timeout,
        headers={"User-Agent": USER_AGENT},
        cookies=cookies if domain == "v" else {"SESSION": cookies["SESSION"]},
    ) as client:
        if domain == "v":
            return await client.get(V_CHECK_URL)
        return await client.post(
            JW_CHECK_URL,
            params={
                "resourceCode": "XSMH0527",
                "apiCode": (
                    "jw.xsd.xsdInfo.controller.CjglKccjckController."
                    "professionalRankingQuery"
                ),
            },
            headers={
                "Accept": "application/json, text/plain, */*",
                "TOKEN": cookies["token"],
                "User-Agent": USER_AGENT,
            },
            json={"jczy013id": gen_semester_codes()},
        )


def _describe(body: Mapping[str, Any], domain: str) -> str:
    """Who is signed in. A new student has no grades, and so no row to read."""
    rows = cast(list[dict[str, Any]], body.get("data") or [])
    if not rows:
        return "已登录"
    if domain == "v":
        return f"已登录：{rows[-1]['departmentname']} {rows[-1]['username']}"
    row = rows[0]
    return (
        f"已登录：{row['ndzy_name']} {row['xs_name']}，{row['countnum']} 门课 "
        f"{row['sdxf']} 学分，绩点 {row['pjxfjd']}，专业排名 {row['pm']}"
    )


@dataclass(slots=True)
class LoginSession:
    paths: LoginPaths = field(default_factory=LoginPaths.create)
    settings: LoginSettings | None = None
    captcha_reader: CaptchaReader = field(default_factory=CaptchaReader)
    console: Console = field(default_factory=Console)
    """Where the CLI's lines go. Kept so a caller with one Console for
    everything on screen can hand it over; `voice` is built from it."""
    voice: Voice | None = None
    """Where everything said goes. Defaults to the console."""
    _speaker: Voice = field(init=False)

    def __post_init__(self) -> None:
        self.paths.ensure()
        self._speaker = self.voice or ConsoleVoice(self.console)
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
        wait_for_human: bool = True,
    ) -> dict[str, str]:
        """Sign in, automatically where possible and by hand where not.

        With credentials, the automatic attempt runs first in a headless
        browser: nobody needs to see a form fill itself in, and nothing should
        pop up in the middle of a run. Only when that does not get there --
        an unreadable captcha, a second factor -- and somebody may be waited
        for, does a window open for them to finish in.

        Pass ``wait_for_human=False`` from inside a run. Waiting five minutes
        for somebody to solve a captcha is the right thing to do when they
        asked to sign in and are sitting there; in the middle of an unattended
        night it is five minutes of not sending requests, followed by the same
        failure. On that path the automatic attempt is the whole of it.

        One tool signs in at a time, because they share a browser profile; the
        others wait for it, and take the session it got.
        """
        domain = normalize_domain(domain)
        before = await self.saved_session(domain)
        lock = AsyncFileLock(
            self.paths.lock_path(domain),
            timeout=-1 if wait_for_human else AUTOMATIC_SIGN_IN_SECONDS,
        )
        async with lock:
            now = await self.saved_session(domain)
            if now is not None and now != before:
                return now
            return await self._sign_in(
                domain,
                trace=trace,
                headless=headless,
                username=username,
                password=password,
                wait_for_human=wait_for_human,
            )

    async def _sign_in(
        self,
        domain: str,
        *,
        trace: bool,
        headless: bool | None,
        username: str,
        password: str,
        wait_for_human: bool,
    ) -> dict[str, str]:
        assert self.settings is not None
        username = username or self.settings.username
        if not password:
            _, password = get_username_and_password(self.paths, self.settings)
        if not wait_for_human and not (username and password):
            msg = "没有保存学号和密码，请先运行 `ruclogin credentials`"
            raise RuntimeError(msg)
        # `headless=False` is an explicit request for a window; anything else
        # earns the quiet attempt first.
        # Each automatic attempt has its own budget of submissions, so there is
        # only ever one: the window that follows it is left to the person.
        automatic = bool(username and password)
        if automatic and headless is not False:
            automatic = False
            try:
                limit = asyncio.timeout(AUTOMATIC_SIGN_IN_SECONDS)
                try:
                    async with limit:
                        return await self._sign_in_once(
                            domain,
                            trace=trace,
                            headless=True,
                            username=username,
                            password=password,
                            wait_for_human=False,
                            automatic=True,
                        )
                except TimeoutError:
                    if not limit.expired():
                        raise
                    msg = f"{AUTOMATIC_SIGN_IN_SECONDS:.0f} 秒内没有登录成功"
                    raise TimeoutError(msg) from None
            except WrongPasswordError:
                # A window would only invite the same password again.
                raise
            except (TimeoutError, RuntimeError) as exc:
                if not wait_for_human:
                    raise
                self._speaker.say(
                    f"[yellow]自动登录没有成功（{exc}）。[/yellow]"
                    "打开浏览器窗口，请在里面完成登录。"
                )
        return await self._sign_in_once(
            domain,
            trace=trace,
            headless=headless,
            username=username,
            password=password,
            wait_for_human=wait_for_human,
            automatic=automatic,
        )

    async def _sign_in_once(
        self,
        domain: str,
        *,
        trace: bool,
        headless: bool | None,
        username: str,
        password: str,
        wait_for_human: bool,
        automatic: bool,
    ) -> dict[str, str]:
        """One browser session: try the form, wait for a session, save it.

        With *automatic* false the form is only filled in, never submitted.
        """
        assert self.settings is not None
        launch = _LaunchPlan.from_settings(
            self.settings,
            headless=headless,
            profile_dir=self.paths.browser_profile_dir(domain),
        )
        async with async_playwright() as playwright:
            try:
                async with self._browser(
                    playwright, launch, trace=trace, domain=domain
                ) as context:
                    captured = _capture_cookies(context)
                    page = (
                        context.pages[0] if context.pages else await context.new_page()
                    )
                    await page.goto(_login_url(domain), wait_until="domcontentloaded")
                    await _try_prefill(page, username, password)
                    # Tried first, and it usually finishes before anyone has
                    # looked at the window. When it does not -- an unreadable
                    # captcha, a refusal that is not the captcha's fault -- the
                    # browser is already open and waiting.
                    solved = automatic and await _try_automatic_login(
                        page,
                        username=username,
                        password=password,
                        reader=self.captcha_reader,
                        signed_in=lambda: _has_session(context, captured, domain),
                    )
                    if not solved and wait_for_human:
                        self._speaker.say(
                            "[bold]请在浏览器窗口里完成统一身份认证。[/bold]\n"
                            "自动登录没有成功，验证码、扫码或二次验证需要你来完成。"
                            "登录成功后会自动保存，浏览器也会自动关闭，这里不用再确认。"
                        )
                    cookies = await self._await_session(
                        context,
                        captured,
                        domain=domain,
                        seconds=(
                            self.settings.login_timeout_seconds
                            if wait_for_human
                            else SETTLE_SECONDS
                        ),
                    )
            except _BrowserClosedError:
                # One of the ways a person says "done" is to close the window.
                # The session cookies may still be in the profile on disk.
                cookies = await self._recover_cookies_from_closed_browser(
                    playwright, launch, domain=domain
                )
                if not cookies:
                    msg = (
                        "登录完成前浏览器就被关掉了，没能保存登录状态。"
                        "请重新运行 `ruclogin login`，登录后等浏览器自动关闭。"
                    )
                    raise RuntimeError(msg) from None
            except PlaywrightError as exc:
                # The network or the browser, not a bug: callers expect a
                # sign-in that did not finish to be one of these.
                msg = f"登录页面打不开（{exc.message.splitlines()[0]}）"
                raise RuntimeError(msg) from exc
        return cookies

    @asynccontextmanager
    async def _browser(
        self,
        playwright: Playwright,
        launch: _LaunchPlan,
        *,
        trace: bool,
        domain: str,
    ) -> AsyncGenerator[BrowserContext]:
        """A browser context that traces if asked and always closes."""
        context = await _launch_persistent_context(
            playwright,
            user_data_dir=launch.profile_dir,
            launch_options=launch.options,
            browser_name=launch.browser_name,
            voice=self._speaker,
        )
        if trace:
            await context.tracing.start(screenshots=True, snapshots=True, sources=True)
        try:
            yield context
        finally:
            # The window may already be gone -- that is one of the ways of
            # saying "done" -- so neither the trace nor the close may assume
            # it is there.
            if trace:
                trace_path = self.paths.trace_path(f"ruclogin-{domain}")
                with suppress(PlaywrightError):
                    await context.tracing.stop(path=str(trace_path))
                    self._speaker.say(f"Playwright 跟踪记录已保存到 {trace_path}")
            with suppress(PlaywrightError):
                await context.close()

    async def _await_session(
        self,
        context: BrowserContext,
        captured: Mapping[str, str],
        *,
        domain: str,
        seconds: float,
    ) -> dict[str, str]:
        """Poll until the cookies say we are signed in, then save them.

        The session is detected by polling, so there is no Enter to press:
        anything the user has to do twice is a step worth deleting. A browser
        that disappears under the poll raises `_BrowserClosedError`; running
        out of *seconds* raises `TimeoutError`.
        """
        deadline = time.monotonic() + seconds
        with self._speaker.status("等待登录……") as status:
            while time.monotonic() < deadline:
                try:
                    cookies = await _session_cookies(context, captured)
                except PlaywrightError:
                    raise _BrowserClosedError from None
                if has_required_cookies(cookies, domain):
                    await self._save(context, domain, cookies)
                    return cookies
                remaining = int(deadline - time.monotonic())
                status.update(f"等待登录……（还剩 {remaining} 秒）")
                await asyncio.sleep(1)
        msg = "等待浏览器里完成登录超时。"
        raise TimeoutError(msg)

    async def _save(
        self, context: BrowserContext, domain: str, cookies: dict[str, str]
    ) -> None:
        self.paths.ensure()
        _write_private(
            self.paths.storage_state_path(domain), await context.storage_state()
        )
        write_cookie_cache(self.paths, domain, cookies)

    async def _recover_cookies_from_closed_browser(
        self,
        playwright: Playwright,
        launch: _LaunchPlan,
        *,
        domain: str,
    ) -> dict[str, str]:
        recovery = _LaunchPlan(
            browser_name=launch.browser_name,
            options={**launch.options, "headless": True},
            profile_dir=launch.profile_dir,
        )
        context = await _launch_persistent_context(
            playwright,
            user_data_dir=recovery.profile_dir,
            launch_options=recovery.options,
            browser_name=recovery.browser_name,
            voice=self._speaker,
            announce_fallback=False,
        )
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            with suppress(PlaywrightError):
                await page.goto(_login_url(domain), wait_until="domcontentloaded")
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                cookies = await _session_cookies(context, {})
                if has_required_cookies(cookies, domain):
                    await self._save(context, domain, cookies)
                    return cookies
                await asyncio.sleep(1)
            return {}
        finally:
            await context.close()

    async def saved_session(self, domain: str = "v") -> dict[str, str] | None:
        """The session on disk, if there is a usable one. Never signs in.

        For read-only callers such as `check`: popping up a browser window is
        a surprising answer to "am I signed in?".
        """
        domain = normalize_domain(domain)
        for cookies in [
            load_cookie_cache(self.paths, domain),
            load_storage_cookies(self.paths, domain),
        ]:
            if has_required_cookies(cookies, domain):
                write_cookie_cache(self.paths, domain, cookies)
                return cookies
        return None

    async def ensure_session(
        self, domain: str = "v", *, wait_for_human: bool = True
    ) -> dict[str, str]:
        """A session the server accepts: the saved one, or a fresh sign-in.

        Pass ``wait_for_human=False`` where nobody is at the computer: a sign-in
        that cannot finish on its own then raises instead of opening a window.
        """
        assert self.settings is not None
        saved = await self.saved_session(domain)
        if saved is not None:
            check = await check_cookies_detailed(
                saved, domain, timeout=self.settings.check_timeout_seconds
            )
            # An unreachable server has said nothing against the session, and
            # could not be signed in to either.
            if check.state is not SessionState.EXPIRED:
                return saved
        return await self.interactive_login(
            domain=normalize_domain(domain), wait_for_human=wait_for_human
        )

    def logout(self) -> None:
        for domain in ["v", "jw"]:
            for path in [
                self.paths.cookie_cache_path(domain),
                self.paths.storage_state_path(domain),
            ]:
                with suppress(FileNotFoundError):
                    path.unlink()
            profile_dir = self.paths.browser_profile_dir(domain)
            if profile_dir.exists():
                shutil.rmtree(profile_dir)
        # Traces of a sign-in have the password in them.
        if self.paths.log_dir.exists():
            for trace in self.paths.log_dir.glob("*.zip"):
                if trace.name.startswith("ruclogin-") or "trace" in trace.name:
                    trace.unlink(missing_ok=True)
