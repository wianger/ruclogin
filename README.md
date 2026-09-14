# ruclogin

Sign in to the RUC single sign-on and keep the authenticated session around for
other tools to use. Built for [`ruccourse`](https://pypi.org/project/ruccourse/),
usable on its own.

## Install

Needs Python 3.12 or newer. Install [uv](https://docs.astral.sh/uv/), then:

```bash
uv tool install ruclogin
playwright install chromium
```

Or `pip install ruclogin` into an existing environment.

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
cookies = await session.ensure_session("jw")   # the saved session, or a fresh sign-in
message = await check_cookies_async(cookies, "jw")
```

The rest — how the sign-in decides when to submit and when to give up, and what
`ruccourse` does with the session — is in the
[workspace README](https://github.com/wianger/rucource#readme).
