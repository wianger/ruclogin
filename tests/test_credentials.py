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
from ruclogin.settings import load_settings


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
    with pytest.raises(ValueError, match="Unknown setting") as caught:
        load_settings(paths)
    assert "browsers" in str(caught.value)
