import stat
import sys
from pathlib import Path

from ruclogin.credentials import (
    clear_credentials,
    get_username_and_password,
    update_username_and_password,
)
from ruclogin.paths import LoginPaths


def test_the_config_holding_the_password_is_owner_only(tmp_path: Path) -> None:
    paths = LoginPaths.create(tmp_path)
    update_username_and_password("student", "hunter2", paths=paths)
    update_username_and_password(password="hunter3", paths=paths)

    assert get_username_and_password(paths) == ("student", "hunter3")
    if sys.platform != "win32":
        assert stat.S_IMODE(paths.config_file.stat().st_mode) == 0o600

    clear_credentials(paths)
    assert get_username_and_password(paths) == ("", "")
