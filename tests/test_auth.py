import asyncio
import stat
import sys
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager, nullcontext
from io import StringIO
from pathlib import Path
from typing import Any, NamedTuple, Self, cast

import httpx2
import pytest
from playwright.async_api import Error as PlaywrightError
from rich.console import Console

from ruclogin.auth import (
    CookieCheck,
    LoginSession,
    MissingCredentialsError,
    SessionState,
    check_cookies_detailed,
    has_required_cookies,
    parse_set_cookie_headers,
    write_cookie_cache,
)
from ruclogin.paths import LoginPaths
from ruclogin.settings import LoginSettings, load_settings, write_settings
from ruclogin.voice import ConsoleVoice


def test_required_cookies() -> None:
    assert has_required_cookies({"SESSION": "s", "token": "t"}, "jw")
    assert not has_required_cookies({"SESSION": "s"}, "jw")
    assert has_required_cookies({"access_token": "t"}, "v")


def test_parse_set_cookie_headers() -> None:
    cookies = parse_set_cookie_headers(
        [
            "SESSION=abc; Path=/; HttpOnly",
            "token=def; Path=/; Secure",
        ]
    )
    assert cookies == {"SESSION": "abc", "token": "def"}


# os.chmod on Windows only toggles the read-only bit, so the POSIX mode says
# nothing there. Access control on that platform is the ACL's job.
posix_only = pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX permission bits are meaningless on Windows"
)


_JW_ROW = {
    "ndzy_name": "major",
    "xs_name": "student",
    "sdxf": 12,
    "countnum": 4,
    "pjxfjd": 3.9,
    "pm": 1,
}
_JW_COOKIES = {"SESSION": "s", "token": "t"}


def _stub_transport(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx2.Request], httpx2.Response],
) -> None:
    real_client = httpx2.AsyncClient

    def factory(**kwargs: Any) -> httpx2.AsyncClient:
        kwargs["transport"] = httpx2.MockTransport(handler)
        return real_client(**kwargs)

    monkeypatch.setattr(httpx2, "AsyncClient", factory)


async def test_cookie_check_reports_a_valid_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_transport(
        monkeypatch,
        lambda _request: httpx2.Response(200, json={"data": [_JW_ROW]}),
    )
    check = await check_cookies_detailed(_JW_COOKIES, "jw")
    assert check.state is SessionState.VALID


