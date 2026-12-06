from __future__ import annotations

import base64
import logging
from enum import Enum
from typing import Protocol, cast

LOGGER = logging.getLogger("ruclogin")

# The sign-on captcha is always four alphanumerics; anything else is a misread.
CODE_LENGTH = 4


class Recogniser(Protocol):
    """Whatever turns a captcha image into text. `ddddocr`, in practice."""

    def classification(self, image: bytes) -> str: ...


def decode_image_source(src: str) -> bytes | None:
    """Read the bytes out of an `<img src>`, or None if it holds none.

    The captcha arrives as a `data:` URI already in the page, so reading it
    costs no request and cannot be seen as one. Anything else -- an address,
    or a URI whose data is cut short -- is an image that cannot be read,
    not a reason to abandon the sign-in.
    """
    _, comma, payload = src.partition(",")
    try:
        image = base64.b64decode(payload)
    except ValueError:
        return None
    return image if comma and image else None


def looks_like_a_code(text: str) -> bool:
    return len(text) == CODE_LENGTH and text.isalnum() and text.isascii()


class Refusal(Enum):
    """Why a sign-in was turned away, as far as the page will say."""

    CAPTCHA = "captcha"
    """The code was wrong or stale. Free to try again: nothing was spent."""
    CREDENTIALS = "credentials"
    """The username or password was wrong. Never try that again automatically."""
    LOCKED = "locked"
    """The account is locked or frozen. Any submission now only prolongs it."""
    UNKNOWN = "unknown"
    """Something else. Treated as fatal, deliberately -- see `classify_refusal`."""


# Verbatim fragments of the page's own refusal text. Only a positively
# recognised captcha complaint is worth another submission.
_CAPTCHA_MARKERS = ("验证码",)
_LOCKED_MARKERS = ("锁定", "冻结")
_CREDENTIAL_MARKERS = ("密码", "用户名", "账号")


def classify_refusal(alert_text: str) -> Refusal:
    """Read the page's complaint, erring towards stopping.

    Only a recognised captcha complaint is retryable. Anything unrecognised is
    fatal on purpose: resubmitting a wrong password is what locks an account.
    """
    text = alert_text.strip()
    if not text:
        return Refusal.UNKNOWN
    # Before the credential markers: "密码错误次数过多，账号已锁定" names both.
    if any(marker in text for marker in _LOCKED_MARKERS):
        return Refusal.LOCKED
    if any(marker in text for marker in _CREDENTIAL_MARKERS):
        return Refusal.CREDENTIALS
    if any(marker in text for marker in _CAPTCHA_MARKERS):
        return Refusal.CAPTCHA
    return Refusal.UNKNOWN


class CaptchaReader:
    """Reads the four characters out of a captcha image.

    Refreshing and reading are free; only submitting counts against the
    account. So a misread is never submitted, only refreshed and read again.
    """

    def __init__(self, recogniser: Recogniser | None = None) -> None:
        self._recogniser = recogniser

    @property
    def recogniser(self) -> Recogniser:
        if self._recogniser is None:
            # Lazy: it pulls in onnxruntime, which commands that only read a
            # saved session should not pay for.
            import ddddocr

            self._recogniser = cast(
                Recogniser,
                ddddocr.DdddOcr(show_ad=False),
            )
        return self._recogniser

    def read(self, image: bytes) -> str | None:
        """The code in *image*, or None when the result is not code-shaped."""
        try:
            recogniser = self.recogniser
        except Exception as exc:
            # Not one bad image: no image will ever be read, and the user
            # needs to know why automatic sign-in never works.
            msg = f"验证码识别组件加载失败（{type(exc).__name__}: {exc}）"
            raise RuntimeError(msg) from exc
        try:
            text = recogniser.classification(image).strip()
        except Exception:
            LOGGER.debug("Captcha reader failed on an image", exc_info=True)
            return None
        return text if looks_like_a_code(text) else None
