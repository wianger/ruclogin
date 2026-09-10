from __future__ import annotations

import base64
import logging
from enum import Enum
from typing import Protocol, cast

LOGGER = logging.getLogger("ruclogin")

# The single sign-on's captcha is always four alphanumerics. Anything else the
# reader produces is a misread, and the cheapest thing to do with a misread is
# throw it away -- see `CaptchaReader`.
CODE_LENGTH = 4


class Recogniser(Protocol):
    """Whatever turns a captcha image into text. `ddddocr`, in practice."""

    def classification(self, image: bytes) -> str: ...


def decode_image_source(src: str) -> bytes:
    """Read the bytes out of an `<img src>`.

    The captcha arrives as a `data:` URI already in the page, so reading it
    costs no request and cannot be seen as one.
    """
    _, _, payload = src.partition(",")
    return base64.b64decode(payload)


def looks_like_a_code(text: str) -> bool:
    return len(text) == CODE_LENGTH and text.isalnum() and text.isascii()


class Refusal(Enum):
    """Why a sign-in was turned away, as far as the page will say."""

    CAPTCHA = "captcha"
    """The code was wrong or stale. Free to try again: nothing was spent."""
    CREDENTIALS = "credentials"
    """The username or password was wrong. Never try that again automatically."""
    UNKNOWN = "unknown"
    """Something else. Treated as fatal, deliberately -- see `classify_refusal`."""


# Verbatim fragments of the page's own refusal text. Only a positively
# recognised captcha complaint is worth another submission.
_CAPTCHA_MARKERS = ("验证码",)
_CREDENTIAL_MARKERS = ("密码", "用户名", "账号", "锁定", "冻结")


def classify_refusal(alert_text: str) -> Refusal:
    """Read the page's complaint, erring towards stopping.

    Only a recognised captcha complaint returns `CAPTCHA`, and only `CAPTCHA`
    is ever retried. Anything unrecognised counts as fatal on purpose: the
    thing that locks an account is submitting a wrong password repeatedly, and
    a classifier that guesses "probably the captcha" when it does not know is
    precisely how that happens.
    """
    text = alert_text.strip()
    if not text:
        return Refusal.UNKNOWN
    if any(marker in text for marker in _CREDENTIAL_MARKERS):
        return Refusal.CREDENTIALS
    if any(marker in text for marker in _CAPTCHA_MARKERS):
        return Refusal.CAPTCHA
    return Refusal.UNKNOWN


class CaptchaReader:
    """Reads the four characters out of a captcha image.

    Two budgets, and the difference between them is the whole design. Reading
    an image and asking for a fresh one are free and unlimited-ish: nothing is
    submitted, nothing is counted against the account. *Submitting* a guess is
    what costs something. So a misread is never submitted -- the image is
    simply refreshed and read again -- and the caller's small submission budget
    is spent only on guesses that at least have the right shape.
    """

    def __init__(self, recogniser: Recogniser | None = None) -> None:
        self._recogniser = recogniser

    @property
    def recogniser(self) -> Recogniser:
        if self._recogniser is None:
            # Imported here, not at module scope: it drags in onnxruntime, and
            # a command that only reads a saved session should not pay for a
            # machine-learning runtime to start up.
            import ddddocr  # pyright: ignore[reportMissingTypeStubs]

            self._recogniser = cast(
                Recogniser,
                ddddocr.DdddOcr(show_ad=False),  # pyright: ignore[reportUnknownMemberType]
            )
        return self._recogniser

    def read(self, image: bytes) -> str | None:
        """The code in *image*, or None when the result is not code-shaped."""
        try:
            text = self.recogniser.classification(image).strip()
        except Exception:
            LOGGER.debug("Captcha reader failed on an image", exc_info=True)
            return None
        return text if looks_like_a_code(text) else None
