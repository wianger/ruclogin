# ruclogin

登录人大统一身份认证，并保存登录状态给其他工具使用。支持教务系统（`jw`）和微人大（`v`）。

## 安装

需要 Python 3.14 以上、[uv](https://docs.astral.sh/uv/)，以及这个私有仓库的访问权限。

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
ruclogin doctor         # 检查保存的登录状态是否有效
ruclogin credentials    # 修改保存的学号和密码
ruclogin logout         # 删除登录状态、浏览器数据、跟踪记录和学号密码
```

`login` 先在后台自动登录：用 `ddddocr` 识别验证码，最多提交三次，密码错误时不会重试：保存的密码会被清除（以免之后每次登录都再交一次错密码、导致账号被锁），并请你重新输入学号和密码。页面提示账号被锁定或冻结时立即停止，不再提交，也不打开浏览器窗口，因为锁定期间的每次提交都可能延长锁定。自动登录不成功时会打开浏览器窗口，由你完成；登录成功后自动保存，浏览器自动关闭。几个工具同时登录时，只有一个去登录，其他的等它完成后直接使用它的登录状态。

学号和密码保存在只有你能读的配置文件里。`ruclogin credentials` 先读环境变量 `RUCLOGIN_USERNAME` 和 `RUCLOGIN_PASSWORD`，学号也可以用 `--username` 给出；缺哪个再在终端里问哪个，没有终端时两个都要给出。

只使用 Playwright 自己下载的浏览器，版本和 Playwright 始终配套。默认是 Chromium；`--browser firefox` 或 `--browser webkit` 换成另外两种，选择会保存下来，之后的登录（包括 rucourse 的自动重新登录）都用它，不用每次再写；换之前先运行 `playwright install firefox`（或 `webkit`）。WebKit 在 Linux 上还需要 `playwright install-deps webkit` 装系统库。

## 作为库使用

```python
from ruclogin import Domain, LoginPaths, LoginSession

session = LoginSession()
# 服务器还认可保存的登录状态就直接用，否则重新登录
cookies = await session.ensure_session(Domain.JW)
# 没人在电脑前时：失败直接抛出异常，不打开浏览器等人
cookies = await session.ensure_session(Domain.V, wait_for_human=False)
# 程序有自己的配置目录时，给 ruclogin 单独一个子目录：
# 它保存设置时会整份重写其中的 config.toml
session = LoginSession(paths=LoginPaths.create(config_dir / "login"))
```

系统名写 `"jw"`、`"v"` 也可以；不认识的名字会抛出 `ValueError`。

失败时抛出的异常（都可以从 `ruclogin` 导入）：

| 异常 | 含义 | 再试有没有用 |
| --- | --- | --- |
| `WrongPasswordError` | 页面说学号或密码错误；被拒的正是保存的密码时，它已被清除 | 没用，先 `ruclogin credentials` |
| `AccountLockedError` | 页面说账号被锁定或冻结 | 没用，再提交只会延长锁定 |
| `MissingCredentialsError` | 没有保存学号和密码，又没人可问 | 没用，先 `ruclogin credentials` |
| `BrowserMissingError` | 没有下载设置里选的 Playwright 浏览器 | 没用，先 `playwright install <浏览器>` |
| `ValueError` | 配置文件里有写错或不认识的设置，报错里写明是哪一项、在哪个文件 | 没用，先改配置文件 |
| 其他 `RuntimeError`、`TimeoutError` | 验证码没通过、网络、页面打不开等 | 过一会儿可以再试 |

前四个都是 `RuntimeError` 的子类，所以要区分时先捕获它们。

自动登录何时提交、何时放弃，见 [ADR-0001](docs/adr/0001-read-the-captcha.md)。
