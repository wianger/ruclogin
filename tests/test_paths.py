import os
import stat
from pathlib import Path

import pytest

from ruclogin.paths import LoginPaths, normalize_domain
from ruclogin.settings import LoginSettings, load_settings, write_settings


def test_normalize_domain() -> None:
    assert normalize_domain("jw.ruc.edu.cn") == "jw"
    assert normalize_domain("v") == "v"


def test_a_save_cut_short_keeps_the_old_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Overwritten in place, a crash mid-write took the password with it."""
    paths = LoginPaths.create(tmp_path)
    write_settings(LoginSettings(username="2020", password="secret"), paths)
    before = paths.config_file.read_bytes()

    def disk_full(_fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", disk_full)
    with pytest.raises(OSError, match="No space"):
        write_settings(LoginSettings(username="2021", password="other"), paths)
    monkeypatch.undo()

    assert paths.config_file.read_bytes() == before
    assert load_settings(paths).password == "secret"
    # No half-written sibling left behind, password and all.
    assert [p.name for p in paths.config_dir.iterdir() if p.is_file()] == [
        "config.toml"
    ]


def test_the_config_is_owner_only(tmp_path: Path) -> None:
    paths = LoginPaths.create(tmp_path)
    write_settings(LoginSettings(username="2020", password="secret"), paths)
    assert stat.S_IMODE(paths.config_file.stat().st_mode) == 0o600
