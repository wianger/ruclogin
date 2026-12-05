import stat
import sys
from pathlib import Path

import pytest

from ruclogin.credentials import (
    clear_credentials,
    get_username_and_password,
    update_username_and_password,
)
from ruclogin.paths import LoginPaths
from ruclogin.settings import load_settings, write_settings


def test_credentials_are_kept_where_only_the_owner_can_read(tmp_path: Path) -> None:
    paths = LoginPaths.create(tmp_path)
    update_username_and_password("student", "hunter2", paths=paths)
    update_username_and_password(password="hunter3", paths=paths)

    assert get_username_and_password(paths) == ("student", "hunter3")
    if sys.platform != "win32":
        assert stat.S_IMODE(paths.config_file.stat().st_mode) == 0o600

    clear_credentials(paths)
    assert get_username_and_password(paths) == ("", "")


def test_an_unknown_login_key_is_an_error(tmp_path: Path) -> None:
    paths = LoginPaths.create(tmp_path)
    paths.ensure()
    paths.config_file.write_text("[login]\nbrowsers = 'chrome'\n", encoding="utf-8")
    with pytest.raises(ValueError, match="不认识的设置") as caught:
        load_settings(paths)
    assert "browsers" in str(caught.value)


def test_the_environment_does_not_end_up_in_the_config_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A RUCLOGIN_PASSWORD in the environment used to be written to disk."""
    monkeypatch.setenv("RUCLOGIN_PASSWORD", "from-env")
    paths = LoginPaths.create(tmp_path)
    write_settings(load_settings(paths), paths)
    assert "from-env" not in paths.config_file.read_text(encoding="utf-8")
