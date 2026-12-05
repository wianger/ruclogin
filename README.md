# ruclogin

登录人大统一身份认证，并保存登录状态给其他工具使用。支持教务系统（`jw`）和微人大（`v`）。

## 安装

需要 Python 3.12 以上、[uv](https://docs.astral.sh/uv/)，以及这个私有仓库的访问权限。

作为命令安装（`--with-executables-from playwright` 把同一版本的 `playwright` 命令也装上）：

```bash
uv tool install --with-executables-from playwright git+https://github.com/wianger/ruclogin
playwright install chromium
```

或在其他项目里作为依赖：

```bash
uv add git+https://github.com/wianger/ruclogin
uv run playwright install chromium
```

不要从 PyPI 安装 `ruclogin`，那是另一个项目。

## 用法

```bash
ruclogin login          # 登录；第一次会询问学号和密码
ruclogin check          # 检查保存的登录状态是否有效
ruclogin credentials    # 修改保存的学号和密码
ruclogin paths          # 显示配置和状态文件的位置
ruclogin logout         # 删除登录状态、浏览器数据、跟踪记录和学号密码
```

`login` 先在后台自动登录：用 `ddddocr` 识别验证码，最多提交三次，密码错误时不会重试：保存的密码会被清除（以免之后每次登录都再交一次错密码、导致账号被锁），并请你重新输入学号和密码。自动登录不成功时会打开浏览器窗口，由你完成；登录成功后自动保存，浏览器自动关闭。几个工具同时登录时，只有一个去登录，其他的等它完成后直接使用它的登录状态。

学号和密码保存在只有你能读的配置文件里。没有终端时，`ruclogin credentials` 从环境变量 `RUCLOGIN_USERNAME` 和 `RUCLOGIN_PASSWORD` 读取。

只使用 Playwright 自己下载的浏览器，版本和 Playwright 始终配套。默认是 Chromium；`--browser firefox` 或 `--browser webkit` 换成另外两种，换之前先运行 `playwright install firefox`（或 `webkit`）。WebKit 在 Linux 上还需要 `playwright install-deps webkit` 装系统库。

## 作为库使用

```python
from ruclogin import LoginSession

session = LoginSession()
# 服务器还认可保存的登录状态就直接用，否则重新登录
cookies = await session.ensure_session("jw")
# 没人在电脑前时：失败直接抛出 TimeoutError 或 RuntimeError，不打开浏览器等人
cookies = await session.ensure_session("v", wait_for_human=False)
```

自动登录何时提交、何时放弃，见 [ADR-0001](docs/adr/0001-read-the-captcha.md)。
