---
name: tg-auto-download
description: 通过本地 TG Auto Downloader 服务解析并下载 Telegram 消息/相册中的视频、图片与文件，或管理 Telegram 频道/群组自动监控下载规则。当用户提供 Telegram 链接（如 https://t.me/...、t.me/c/...）、@频道用户名，或要求从 Telegram 下载视频/媒体、查看 TG 下载进度、设置 TG 群组监控时使用；不要用于 Instagram/YouTube/抖音等非 Telegram 网页视频链接。
---

# TG Auto Downloader Skill

本技能用于驱动本地部署的 **TG Auto Downloader**（基于 `Flask + Telethon + SQLite`）完成 Telegram 视频与媒体下载、文件完整性校验以及频道/群组自动监听。

---

## Bot / Agent 执行约定

技能目录自带零第三方依赖的统一 CLI 工具：`scripts/tg_download_cli.py`（相对于本 `SKILL.md` 所在目录定位 `scripts/tg_download_cli.py`）。

1. **Python 解释器选择**：
   - Windows 上若默认 `python` 指向 Microsoft Store 空占位符（`WindowsApps\python.exe`），请使用真实 Python，例如 `D:\Python311\python.exe`、`F:\gitpush\TG_Auto_Download\.venv\Scripts\python.exe` 或 `py -3`。
2. **统一使用 `--json`**：
   - 所有子命令都支持 `--json`，stdout 仅输出结构化 JSON，便于准确读取 `ok`、`saved_path`、`file_name`、`verification` 或 `error`。
3. **自动拉起服务**：
   - `parse`、`download`、`tasks`、`monitor` 默认在检测到服务未运行时**自动在后台独立启动服务**（通过读取部署目录 `.env` 获取端口、Basic Auth 凭据与默认下载目录 `DOWNLOAD_DIR`），无需手动确认后再启动。
4. **保存目录约定**：
   - 若用户指定了保存位置，下载时传入 `--out-dir "<目标目录>"`；未指定时默认保存到服务 `.env` 配置的 `DOWNLOAD_DIR`（当前为 `M:\Tg`）。
   - `download` 默认等待完成并调用 `ffprobe` 校验视频/音频流可读取性；向用户汇报时直接给出最终 `file_name`、`saved_path` 与校验摘要。

---

## 一、常用命令速查

以下示例中的 `<PYTHON>` 请替换为本机可用 Python（如 `D:\Python311\python.exe`），`<CLI>` 为本技能目录下的 `scripts/tg_download_cli.py`。

### 1. 检查服务状态（必要时自动启动）

```bash
<PYTHON> <CLI> status --start --json
```

关注返回字段：
- `ok`: 服务是否在线且认证通过
- `base_url`: Web 管理地址（如 `http://127.0.0.1:17979`）
- `download_dir`: 默认保存目录（如 `M:\Tg`）
- `has_session`: 是否已有 Telegram 登录会话

### 2. 下载 Telegram 消息/相册中的视频或图片（最常用）

```bash
# 下载单条消息或相册（默认 auto：有视频优先下载视频，纯图片/相册自动下载图片；并自动等待 + ffprobe 校验）
<PYTHON> <CLI> download --link "https://t.me/channel_name/123" --json

# 明确只下载图片（或下载到用户指定目录并自定义文件名）
<PYTHON> <CLI> download --link "https://t.me/wlplplp/3647" --media-type photo --json
<PYTHON> <CLI> download --link "https://t.me/c/123456789/456" --out-dir "M:\待剪辑\tg" --filename "素材01" --json

# 使用消息正文作为文件名，并下载消息内全部媒体（视频 + 图片 + 文档）
<PYTHON> <CLI> download --link "https://t.me/channel_name/123" --media-type all --name-mode message --json

# 仅入队不等待（适合超大文件先后台下载，后续用 tasks 查进度）
<PYTHON> <CLI> download --link "https://t.me/channel_name/123" --no-wait --json
```

### 3. 仅解析链接查看媒体信息（不下载）

```bash
<PYTHON> <CLI> parse --link "https://t.me/channel_name/123" --json
```

返回 `media` 列表，包含 `original_name`、`message_name`、`type`、`media_category`、`size`、`duration`。

### 4. 查看或清理下载任务

```bash
# 查看最近 20 条下载任务
<PYTHON> <CLI> tasks --json

# 仅查看进行中或失败任务
<PYTHON> <CLI> tasks --status downloading --json
<PYTHON> <CLI> tasks --status failed --json

# 清空数据库任务历史（不会删除磁盘上的已下载文件）
<PYTHON> <CLI> tasks --clear --json
```

### 5. 管理 Telegram 频道 / 群组自动监控

```bash
# 查看所有监控规则及运行状态
<PYTHON> <CLI> monitor list --json

# 新增频道监控（默认回补最近 10 条历史；传 all 可回补全部；自动跳过单张图片广告）
<PYTHON> <CLI> monitor add --link "https://t.me/channel_name" --catchup 10 --json

# 立即触发一次历史补抓 / 停用 / 启用 / 删除规则
<PYTHON> <CLI> monitor catchup 1 --json
<PYTHON> <CLI> monitor disable 1 --json
<PYTHON> <CLI> monitor enable 1 --json
<PYTHON> <CLI> monitor delete 1 --json
```

### 6. 手动启停后台服务

```bash
<PYTHON> <CLI> start --json
<PYTHON> <CLI> stop --json
```

---

## 二、常见异常与处理原则

1. **提示“无法获取消息，可能无权访问或链接错误”**：
   - 核对链接是否完整（如 `https://t.me/xxx/123` 或 `https://t.me/c/xxx/123`），并确认当前登录的 Telegram 账号已加入对应私有群组或频道。
2. **提示需要输入手机号 / 验证码 / 二步验证**：
   - 说明 `session.session` 尚未登录或已失效，需要用户本人到部署目录（如 `F:\gitpush\TG_Auto_Download`）前台运行 `.venv\Scripts\python.exe main.py` 完成一次交互登录，不要尝试伪造或绕过验证。
3. **提示代理连接超时**：
   - 检查本机代理是否开启，并与部署目录 `.env` 中的 `TELEGRAM_PROXY_URL`（如 `socks5://127.0.0.1:7897`）端口一致。
4. **图文混合消息想同时下载图片与视频**：
   - 默认 `--media-type auto` 在消息含视频时只下载视频（跳过附带单图），若需要全部下载请显式加 `--media-type all`。
