"""How a sign-in talks to whoever is watching, without knowing what they watch.

Everything the sign-in has to say goes through this, and the caller decides
where it lands; the default is a Rich console.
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
