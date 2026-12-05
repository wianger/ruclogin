from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from platformdirs import user_config_path, user_log_path, user_state_path

APP_NAME = "ruclogin"
APP_AUTHOR = "RUC"


def restrict_to_owner(path: Path) -> None:
    """Make a file or directory owner-only.

    A saved SESSION/token pair is as good as the account itself, and the
    default 0644 leaves it readable by anyone on a shared or lab machine.
    Best effort: on Windows only the read-only bit is meaningful, and a
    filesystem may not support the change at all.
    """
    with suppress(OSError):
        path.chmod(0o700 if path.is_dir() else 0o600)


def normalize_domain(domain: str) -> str:
    head = domain.split(".", maxsplit=1)[0].lower()
    if head in {"jw", "v"}:
        return head
    msg = "domain must be one of: jw, jw.ruc.edu.cn, v, v.ruc.edu.cn"
    raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class LoginPaths:
    config_dir: Path
    log_dir: Path
    state_dir: Path

    @classmethod
    def create(cls, config_dir: str | Path | None = None) -> LoginPaths:
        if config_dir is not None:
            base = Path(config_dir).expanduser()
            return cls(
                config_dir=base,
                log_dir=base / "logs",
                state_dir=base / "state",
            )
        return cls(
            config_dir=user_config_path(APP_NAME, APP_AUTHOR),
            log_dir=user_log_path(APP_NAME, APP_AUTHOR),
            state_dir=user_state_path(APP_NAME, APP_AUTHOR),
        )

    @property
    def config_file(self) -> Path:
        return self.config_dir / "config.toml"

    def cookie_cache_path(self, domain: str) -> Path:
        return self.state_dir / f"{normalize_domain(domain)}_cookies.json"

    def storage_state_path(self, domain: str) -> Path:
        return self.state_dir / f"{normalize_domain(domain)}_storage_state.json"

    def browser_profile_dir(self, domain: str) -> Path:
        return self.state_dir / f"{normalize_domain(domain)}_profile"

    def lock_path(self, domain: str) -> Path:
        """Held by whichever tool is signing in."""
        return self.state_dir / f"{normalize_domain(domain)}.lock"

    def trace_path(self, prefix: str = "login") -> Path:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        return self.log_dir / f"{prefix}-{stamp}.zip"

    def ensure(self) -> None:
        for path in [self.config_dir, self.log_dir, self.state_dir]:
            path.mkdir(parents=True, exist_ok=True)
        restrict_to_owner(self.state_dir)
        # A trace of a sign-in has the password in it.
        restrict_to_owner(self.log_dir)
