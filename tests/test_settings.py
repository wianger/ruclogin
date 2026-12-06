from pathlib import Path

import pytest

from ruclogin.paths import LoginPaths
from ruclogin.settings import LoginSettings, load_settings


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
