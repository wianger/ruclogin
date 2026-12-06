"""Reading the sign-on captcha, and knowing when to stop trying.

The asymmetry these tests protect: reading an image and asking for a fresh one
cost nothing, while *submitting* a guess is the only thing ever counted against
an account. So a misread is thrown away rather than sent, and a refusal that is
not positively identified as the captcha's fault ends the attempt.
"""

from __future__ import annotations

import base64

import pytest

from ruclogin.captcha import (
    CaptchaReader,
    Recogniser,
    Refusal,
    classify_refusal,
    decode_image_source,
    looks_like_a_code,
)


class StubRecogniser:
    def __init__(self, *results: str) -> None:
        self.results = list(results)
        self.seen: list[bytes] = []

    def classification(self, image: bytes) -> str:
        self.seen.append(image)
        return self.results.pop(0) if self.results else ""


def test_the_image_comes_out_of_the_page_itself() -> None:
    """A `data:` URI, so reading the captcha is not a request to anyone."""
    raw = b"\x89PNG fake"
    src = "data:image/png;base64," + base64.b64encode(raw).decode()

    assert decode_image_source(src) == raw


@pytest.mark.parametrize(
    "src",
    [
        "data:image/png;base64,abc",  # cut short: not a multiple of four
        "data:image/png;base64,",
        "https://jw.ruc.edu.cn/captcha.png",
        "",
    ],
)
def test_an_image_that_holds_no_data_reads_as_none(src: str) -> None:
    """Not a crash: the sign-in falls back to the window instead."""
    assert decode_image_source(src) is None


async def test_a_broken_captcha_image_is_unreadable_not_fatal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    from typing import Any, cast

    from ruclogin.auth import MAX_REFRESHES, _read_a_code

    real_sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda _seconds: real_sleep(0))

    class Element:
        refreshed = 0

        async def get_attribute(self, _name: str, **_kwargs: object) -> str:
            return "data:image/png;base64,abc"

        async def click(self, **_kwargs: object) -> None:
            self.refreshed += 1

    element = Element()

    class Locator:
        first = element

    class Page:
        def locator(self, _selector: str) -> Locator:
            return Locator()

    recogniser = StubRecogniser("a7Kq")
    reader = CaptchaReader(recogniser)
    assert await _read_a_code(cast(Any, Page()), reader) is None
    # Each broken image was refreshed, and none reached the reader.
    assert element.refreshed == MAX_REFRESHES
    assert recogniser.seen == []


@pytest.mark.parametrize(
    ("text", "valid"),
    [
        ("a7Kq", True),
        ("1234", True),
        ("abc", False),
        ("abcde", False),
        ("ab c", False),
        ("验证码1", False),
        ("", False),
    ],
)
def test_only_a_four_character_code_is_worth_submitting(text: str, valid: bool) -> None:
    assert looks_like_a_code(text) is valid


def test_a_misread_is_thrown_away_rather_than_submitted() -> None:
    reader = CaptchaReader(StubRecogniser("nope!"))

    assert reader.read(b"image") is None


def test_a_well_shaped_read_is_returned() -> None:
    reader = CaptchaReader(StubRecogniser("  a7Kq "))

    assert reader.read(b"image") == "a7Kq"


def test_a_reader_that_throws_is_not_a_crash() -> None:
    """An unreadable image is an ordinary outcome, not an error."""

    class Broken:
        def classification(self, image: bytes) -> str:
            del image
            msg = "no model"
            raise RuntimeError(msg)

    assert CaptchaReader(Broken()).read(b"image") is None


def test_a_captcha_complaint_is_worth_another_go() -> None:
    assert classify_refusal("验证码不正确或已失效,请重试！") is Refusal.CAPTCHA


@pytest.mark.parametrize(
    "text",
    ["用户名或密码错误", "账号不存在"],
)
def test_a_credential_complaint_is_never_retried(text: str) -> None:
    """Repeated wrong-password submissions are what lock an account."""
    assert classify_refusal(text) is Refusal.CREDENTIALS


@pytest.mark.parametrize("text", ["密码错误次数过多，账号已锁定", "账号已冻结"])
def test_a_locked_account_is_not_a_wrong_password(text: str) -> None:
    """A new password would not help; asking for one only adds submissions."""
    assert classify_refusal(text) is Refusal.LOCKED


@pytest.mark.parametrize("text", ["", "系统维护中", "something new"])
def test_an_unrecognised_complaint_counts_as_fatal(text: str) -> None:
    """Guessing "probably the captcha" when the page said something else is
    exactly how an account ends up locked, so unknown means stop."""
    assert classify_refusal(text) is not Refusal.CAPTCHA


def test_a_reader_that_cannot_load_says_why() -> None:
    """A missing model fails every image; that is a setup problem to report."""

    class Unloadable(CaptchaReader):
        @property
        def recogniser(self) -> Recogniser:
            msg = "No module named 'onnxruntime'"
            raise ImportError(msg)

    with pytest.raises(RuntimeError, match="验证码识别组件加载失败"):
        Unloadable().read(b"image")
