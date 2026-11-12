# TG Auto Downloader

一个面向普通使用者的 Telegram 媒体下载工具，提供网页界面，可用于：

- 解析 Telegram 消息链接并下载图片、视频、文档等媒体
- 批量处理相册消息
- 在网页里直接修改保存文件名
- 查看下载进度、速度和历史任务
- 按频道或群组建立监控规则，自动下载新内容

项目基于 `Python + Flask + Telethon + SQLite`，适合部署在本机、NAS 或服务器上，通过浏览器使用。

<img width="1492" height="988" alt="image" src="https://github.com/user-attachments/assets/e85c3192-fe78-49cf-8d9f-aa212b859738" />
<img width="1492" height="988" alt="image-1" src="https://github.com/user-attachments/assets/66cac21f-8d76-4b41-91ce-f7268d5f8181" />

## 功能概览

- `解析任务`：粘贴 Telegram 消息链接，解析单条消息或相册里的媒体
- `文件重命名`：下载前可直接在页面中修改文件名
- `下载队列`：后台异步下载，不阻塞页面，支持进度与速度显示
- `已下载任务`：查看当前和历史任务状态，可清空任务记录
- `群组监控`：监听频道或群组，自动下载新媒体
- `历史补抓`：添加监控时可补抓最近若干条历史消息，也支持 `all`
- `基础认证`：网页访问需要输入账号密码
- `Mock 模式`：可在不连接 Telegram 的情况下演示界面和下载流程

## 运行前准备

开始前请准备好以下内容：

- 一个可正常登录 Telegram 的账号
- 该账号已经加入你要解析或监控的频道/群组
- Telegram `API_ID` 和 `API_HASH`
- `Docker + Docker Compose`，或者 `Python 3.10+`

### 获取 API_ID 和 API_HASH