@pytest.mark.parametrize(
    "body",
    [
        {"data": [{"xs_name": "某人"}]},  # a field gone from the row
        {"data": [None]},
        {"data": "not rows"},
    ],
)
async def test_a_reply_short_of_details_is_still_signed_in(
    body: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server accepted the session; only the details are missing."""
    _stub_transport(monkeypatch, lambda _request: httpx2.Response(200, json=body))
    check = await check_cookies_detailed(_JW_COOKIES, "jw")
    assert (check.state, check.message) == (SessionState.VALID, "已登录")


async def test_cookie_check_calls_a_timeout_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A timed-out check is unreachable, not an expired session."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("timed out", request=request)

    _stub_transport(monkeypatch, handler)
    check = await check_cookies_detailed(_JW_COOKIES, "jw")
    assert check.state is SessionState.UNREACHABLE


@pytest.mark.parametrize(
    ("domain", "response", "state"),
    [
        # As observed on 2026-12-05, with cookies that were never valid.
        (
            "jw",
            httpx2.Response(
                200, json={"data": None, "errorCode": "security.httpstatu.401.1006"}
            ),
            SessionState.EXPIRED,
        ),
        (
            "v",
            httpx2.Response(
                302, headers={"Location": "https://v.ruc.edu.cn/sso/login"}
            ),
            SessionState.EXPIRED,
        ),
        ("jw", httpx2.Response(403), SessionState.EXPIRED),
        # No grades yet: a new student, not a dead session.
        ("jw", httpx2.Response(200, json={"data": []}), SessionState.VALID),
        # The server is there, and has said nothing about the session.
        ("jw", httpx2.Response(502), SessionState.UNREACHABLE),
        ("jw", httpx2.Response(200, text="<html>维护中"), SessionState.UNREACHABLE),
        ("v", httpx2.Response(200, text="<html>维护中"), SessionState.UNREACHABLE),
    ],
)
async def test_a_session_is_expired_only_when_the_server_says_so(
    domain: str,
    response: httpx2.Response,
    state: SessionState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_transport(monkeypatch, lambda _request: response)
    cookies = {**_JW_COOKIES, "access_token": "t"}
    assert (await check_cookies_detailed(cookies, domain)).state is state


async def test_cookie_check_without_cookies_never_hits_the_network() -> None:
    check = await check_cookies_detailed({}, "jw")
    assert check.state is SessionState.EXPIRED


@posix_only
def test_session_files_are_owner_only(tmp_path: Path) -> None:
    """A saved SESSION/token pair is as good as the account itself."""
    paths = LoginPaths.create(tmp_path)
    write_cookie_cache(paths, "jw", {"SESSION": "s", "token": "t"})
    mode = stat.S_IMODE(paths.cookie_cache_path("jw").stat().st_mode)
    assert mode & 0o077 == 0
    assert stat.S_IMODE(paths.state_dir.stat().st_mode) & 0o077 == 0
    assert stat.S_IMODE(paths.log_dir.stat().st_mode) & 0o077 == 0


def _session_with_credentials(tmp_path: Path) -> LoginSession:
    paths = LoginPaths.create(tmp_path)
    write_settings(LoginSettings(username="2021201212"), paths)
    return LoginSession(paths=paths, voice=ConsoleVoice(Console(file=StringIO())))


class Attempt(NamedTuple):
    headless: bool
    wait_for_human: bool
    automatic: bool
    """Whether it was allowed to submit the form."""


def _record_attempts(
    monkeypatch: pytest.MonkeyPatch, outcomes: list[dict[str, str] | Exception]
) -> list[Attempt]:
    attempts: list[Attempt] = []

    async def fake_sign_in_once(
        _self: LoginSession,
        _domain: str,
        *,
        headless: bool,
        wait_for_human: bool,
        automatic: bool,
        **_kw: object,
    ) -> dict[str, str]:
        attempts.append(Attempt(headless, wait_for_human, automatic))
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(LoginSession, "_sign_in_once", fake_sign_in_once)
    return attempts


async def test_with_credentials_the_automatic_attempt_is_headless(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nobody needs to watch a form fill itself in, and nothing should pop up
    in the middle of a run."""
    session = _session_with_credentials(tmp_path)
    attempts = _record_attempts(monkeypatch, [{"SESSION": "s"}])

    cookies = await session.interactive_login(password="secret")

    assert cookies == {"SESSION": "s"}
    assert attempts == [(True, False, True)]


async def test_a_window_opens_only_when_the_quiet_attempt_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _session_with_credentials(tmp_path)
    attempts = _record_attempts(
        monkeypatch, [TimeoutError("captcha unread"), {"SESSION": "s"}]
    )

    await session.interactive_login(password="secret")

    # Headless and alone first; then a window, for a person.
    assert attempts == [(True, False, True), (False, True, False)]


async def test_mid_run_there_is_no_window_to_fall_back_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _session_with_credentials(tmp_path)
    attempts = _record_attempts(monkeypatch, [TimeoutError("captcha unread")])

    with pytest.raises(TimeoutError):
        await session.interactive_login(password="secret", wait_for_human=False)

    assert attempts == [(True, False, True)]


async def test_without_credentials_the_window_opens_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """There is nothing to submit, so a headless browser could only wait."""
    session = LoginSession(
        paths=LoginPaths.create(tmp_path), voice=ConsoleVoice(Console(file=StringIO()))
    )
    attempts = _record_attempts(monkeypatch, [{"SESSION": "s"}])

    await session.interactive_login()

    assert attempts == [(False, True, False)]


class _FakeContext:
    """A browser context whose cookie jar fills in after a few polls."""

    def __init__(self, *, after: int, closed: bool = False) -> None:
        self.after = after
        self.closed = closed
        self.polls = 0
        self.saved = 0

    async def cookies(self, _urls: list[str]) -> list[dict[str, str]]:
        from playwright.async_api import Error as PlaywrightError

        self.polls += 1
        if self.closed:
            raise PlaywrightError("Target page, context or browser has been closed")
        if self.polls < self.after:
            return []
        return [{"name": "SESSION", "value": "s"}, {"name": "token", "value": "t"}]

    async def storage_state(self) -> dict[str, object]:
        self.saved += 1
        return {}


async def test_the_session_poll_saves_the_moment_the_cookies_appear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No Enter to press: anything the user has to do twice is a step worth
    deleting."""

    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    session = LoginSession(
        paths=LoginPaths.create(tmp_path), voice=ConsoleVoice(Console(file=StringIO()))
    )
    context = _FakeContext(after=3)

    cookies = await session._await_session(
        cast(Any, context), {}, domain="jw", seconds=60
    )

    assert cookies == {"SESSION": "s", "token": "t"}
    assert context.polls == 3
    assert context.saved == 1
    assert session.paths.storage_state_path("jw").exists()


async def test_no_time_to_wait_still_looks_once(tmp_path: Path) -> None:
    """After an attempt that submitted nothing there is nothing to settle, but
    a profile signed in already still counts."""
    session = LoginSession(
        paths=LoginPaths.create(tmp_path), voice=ConsoleVoice(Console(file=StringIO()))
    )

    signed_in = _FakeContext(after=1)
    cookies = await session._await_session(
        cast(Any, signed_in), {}, domain="jw", seconds=0
    )
    assert cookies == {"SESSION": "s", "token": "t"}

    signed_out = _FakeContext(after=2)
    with pytest.raises(TimeoutError):
        await session._await_session(cast(Any, signed_out), {}, domain="jw", seconds=0)
    assert signed_out.polls == 1


async def test_a_closed_browser_is_its_own_kind_of_failure(tmp_path: Path) -> None:
    from ruclogin.auth import _BrowserClosedError

    session = LoginSession(
        paths=LoginPaths.create(tmp_path), voice=ConsoleVoice(Console(file=StringIO()))
    )

    with pytest.raises(_BrowserClosedError):
        await session._await_session(
            cast(Any, _FakeContext(after=1, closed=True)), {}, domain="jw", seconds=60
        )


async def test_a_browser_never_downloaded_says_how_to_get_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not "the login page will not open", which reads as the network."""

    @asynccontextmanager
    async def missing(*_args: object, **_kwargs: object) -> AsyncGenerator[None]:
        raise PlaywrightError(
            "BrowserType.launch_persistent_context: Executable doesn't exist at "
            "/home/u/.cache/ms-playwright/chromium-1/chrome-linux/chrome"
        )
        yield

    monkeypatch.setattr("ruclogin.auth.async_playwright", nullcontext)
    monkeypatch.setattr(LoginSession, "_browser", missing)
    session = LoginSession(paths=LoginPaths.create(tmp_path))

    with pytest.raises(RuntimeError, match="playwright install chromium"):
        await session.interactive_login(
            username="u", password="p", wait_for_human=False
        )


async def test_a_network_failure_is_a_sign_in_that_did_not_finish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Playwright's own error is turned into a failed sign-in, not let escape."""

    @asynccontextmanager
    async def offline(*_args: object, **_kwargs: object) -> AsyncGenerator[None]:
        raise PlaywrightError("net::ERR_INTERNET_DISCONNECTED\nCall log: ...")
        yield

    monkeypatch.setattr("ruclogin.auth.async_playwright", nullcontext)
    monkeypatch.setattr(LoginSession, "_browser", offline)
    session = LoginSession(paths=LoginPaths.create(tmp_path))

    with pytest.raises(RuntimeError, match="ERR_INTERNET_DISCONNECTED"):
        await session.interactive_login(
            username="u", password="p", wait_for_human=False
        )


@pytest.mark.parametrize(
    ("state", "signs_in"),
    [
        (SessionState.VALID, False),
        (SessionState.UNREACHABLE, False),
        (SessionState.EXPIRED, True),
    ],
)
async def test_an_expired_session_is_never_handed_out(
    state: SessionState,
    signs_in: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def check(*_args: object, **_kwargs: object) -> CookieCheck:
        return CookieCheck(state=state)

    async def sign_in(*_args: object, **_kwargs: object) -> dict[str, str]:
        return {"SESSION": "fresh", "token": "fresh"}

    monkeypatch.setattr("ruclogin.auth.check_cookies_detailed", check)
    monkeypatch.setattr(LoginSession, "interactive_login", sign_in)
    paths = LoginPaths.create(tmp_path)
    write_cookie_cache(paths, "jw", {"SESSION": "old", "token": "old"})

    cookies = await LoginSession(paths=paths).ensure_session("jw")

    assert cookies["SESSION"] == ("fresh" if signs_in else "old")


async def test_an_automatic_sign_in_that_hangs_is_given_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def hang(*_args: object, **_kwargs: object) -> None:
        await asyncio.sleep(3600)

    monkeypatch.setattr("ruclogin.auth.AUTOMATIC_SIGN_IN_SECONDS", 0.01)
    monkeypatch.setattr(LoginSession, "_sign_in_once", hang)
    session = LoginSession(paths=LoginPaths.create(tmp_path))

    with pytest.raises(TimeoutError, match="没有登录成功"):
        await session.interactive_login(
            username="u", password="p", wait_for_human=False
        )


async def test_a_session_saved_while_checking_is_taken_not_signed_in_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another tool signed in during the (seconds-long) check of the old one."""
    paths = LoginPaths.create(tmp_path)
    write_cookie_cache(paths, "jw", {"SESSION": "old", "token": "old"})
    signed_in: list[str] = []

    async def expired_meanwhile_renewed(
        *_args: object, **_kwargs: object
    ) -> CookieCheck:
        write_cookie_cache(paths, "jw", {"SESSION": "fresh", "token": "fresh"})
        return CookieCheck(state=SessionState.EXPIRED)

    async def sign_in_once(
        _self: LoginSession, domain: str, **_kwargs: object
    ) -> dict[str, str]:
        signed_in.append(domain)
        return {"SESSION": "mine", "token": "mine"}

    monkeypatch.setattr(
        "ruclogin.auth.check_cookies_detailed", expired_meanwhile_renewed
    )
    monkeypatch.setattr(LoginSession, "_sign_in_once", sign_in_once)

    cookies = await LoginSession(paths=paths).ensure_session("jw")

    assert cookies == {"SESSION": "fresh", "token": "fresh"}
    assert signed_in == []


async def test_a_lock_held_too_long_is_given_up_in_chinese(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from filelock import AsyncFileLock

    monkeypatch.setattr("ruclogin.auth.AUTOMATIC_SIGN_IN_SECONDS", 0.05)
    paths = LoginPaths.create(tmp_path)
    paths.ensure()
    other = AsyncFileLock(paths.lock_path("jw"), thread_local=False)
    await other.acquire()
    try:
        with pytest.raises(TimeoutError, match="另一个工具登录超过"):
            await LoginSession(paths=paths).interactive_login(
                username="u", password="p", wait_for_human=False
            )
    finally:
        await other.release()


async def test_waiting_for_the_lock_and_signing_in_share_one_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Callers plan around AUTOMATIC_SIGN_IN_SECONDS, not twice that."""
    from filelock import AsyncFileLock

    async def hang(*_args: object, **_kwargs: object) -> None:
        await asyncio.sleep(3600)

    monkeypatch.setattr("ruclogin.auth.AUTOMATIC_SIGN_IN_SECONDS", 0.4)
    monkeypatch.setattr(LoginSession, "_sign_in_once", hang)
    paths = LoginPaths.create(tmp_path)
    paths.ensure()
    other = AsyncFileLock(paths.lock_path("jw"), thread_local=False)
    await other.acquire()

    async def release_later() -> None:
        await asyncio.sleep(0.3)
        await other.release()

    loop = asyncio.get_running_loop()
    started = loop.time()
    releaser = asyncio.create_task(release_later())
    with pytest.raises(TimeoutError, match="没有登录成功"):
        await LoginSession(paths=paths).interactive_login(
            username="u", password="p", wait_for_human=False
        )
    await releaser
    assert loop.time() - started < 0.6


async def test_with_nobody_there_and_no_credentials_it_says_so_at_once(
    tmp_path: Path,
) -> None:
    session = LoginSession(paths=LoginPaths.create(tmp_path))
    with pytest.raises(MissingCredentialsError, match="ruclogin credentials"):
        await session.ensure_session("jw", wait_for_human=False)


async def test_two_tools_signing_in_at_once_sign_in_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """They share a browser profile, so the second waits for the first."""
    paths = LoginPaths.create(tmp_path)
    signed_in: list[str] = []

    async def sign_in_once(
        self: LoginSession, domain: str, **_kwargs: object
    ) -> dict[str, str]:
        signed_in.append(domain)
        await asyncio.sleep(0.1)
        cookies = {"SESSION": "fresh", "token": "fresh"}
        write_cookie_cache(self.paths, domain, cookies)
        return cookies

    monkeypatch.setattr(LoginSession, "_sign_in_once", sign_in_once)
    screens = [StringIO(), StringIO()]
    both = await asyncio.gather(
        *(
            LoginSession(
                paths=paths, voice=ConsoleVoice(Console(file=screen))
            ).interactive_login("jw", username="u", password="p", wait_for_human=False)
            for screen in screens
        )
    )

    assert signed_in == ["jw"]
    assert both[0] == both[1] == {"SESSION": "fresh", "token": "fresh"}
    # The one that waited says so, rather than looking hung.
    said = [screen.getvalue() for screen in screens]
    assert sum("另一个工具正在登录" in text for text in said) == 1


async def test_the_window_after_a_failed_attempt_does_not_submit_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window after a failed automatic attempt only fills the form in.

    Submitting is the person's call there: the automatic attempt has already
    spent its budget.
    """
    session = _session_with_credentials(tmp_path)
    attempts = _record_attempts(
        monkeypatch, [RuntimeError("系统维护中"), {"SESSION": "s"}]
    )
    await session.interactive_login(password="secret")
    assert [attempt.automatic for attempt in attempts] == [True, False]


async def test_a_wrong_password_stops_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No window to wait in: it would only invite the same password again."""
    from ruclogin import WrongPasswordError

    session = _session_with_credentials(tmp_path)
    attempts = _record_attempts(monkeypatch, [WrongPasswordError()])
    with pytest.raises(WrongPasswordError, match="学号或密码错误"):
        await session.interactive_login(password="secret")
    assert len(attempts) == 1


async def test_a_rejected_saved_password_is_forgotten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kept, it would be sent again by every later sign-in, toward a lockout."""
    from ruclogin import WrongPasswordError

    paths = LoginPaths.create(tmp_path)
    write_settings(LoginSettings(username="2021201212", password="old"), paths)
    session = LoginSession(paths=paths, voice=ConsoleVoice(Console(file=StringIO())))
    _record_attempts(monkeypatch, [WrongPasswordError()])

    with pytest.raises(WrongPasswordError, match="保存的密码已清除"):
        await session.interactive_login(wait_for_human=False)

    saved = load_settings(paths)
    assert (saved.username, saved.password) == ("2021201212", "")
    with pytest.raises(MissingCredentialsError):
        await LoginSession(paths=paths).interactive_login(wait_for_human=False)


async def test_a_rejected_password_given_by_hand_leaves_the_saved_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ruclogin import WrongPasswordError

    paths = LoginPaths.create(tmp_path)
    write_settings(LoginSettings(username="2021201212", password="saved"), paths)
    session = LoginSession(paths=paths, voice=ConsoleVoice(Console(file=StringIO())))
    _record_attempts(monkeypatch, [WrongPasswordError()])

    with pytest.raises(WrongPasswordError) as raised:
        await session.interactive_login(password="typo")

    assert not raised.value.forgotten
    assert load_settings(paths).password == "saved"


async def test_a_locked_account_stops_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No window either: any submission while locked prolongs the lock."""
    from ruclogin import AccountLockedError

    session = _session_with_credentials(tmp_path)
    attempts = _record_attempts(monkeypatch, [AccountLockedError()])
    with pytest.raises(AccountLockedError, match="锁定"):
        await session.interactive_login(password="secret")
    assert len(attempts) == 1


async def test_a_half_written_session_file_is_ignored(tmp_path: Path) -> None:
    """A broken file reads as no session, not as a JSON error on every sign-in."""
    paths = LoginPaths.create(tmp_path)
    paths.ensure()
    paths.cookie_cache_path("jw").write_text('{"SESSION": "s', encoding="utf-8")
    paths.storage_state_path("jw").write_text('{"cookies": [', encoding="utf-8")
    assert await LoginSession(paths=paths).saved_session("jw") is None
    write_cookie_cache(paths, "jw", {"SESSION": "s", "token": "t"})
    assert await LoginSession(paths=paths).saved_session("jw") is not None
    assert [p.name for p in paths.state_dir.iterdir() if p.name.startswith(".")] == []


async def test_reading_the_saved_session_writes_nothing(tmp_path: Path) -> None:
    """A read without the lock must not put an old session over a new one."""
    paths = LoginPaths.create(tmp_path)
    write_cookie_cache(paths, "jw", {"SESSION": "s", "token": "t"})
    cache = paths.cookie_cache_path("jw")
    before = cache.stat().st_mtime_ns
    assert await LoginSession(paths=paths).saved_session("jw") is not None
    assert cache.stat().st_mtime_ns == before


class _FakeForm:
    """Just enough of a login page for `_try_automatic_login`; counts submits."""

    def __init__(self) -> None:
        self.first = self
        self.submitted = 0

    def locator(self, _selector: str) -> Self:
        return self

    async def fill(self, *_args: object, **_kwargs: object) -> None:
        return

    async def click(self, *_args: object, **_kwargs: object) -> None:
        # Only the login button is clicked through this path; captcha
        # refreshes go through `_read_a_code`, which is replaced below.
        self.submitted += 1


async def _try_with(
    monkeypatch: pytest.MonkeyPatch,
    form: _FakeForm,
    *,
    code: str | None,
    alerts: list[str],
    signs_in_after: int | None = None,
) -> Any:
    """Run the automatic attempt against *form*; *alerts* is the page's
    reply to each submission in turn."""
    from ruclogin import auth
    from ruclogin.captcha import CaptchaReader

    async def read_a_code(*_args: object) -> str | None:
        return code

    async def refusal_text(*_args: object) -> str:
        return alerts[form.submitted - 1]

    async def nothing(*_args: object, **_kwargs: object) -> None:
        return

    async def signed_in() -> bool:
        return signs_in_after is not None and form.submitted >= signs_in_after

    monkeypatch.setattr(auth, "_read_a_code", read_a_code)
    monkeypatch.setattr(auth, "_refusal_text", refusal_text)
    monkeypatch.setattr(auth, "_try_prefill", nothing)
    monkeypatch.setattr(auth.asyncio, "sleep", nothing)
    return await auth._try_automatic_login(
        cast(Any, form),
        username="2021201212",
        password="secret",
        reader=CaptchaReader(),
        signed_in=signed_in,
    )


CAPTCHA_WRONG = "验证码不正确或已失效,请重试！"


async def test_a_wrong_captcha_is_submitted_at_most_three_times(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only submissions count against an account, so they are capped."""
    from ruclogin.auth import MAX_SUBMISSIONS

    form = _FakeForm()
    reason = await _try_with(
        monkeypatch, form, code="a7Kq", alerts=[CAPTCHA_WRONG] * 10
    )
    assert form.submitted == MAX_SUBMISSIONS == 3
    assert reason is not None
    assert "3 次验证码都没有通过" in reason.reason
    assert reason.submitted


async def test_a_wrong_captcha_is_tried_again_until_it_works(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    form = _FakeForm()
    reason = await _try_with(
        monkeypatch, form, code="a7Kq", alerts=[CAPTCHA_WRONG] * 10, signs_in_after=2
    )
    assert reason is None
    assert form.submitted == 2


async def test_an_unreadable_captcha_is_never_submitted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A guess at an unreadable code would spend a submission on nothing."""
    form = _FakeForm()
    reason = await _try_with(monkeypatch, form, code=None, alerts=[])
    assert form.submitted == 0
    assert reason is not None
    assert "验证码识别不出来" in reason.reason
    # So there is nothing to wait for before the window opens.
    assert not reason.submitted


async def test_an_unknown_refusal_stops_after_one_submission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Guessing "probably the captcha" is how accounts get locked.

    The reason the user sees is the page's own words, not a timeout.
    """
    form = _FakeForm()
    reason = await _try_with(monkeypatch, form, code="a7Kq", alerts=["系统维护中"] * 3)
    assert form.submitted == 1
    assert reason.reason == "登录页面提示：系统维护中"


async def test_a_wrong_password_is_submitted_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ruclogin import WrongPasswordError

    form = _FakeForm()
    with pytest.raises(WrongPasswordError):
        await _try_with(monkeypatch, form, code="a7Kq", alerts=["用户名或密码错误"] * 3)
    assert form.submitted == 1


async def test_the_chosen_browser_is_the_one_launched(tmp_path: Path) -> None:
    """Each in its own profile: one engine cannot read another's."""
    from ruclogin.auth import _launch_persistent_context, _LaunchPlan

    launched: list[tuple[str, str]] = []

    class Engine:
        def __init__(self, name: str) -> None:
            self.name = name

        async def launch_persistent_context(
            self, *, user_data_dir: str, **_options: object
        ) -> None:
            launched.append((self.name, user_data_dir))

    class FakePlaywright:
        chromium = Engine("chromium")
        firefox = Engine("firefox")
        webkit = Engine("webkit")

    paths = LoginPaths.create(tmp_path)
    settings = LoginSettings(browser="firefox")
    plan = _LaunchPlan(
        settings.browser, True, paths.browser_profile_dir("jw", settings.browser)
    )
    await _launch_persistent_context(cast(Any, FakePlaywright()), plan)

    assert launched == [("firefox", str(paths.state_dir / "jw_firefox_profile"))]
