import os
import tempfile
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from platformdirs import user_config_path, user_log_path, user_state_path

APP_NAME = "ruclogin"
APP_AUTHOR = "RUC"


def restrict_to_owner(path: Path) -> None:
    """Make a file or directory owner-only.

    A saved SESSION/token pair is as good as the account itself. Best effort:
    Windows and some filesystems do not support the change.
    """
    with suppress(OSError):
        path.chmod(0o700 if path.is_dir() else 0o600)


def write_atomically(path: Path, content: str | bytes) -> None:
    """Replace *path* with *content* in one step, or leave it as it was.

    A write cut short must not leave half a config or an empty course list,
    so a sibling file is written and renamed over the original; another
    process never reads half of it either. The sibling is owner-only from
    the start (mkstemp's 0600): what goes through here is a password, a
    session or a captured request.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8") if isinstance(content, str) else content
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    scratch = Path(name)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        for attempt in range(5):
            try:
                scratch.replace(path)
                return
            except PermissionError:
                # Windows refuses while another process has the file open.
                if attempt == 4:
                    raise
                time.sleep(0.1)
    finally:
        scratch.unlink(missing_ok=True)


def normalize_domain(domain: str) -> str:
    head = domain.split(".", maxsplit=1)[0].lower()
    if head in {"jw", "v"}:
        return head
    msg = "domain 只能是 jw、jw.ruc.edu.cn、v 或 v.ruc.edu.cn"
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

    def browser_profile_dir(self, domain: str, browser: str) -> Path:
        """One per browser: a profile one engine wrote, another cannot read."""
        return self.state_dir / f"{normalize_domain(domain)}_{browser}_profile"

    def lock_path(self, domain: str) -> Path:
        """Held by whichever tool is signing in."""
        return self.state_dir / f"{normalize_domain(domain)}.lock"

    def trace_path(self, prefix: str) -> Path:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        return self.log_dir / f"{prefix}-{stamp}.zip"

    def ensure(self) -> None:
        for path in [self.config_dir, self.log_dir, self.state_dir]:
            path.mkdir(parents=True, exist_ok=True)
        restrict_to_owner(self.state_dir)
        # A trace of a sign-in has the password in it.
        restrict_to_owner(self.log_dir)
