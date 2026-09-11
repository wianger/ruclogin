"""How a sign-in talks to whoever is watching, without knowing what they watch.

A `LoginSession` used to print to a Rich `Console`. That is right for the
CLI and wrong for a full-screen app, which has a widget for the same lines.
Everything the sign-in has to say goes through this, and the caller decides
where it lands; the console-backed default keeps the CLI exactly as it was.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import AbstractContextManager, contextmanager
from typing import Protocol

from rich.console import Console


class Status(Protocol):
    """A line that is being updated, for as long as something is waited on."""

    def update(self, status: str) -> None: ...


class Voice(Protocol):
    def say(self, text: str) -> None:
        """One line, Rich markup allowed."""
        ...

    def status(self, text: str) -> AbstractContextManager[Status]:
        """A line that stays put and changes, while the block runs."""
        ...


class ConsoleVoice:
    """The CLI's voice: straight to a Rich console."""

    def __init__(self, console: Console | None = None) -> None:
        self.console = console or Console()

    def say(self, text: str) -> None:
        self.console.print(text)

    @contextmanager
    def status(self, text: str) -> Generator[Status]:
        with self.console.status(text) as status:
            yield status


class SilentVoice:
    """Nobody is listening: a run's mid-night sign-in, or a test."""

    def say(self, text: str) -> None:
        del text

    @contextmanager
    def status(self, text: str) -> Generator[Status]:
        del text
        yield self

    def update(self, status: str) -> None:
        del status


class RecordingVoice(SilentVoice):
    """Keeps what was said, for a test to read back."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def say(self, text: str) -> None:
        self.lines.append(text)

    def update(self, status: str) -> None:
        self.lines.append(status)
