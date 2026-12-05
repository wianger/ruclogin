import stat
import sys
from pathlib import Path

import pytest

from ruclogin.paths import LoginPaths
from ruclogin.settings import LoginSettings, load_settings, write_settings


def test_only_browsers_playwright_downloads_are_accepted() -> None:
    assert LoginSettings(browser=" WebKit ").browser == "webkit"
    assert LoginSettings().browser == "chromium"
    for system_browser in ["chrome", "msedge"]:
        with pytest.raises(ValueError, match="chromium、firefox、webkit"):
            LoginSettings(browser=system_browser)


def test_an_unknown_login_key_is_an_error(tmp_path: Path) -> None:
    paths = LoginPaths.create(tmp_path)
    paths.ensure()
    paths.config_file.write_text("[login]\nbrowsers = 'chrome'\n", encoding="utf-8")
    with pytest.raises(ValueError, match="不认识的设置") as caught:
        load_settings(paths)
    assert "browsers" in str(caught.value)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_written_config_is_owner_only(tmp_path: Path) -> None:
    paths = LoginPaths.create(tmp_path)
    write_settings(LoginSettings(username="u"), paths)
    assert stat.S_IMODE(paths.config_file.stat().st_mode) & 0o077 == 0