1. 打开 [https://my.telegram.org/](https://my.telegram.org/)
2. 使用你的 Telegram 账号登录
3. 进入 `API development tools`
4. 随意填写应用名称并创建
5. 保存生成的 `api_id` 和 `api_hash`

## 程序会生成哪些文件

第一次运行后，项目目录或容器中通常会出现这些文件：

| 路径 | 作用 | 是否建议保留 |
| --- | --- | --- |
| `downloads/` | 保存下载下来的媒体文件 | 是 |
| `session.session` | Telegram 登录会话文件 | 是 |
| `tasks.db` | 下载任务记录、监控规则、运行状态 | 是 |
| `.env` | 你的本地环境变量配置 | 是，但不要提交到 Git |

## 配置说明

当前版本代码实际读取的环境变量如下：

| 变量名 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `API_ID` | 是 | 无 | Telegram 开发者平台提供的 `api_id` |
| `API_HASH` | 是 | 无 | Telegram 开发者平台提供的 `api_hash` |
| `SESSION_FILE` | 否 | `session.session` | 登录会话文件路径 |
| `TELEGRAM_PROXY_URL` | 否 | 空（直连） | Telegram 代理 URL，支持 `socks5://`、`socks4://`、`http://`，需显式填写端口 |
| `DOWNLOAD_DIR` | 否 | `downloads` | 下载目录 |
| `PORT` | 否 | `7979` | Web 服务监听端口 |
| `DEBUG_MOCK_MODE` | 否 | `true` | `true` 时不连接 Telegram，返回模拟解析和模拟下载 |
| `WEB_USERNAME` | 否 | `admin` | 网页 Basic Auth 用户名 |
| `WEB_PASSWORD` | 否 | `admin` | 网页 Basic Auth 密码 |

### `.env` 示例

本地 Python 运行时，项目会自动读取根目录下的 `.env` 文件。可以先创建下面这份：

```env
API_ID=12345678
API_HASH=your_api_hash_here
SESSION_FILE=session.session
DOWNLOAD_DIR=downloads
PORT=7979
DEBUG_MOCK_MODE=false
WEB_USERNAME=admin
WEB_PASSWORD=change_me
```

### 配置建议

- `DEBUG_MOCK_MODE=false` 才会真正连接 Telegram
- `WEB_USERNAME` 和 `WEB_PASSWORD` 请改成你自己的值
- `DOWNLOAD_DIR` 建议先用相对路径 `downloads`，最省事
- 本地部署时，`SESSION_FILE=session.session` 即可
- Docker 部署时，建议把 `SESSION_FILE` 设为 `/data/session.session`

### Telegram 连接超时与代理

如果启动时反复出现 `Attempt ... at connecting failed: TimeoutError` 或
`Connection to Telegram failed 5 time(s)`，但浏览器可以访问 Telegram，
请注意：**Telethon 不会自动使用 Windows 系统代理或浏览器代理**。
网页能打开也不代表 Telegram 已连接，下载与监控仍然需要连接成功。

先使用项目的 Python 环境安装/更新依赖：

```bash
python -m pip install -r requirements.txt
```

然后在 `.env` 中设置本机代理实际监听的地址，例如：

```env
TELEGRAM_PROXY_URL=socks5://127.0.0.1:7897
```

- 保持 `DEBUG_MOCK_MODE=false`，重启 `python main.py` 后才会进行真实下载。
- 支持 SOCKS5、SOCKS4 和 HTTP CONNECT 代理；用户名、密码中的特殊字符需 URL 编码。
- 留空或不设置 `TELEGRAM_PROXY_URL` 时仍然直连，不改变原有部署行为。
- 代理程序需要保持运行；代理端口变化时也要同步修改这项配置。
- 依赖中的 `cryptg` 用于加速 Telegram 媒体加解密，避免没有本机 SSL 库时退回低速纯 Python 实现。
- Docker 中 `127.0.0.1` 是容器自身，不是宿主机。请通过容器环境变量传入
  容器可访问的代理地址（Docker Desktop 通常用 `host.docker.internal`），
  并确保代理允许来自容器的连接；宿主机只监听回环地址的端口无法直接使用。

### Windows 启动提示 WinError 10013

如果出现“以一种访问权限不允许的方式做了一个访问套接字的尝试”，
可运行 `netsh interface ipv4 show excludedportrange protocol=tcp` 检查系统保留端口。
即使没有其他进程监听，保留范围内的端口也不能绑定。此时在 `.env` 设置
另一个可用端口（例如 `PORT=17979`），重启后访问 `http://127.0.0.1:17979`；
无需删除 Windows 的端口保留规则。具体端口应以当前机器的可用范围为准。

### 一个容易误解的点

你当前目录里的 `.env` 可能已经有 `TELEGRAM_2FA_PASSWORD`，但这份代码并没有读取它。也就是说：

- 即使你把 `TELEGRAM_2FA_PASSWORD` 写进 `.env`
- 当前版本也不会自动用它完成 Telegram 二步验证
- 第一次登录时如果账号开启了二步验证，仍然可能需要在终端手动输入密码

## 部署方式一：Docker

这是更适合普通用户的方式，依赖少，迁移也方便。

### 1. 安装 Docker

确认你的机器已经安装：

- Docker
- Docker Compose

可用以下命令检查：

```bash
docker --version
docker compose version
```

### 2. 下载项目

```bash
git clone <你的仓库地址>
cd TG_Auto_Download
```

如果你不是通过 Git 获取项目，直接把完整项目目录放到目标机器上也可以。

### 3. 构建镜像

```bash
docker build -t tg-auto-downloader .
```

### 4. 编辑 `docker-compose.yml`

仓库已经自带 [`docker-compose.yml`](./docker-compose.yml)。把里面的 `environment` 改成你自己的值：

```yaml
services:
  tg-downloader:
    image: tg-auto-downloader:latest
    container_name: tg-downloader
    ports:
      - "7979:7979"
    environment:
      API_ID: "12345678"
      API_HASH: "your_api_hash_here"
      SESSION_FILE: "/data/session.session"
      DOWNLOAD_DIR: "downloads"
      PORT: "7979"
      DEBUG_MOCK_MODE: "false"
      WEB_USERNAME: "admin"
      WEB_PASSWORD: "change_me"
    volumes:
      - ./downloads:/app/downloads
      - tg_downloader_data:/data
    stdin_open: true
    tty: true
    restart: unless-stopped

volumes:
  tg_downloader_data:
```

注意：

- 当前这份 `docker-compose.yml` 依赖 `environment` 段传值
- 仅仅在项目根目录写 `.env`，不会自动把这些变量注入到容器里
- 对 Docker 部署来说，请以 `docker-compose.yml` 中的配置为准

### 5. 首次启动必须前台运行

第一次登录 Telegram 时需要交互输入手机号、验证码，必须用前台模式启动：

```bash
docker compose up
```

你通常会按这个顺序看到提示：

1. `Please enter your phone (or bot token):`
2. 输入 Telegram 手机号，带国家区号，例如 `+8613800138000`
3. 输入 Telegram 发来的验证码
4. 如果账号开启了二步验证，再输入二步验证密码
5. 看到 `Telegram Client Started Successfully!` 说明登录成功

登录成功后，会话文件会保存到 Docker 卷 `/data/session.session` 中。

### 6. 后台运行

首次登录完成后，停止前台进程：

```bash
Ctrl + C
```

然后改为后台运行：

```bash
docker compose up -d
```

### 7. 查看日志

```bash
docker compose logs -f
```

### 8. 停止服务

```bash
docker compose down
```

### Docker 部署注意事项

- 当前默认 `docker-compose.yml` 会持久化 `downloads/` 和 Telegram 登录会话
- 当前默认 `docker-compose.yml` 没有单独持久化 `tasks.db`
- 这意味着如果你删除并重建容器，下载记录、监控规则和运行状态可能会丢失
- 如果你很在意监控规则保留，建议额外考虑持久化 `tasks.db`

## 部署方式二：本地 Python

如果你不想使用 Docker，也可以直接在本机运行。

### 1. 安装 Python

需要 `Python 3.10` 或更高版本。

检查命令：

```bash
python --version
```

### 2. 下载项目

```bash
git clone <你的仓库地址>
cd TG_Auto_Download
```

### 3. 安装依赖

```bash
pip install -r requirements.txt
```

如果你习惯虚拟环境，也可以先创建再安装：

```bash
python -m venv .venv
```

Linux 或 macOS：

```bash
source .venv/bin/activate
```

Windows PowerShell：

```powershell
.venv\Scripts\Activate.ps1
```

然后再执行：

```bash
pip install -r requirements.txt
```

### 4. 创建 `.env`

在项目根目录创建 `.env`，内容可参考：

```env
API_ID=12345678
API_HASH=your_api_hash_here
SESSION_FILE=session.session
DOWNLOAD_DIR=downloads
PORT=7979
DEBUG_MOCK_MODE=false
WEB_USERNAME=admin
WEB_PASSWORD=change_me
```

### 5. 启动服务

```bash
python main.py
```

第一次启动时，同样需要在终端中手动完成 Telegram 登录授权。

## 首次登录说明

无论是 Docker 还是本地 Python，第一次连接 Telegram 都要完成一次登录授权。

常见情况如下：

- 账号未开启二步验证：输入手机号和验证码即可
- 账号开启了二步验证：还需要额外输入二步验证密码
- 登录成功后，会生成 `session.session` 或你指定的 `SESSION_FILE`
- 以后再次启动，只要会话文件还在，通常不需要重复登录

如果你要切换 Telegram 账号，删除会话文件后重新启动即可。

本地 Python 部署时，删除 `session.session` 和 `session.session-journal` 文件即可。

Docker 部署如果你沿用仓库默认卷配置，可执行：

```bash
docker compose down -v
```

这会同时删除保存会话的 Docker 卷。

## 打开网页

默认访问地址：

```text
http://127.0.0.1:7979
```

如果你部署在远程服务器，把 `127.0.0.1` 换成服务器 IP 或域名。

第一次访问会弹出浏览器登录框，输入：

- 用户名：`WEB_USERNAME`
- 密码：`WEB_PASSWORD`

## 使用说明

页面主要有 3 个标签页：

- `解析任务`
- `已下载任务`
- `群组监控`

### 1. 解析任务

适合手动下载某一条消息或某个相册里的媒体。

操作步骤：

1. 在 Telegram 中复制一条消息的链接
2. 把链接粘贴到网页输入框
3. 点击 `解析`
4. 在解析结果中勾选想下载的媒体
5. 如有需要，直接修改文件名
6. 点击 `开始下载选中项`

支持的常见链接形式：

- `https://t.me/c/123456789/123`
- `https://t.me/channel_name/123`

### 2. 已下载任务

这里可以查看：

- 当前下载进度
- 实时下载速度
- 已完成任务
- 失败任务

点击 `清理记录` 只会清空数据库里的任务历史，不会删除已经下载到磁盘上的文件。

### 3. 群组监控

适合长期监听频道或群组，自动下载新媒体。

当前页面行为和限制如下：

- 支持添加多个监控规则
- 支持输入频道链接，例如 `https://t.me/Mzitu`
- 也支持 Telegram 用户名形式，例如 `@Mzitu`
- 只会自动下载 `photo` 和 `video`
- 单张图片会被视为广告而自动跳过
- 全局下载并发固定为 `2`
- 历史回补条数支持数字，也支持 `all` 或 `全部`
- 默认保存路径模板为 `{channel}/{channel}_{date}_{message_id}{ext}`

建议使用方式：

1. 切到 `群组监控`
2. 输入频道或群组链接
3. 填写历史回补条数，默认是 `10`
4. 点击 `添加监控`
5. 稍等片刻，规则会出现在下方列表
6. 之后新消息到来时，程序会自动入队下载

如果你想把某个规则的历史内容重新补抓一次，可以在规则列表里手动触发补抓。

## Mock 模式说明

当 `DEBUG_MOCK_MODE=true` 时：

- 页面可以正常打开
- 解析接口返回模拟数据
- 下载任务走模拟进度
- 不会真正连接 Telegram
- 监控规则不会真正建立 Telegram 实时监听
- 历史补抓接口不会执行真实补抓

适合这些场景：

- 先确认网页是否能打开
- 想演示页面流程
- 临时排查前端或容器问题

真正使用时，请改成：

```env
DEBUG_MOCK_MODE=false
```

## 常见问题

### 1. 为什么解析链接时报“无法获取消息，可能无权访问或链接错误”

通常是以下原因：

- 你的 Telegram 账号没有加入对应频道或群组
- 这是一条私有群组消息，而你当前账号无权查看
- 消息链接复制错了

先确认账号本身能在 Telegram 客户端里正常打开那条消息。

### 2. 为什么网页能打开，但解析和下载都不工作

先检查：

- `DEBUG_MOCK_MODE` 是否为 `false`
- `API_ID` 和 `API_HASH` 是否填写正确
- 第一次登录是否真的成功
- 日志里是否出现 `Telegram Client Started Successfully!`

### 3. 为什么首次启动没有出现输入手机号或验证码的提示

最常见原因是你用了后台模式启动。

第一次必须用前台启动：

Docker：

```bash
docker compose up
```

本地：

```bash
python main.py
```

### 4. 开启了 Telegram 二步验证怎么办

当前版本不会自动读取 `.env` 中的二步验证密码。首次登录时如果终端要求输入密码，请手动输入。

### 5. 任务记录清空后，下载文件会被删除吗

不会。

- `清理记录` 只清空 `tasks.db` 里的任务历史
- 已下载文件仍然保留在 `DOWNLOAD_DIR` 指向的目录里

### 6. Docker 重建后，为什么监控规则没了

因为默认 `docker-compose.yml` 没有单独持久化 `tasks.db`。

默认会持久化的是：

- 下载目录
- Telegram 登录会话

默认不会稳定保留的是：

- 下载历史记录
- 监控规则
- 监控运行状态

### 7. 监控为什么只下载图片和视频

这是当前版本的固定行为。监控规则创建时，后端默认只启用：

- `photo`
- `video`

文档、音频等类型虽然底层数据结构预留了能力，但当前页面创建规则时不会启用它们。

### 8. 为什么有些文件名是 `media_xxx.jpg`

因为 Telegram 原消息可能没有可用标题或说明文字，程序会退回到默认命名。你可以在下载前手动修改。

## 安全建议

- 不要把 `.env`、`session.session`、`tasks.db` 提交到公开仓库
- 不要继续使用默认的 `admin / admin`
- 如果部署在公网，建议配合反向代理、HTTPS 和更强的访问控制
- Telegram 登录会话相当于长期登录凭证，请妥善保管

## 依赖

项目当前主要依赖：

- Flask
- telethon
- aiosqlite
- python-dotenv

安装方式：

```bash
pip install -r requirements.txt
```

## 许可证

如果你准备公开发布本项目，建议补充 `LICENSE` 文件并在这里声明许可证类型。
