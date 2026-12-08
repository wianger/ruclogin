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


def test_a_broken_config_file_names_itself(tmp_path: Path) -> None:
    paths = LoginPaths.create(tmp_path)
    paths.ensure()
    paths.config_file.write_text("[login]\nbrowser = 'chrome\n", encoding="utf-8")
    with pytest.raises(ValueError, match="格式有误") as caught:
        load_settings(paths)
    assert str(paths.config_file) in str(caught.value)


def test_only_what_differs_from_the_defaults_is_saved(tmp_path: Path) -> None:
    """A default written down outlives a change to it, and a removed setting
    left in the file is an error."""

    paths = LoginPaths.create(tmp_path)
    write_settings(LoginSettings(username="2020", password="secret"), paths)
    text = paths.config_file.read_text(encoding="utf-8")
    assert "username" in text
    assert "browser" not in text
    write_settings(LoginSettings(browser="firefox"), paths)
    text = paths.config_file.read_text(encoding="utf-8")
    assert "browser" in text
    assert "username" not in text
    assert "password" not in text
