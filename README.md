# ruclogin

Sign in to the RUC single sign-on and keep the authenticated session around for
other tools to use: the academic system (`jw`) and the portal (`v`).

## Install

Needs Python 3.12 or newer, [uv](https://docs.astral.sh/uv/), and access to this
private repository. As a command, or in another project:

```bash
uv tool install git+https://github.com/wianger/ruclogin
uv add git+https://github.com/wianger/ruclogin
playwright install chromium
```

Do not install `ruclogin` from PyPI: that is another project.

## Usage

```bash
ruclogin login          # sign in; asks for credentials the first time
ruclogin check          # is the saved session still valid? read-only
ruclogin credentials    # change the stored credentials, or set them without signing in
ruclogin paths          # where state and config live
ruclogin reset          # delete session state, browser profile and credentials
```

`login` tries to sign in on its own: it reads the captcha with `ddddocr` and
submits the form in a headless browser. It submits at most three guesses, never
the same wrong password twice. When that cannot get there — an unreadable
captcha, a second factor — a browser window opens for you to finish in; the
session is saved the moment it becomes valid and the browser closes itself.

The password goes to your system keyring, never to the config file, unless you
pass `--allow-plaintext-password`. Where there is no terminal to type into,
`RUCLOGIN_USERNAME` and `RUCLOGIN_PASSWORD` are read from the environment.

Playwright's bundled Chromium is used by default; `--browser chrome` or
`--browser msedge` uses a system install when one is there.

## Library

```python
from ruclogin import LoginSession, check_cookies_async

session = LoginSession()
cookies = await session.ensure_session("jw")  # the saved session, or a fresh sign-in
message = await check_cookies_async(cookies, "jw")
```

How the sign-in decides when to submit and when to give up is in
[ADR-0001](docs/adr/0001-read-the-captcha.md).
