# ruclogin

Open the RUC single sign-on page with Playwright and keep the authenticated
session around for other tools to use.

## Install

Needs Python 3.14. Install uv from https://docs.astral.sh/uv/, then:

```bash
uv tool install ruclogin
playwright install chromium
```

Or `pip install ruclogin` into an existing environment.

## Usage

```bash
ruclogin login    # sign in manually, save the session
ruclogin check    # verify the saved session is still valid
ruclogin paths    # show where state and config live
ruclogin reset    # delete session state and credentials
```

You complete the sign-in yourself in the browser — captcha, QR code or 2FA. The
session is polled for and saved the moment it becomes valid, then the browser closes
on its own; there is nothing to confirm in the terminal. Just don't close the browser
yourself before that happens: `SESSION` and `token` are session cookies and do not
survive it.

There is no OCR and no captcha bypass; Selenium, Selenium Wire, webdriver_manager,
ddddocr and onnxruntime are all gone.

The session is stored as a Playwright `storage_state` file plus a cookie JSON under
the directories reported by `ruclogin paths`. Passwords go to the system keyring,
never to the config file, unless `--allow-plaintext-password` is passed explicitly.

Playwright's bundled Chromium is used by default; `--browser chrome` or
`--browser msedge` will use a system install and fall back to the bundled build if
that channel is unavailable.

## Library

```python
from ruclogin import LoginSession, check_cookies_async

session = LoginSession()
cookies = await session.get_cookies(cache=True, domain="jw")
message = await check_cookies_async(cookies, "jw")
```
