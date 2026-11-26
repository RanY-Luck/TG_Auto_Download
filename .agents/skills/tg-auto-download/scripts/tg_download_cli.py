#!/usr/bin/env python3
"""
TG Auto Downloader 统一命令行工具（仅使用 Python 标准库）。
供 Orca / Codex / Claude 等 Bot 或脚本调用本地 TG Auto Downloader 服务完成：
- 服务状态检测与后台独立拉起（status / doctor / start / stop）
- Telegram 消息与相册链接解析（parse）
- 视频/图片/媒体下载、进度等待与 ffprobe 完整性校验（download）
- 下载任务查询与清理（tasks）
- Telegram 频道/群组自动监控规则管理（monitor）
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


VIDEO_EXTENSIONS = {"mp4", "mov", "mkv", "avi", "webm", "m4v", "flv", "ts"}
PHOTO_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "gif", "bmp"}
INVALID_FILENAME_CHARS = '<>:"/\\|?*\r\n\t'
SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent


def _load_local_config() -> dict[str, Any]:
    config_file = SKILL_DIR / "config.local.json"
    if not config_file.is_file():
        return {}
    try:
        return json.loads(config_file.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _find_repo_dir(explicit_dir: str | None = None) -> Path | None:
    candidates: list[Path] = []
    if explicit_dir:
        candidates.append(Path(explicit_dir))

    env_dir = os.environ.get("TG_DOWNLOADER_DIR")
    if env_dir:
        candidates.append(Path(env_dir))

    local_cfg = _load_local_config()
    if local_cfg.get("repo_dir"):
        candidates.append(Path(str(local_cfg["repo_dir"])))

    for parent in [SCRIPT_DIR, *SCRIPT_DIR.parents]:
        candidates.append(parent)

    home = Path.home()
    candidates.extend(
        [
            Path(r"F:\gitpush\TG_Auto_Download"),
            home / "TG_Auto_Download",
            home / "orca" / "workspaces" / "TG_Auto_Download" / "isopod",
        ]
    )

    seen: set[str] = set()
    valid_repos: list[Path] = []
    for path in candidates:
        try:
            resolved = path.resolve()
        except Exception:
            continue
        key = str(resolved).lower()
        if key in seen:
            continue
        seen.add(key)
        if (resolved / "main.py").is_file() and (resolved / "tg_client.py").is_file():
            if (resolved / ".env").is_file():
                return resolved
            valid_repos.append(resolved)

    return valid_repos[0] if valid_repos else None


def _parse_dotenv(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values

    for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if val and val[0] not in ('"', "'") and " #" in val:
            val = val.split(" #", 1)[0].strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def _resolve_runtime_config(
    repo_dir_arg: str | None = None,
    url_arg: str | None = None,
) -> dict[str, Any]:
    repo_dir = _find_repo_dir(repo_dir_arg)
    dotenv_vals = _parse_dotenv(repo_dir / ".env") if repo_dir else {}

    def get_cfg(key: str, default: str = "") -> str:
        return os.environ.get(key) or dotenv_vals.get(key) or default

    port_str = get_cfg("PORT", "7979")
    try:
        port = int(port_str)
    except ValueError:
        port = 7979

    base_url = (url_arg or os.environ.get("TG_DOWNLOADER_URL") or f"http://127.0.0.1:{port}").rstrip("/")
    username = get_cfg("WEB_USERNAME", "admin")
    password = get_cfg("WEB_PASSWORD", "admin")

    raw_download_dir = get_cfg("DOWNLOAD_DIR", "downloads")
    download_dir = Path(raw_download_dir)
    if not download_dir.is_absolute() and repo_dir:
        download_dir = (repo_dir / download_dir).resolve()

    raw_session_file = get_cfg("SESSION_FILE", "session.session")
    session_file = Path(raw_session_file)
    if not session_file.is_absolute() and repo_dir:
        session_file = (repo_dir / session_file).resolve()

    mock_mode = get_cfg("DEBUG_MOCK_MODE", "true").lower() == "true"

    return {
        "repo_dir": repo_dir,
        "base_url": base_url,
        "port": port,
        "username": username,
        "password": password,
        "download_dir": download_dir,
        "session_file": session_file,
        "mock_mode": mock_mode,
        "has_env": bool(repo_dir and (repo_dir / ".env").is_file()),
        "has_session": bool(session_file.is_file()),
    }


def _build_auth_header(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


def _api_request(
    cfg: dict[str, Any],
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> tuple[int, dict[str, Any]]:
    url = f"{cfg['base_url']}{path}"
    headers = {
        "Authorization": _build_auth_header(cfg["username"], cfg["password"]),
        "Accept": "application/json",
    }
    data_bytes = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = {"status": "error", "message": body or f"HTTP {exc.code}"}
        return exc.code, parsed


def _is_service_alive(cfg: dict[str, Any], timeout: float = 2.5) -> tuple[bool, str | None]:
    try:
        status, data = _api_request(cfg, "GET", "/api/tasks", timeout=timeout)
        if status == 200 and data.get("status") == "success":
            return True, None
        if status == 401:
            return True, "HTTP 401 认证失败，请检查 WEB_USERNAME / WEB_PASSWORD"
        return False, data.get("message") or f"HTTP {status}"
    except Exception as exc:
        return False, str(exc)


def _find_python_executable(repo_dir: Path) -> Path:
    candidates = [
        repo_dir / ".venv" / "Scripts" / "python.exe",
        repo_dir / "venv" / "Scripts" / "python.exe",
        repo_dir / ".venv" / "bin" / "python",
        repo_dir / "venv" / "bin" / "python",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    if sys.executable and "WindowsApps" not in sys.executable:
        return Path(sys.executable)
    for fallback in (Path(r"D:\Python311\python.exe"),):
        if fallback.is_file():
            return fallback
    return Path(sys.executable)


def _find_ffprobe() -> str | None:
    found = shutil.which("ffprobe")
    if found:
        return found
    for candidate in (
        Path(r"D:\ffmpeg\bin\ffprobe.exe"),
        Path(r"C:\ffmpeg\bin\ffprobe.exe"),
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def _tail_text(path: Path, lines: int = 30) -> str:
    if not path.is_file():
        return ""
    content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(content[-lines:])


def _start_service_process(cfg: dict[str, Any], wait_seconds: int = 25) -> dict[str, Any]:
    alive, auth_err = _is_service_alive(cfg)
    if alive:
        return {
            "ok": auth_err is None,
            "already_running": True,
            "base_url": cfg["base_url"],
            "error": auth_err,
        }

    repo_dir: Path | None = cfg.get("repo_dir")
    if not repo_dir:
        raise RuntimeError("未找到 TG_Auto_Download 项目目录，请通过 --repo-dir 或 TG_DOWNLOADER_DIR 指定。")

    python_exe = _find_python_executable(repo_dir)
    log_dir = repo_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    out_log = log_dir / "tg_downloader.out.log"
    err_log = log_dir / "tg_downloader.err.log"

    launch_method = "subprocess"
    pid: int | None = None

    if os.name == "nt":
        # 优先使用 WMI Win32_Process.Create，彻底脱离当前 Agent/Terminal Job Object，
        # 确保对话或子终端结束后下载服务仍持续在系统后台驻留。
        cmd_inner = f'"{python_exe}" -X utf8 -u main.py > "{out_log}" 2> "{err_log}"'
        ps_script = (
            "$ErrorActionPreference='Stop';"
            f"$cmd = 'cmd.exe /c \"{cmd_inner.replace(chr(39), chr(39)*2)}\"';"
            f"$res = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{CommandLine=$cmd; CurrentDirectory='{str(repo_dir).replace(chr(39), chr(39)*2)}'}};"
            "Write-Output ($res | ConvertTo-Json -Compress)"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                wmi_res = json.loads(proc.stdout.strip().splitlines()[-1])
                if wmi_res.get("ReturnValue") == 0:
                    launch_method = "wmi"
                    pid = wmi_res.get("ProcessId")
            except Exception:
                pass

        if pid is None:
            creationflags = 0x00000008 | 0x00000200 | 0x01000000  # DETACHED | NEW_GROUP | BREAKAWAY
            with open(out_log, "w", encoding="utf-8") as fout, open(err_log, "w", encoding="utf-8") as ferr:
                try:
                    p = subprocess.Popen(
                        [str(python_exe), "-X", "utf8", "-u", "main.py"],
                        cwd=str(repo_dir),
                        stdin=subprocess.DEVNULL,
                        stdout=fout,
                        stderr=ferr,
                        creationflags=creationflags,
                        close_fds=True,
                    )
                    pid = p.pid
                except OSError:
                    p = subprocess.Popen(
                        [str(python_exe), "-X", "utf8", "-u", "main.py"],
                        cwd=str(repo_dir),
                        stdin=subprocess.DEVNULL,
                        stdout=fout,
                        stderr=ferr,
                        creationflags=0x00000008 | 0x00000200,
                        close_fds=True,
                    )
                    pid = p.pid
    else:
        with open(out_log, "w", encoding="utf-8") as fout, open(err_log, "w", encoding="utf-8") as ferr:
            p = subprocess.Popen(
                [str(python_exe), "-X", "utf8", "-u", "main.py"],
                cwd=str(repo_dir),
                stdin=subprocess.DEVNULL,
                stdout=fout,
                stderr=ferr,
                start_new_session=True,
                close_fds=True,
            )
            pid = p.pid

    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        time.sleep(0.5)
        out_text = _tail_text(out_log, 40)
        if "Please enter your phone" in out_text or "Enter the code" in out_text:
            raise RuntimeError(
                "Telegram 会话尚未登录或已失效，需要交互输入手机号/验证码。"
                f"请在终端进入 {repo_dir} 前台执行 `{python_exe} main.py` 完成一次登录。"
            )
        ready, err = _is_service_alive(cfg, timeout=1.5)
        if ready:
            if err:
                raise RuntimeError(err)
            return {
                "ok": True,
                "already_running": False,
                "pid": pid,
                "launch_method": launch_method,
                "base_url": cfg["base_url"],
                "repo_dir": str(repo_dir),
                "out_log": str(out_log),
                "err_log": str(err_log),
                "stdout_tail": _tail_text(out_log, 10),
            }

    raise RuntimeError(
        f"服务在 {wait_seconds} 秒内未就绪 ({cfg['base_url']})。\n"
        f"stdout:\n{_tail_text(out_log, 20)}\n"
        f"stderr:\n{_tail_text(err_log, 20)}"
    )


def _stop_service_processes(cfg: dict[str, Any]) -> dict[str, Any]:
    stopped_pids: list[int] = []
    if os.name == "nt":
        ps = (
            "$procs = Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
            "Where-Object { $_.CommandLine -like '*main.py*' };"
            "foreach ($p in $procs) { Write-Output ($p.ProcessId.ToString() + '|' + $p.CommandLine) }"
        )
        res = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=10)
        repo_str = str(cfg.get("repo_dir") or "").lower()
        target_pids: list[int] = []
        for line in res.stdout.splitlines():
            if "|" not in line:
                continue
            pid_s, cmdline = line.split("|", 1)
            cmd_l = cmdline.lower()
            if "tg_auto_download" in cmd_l or (repo_str and repo_str in cmd_l) or cmd_l.strip().endswith("main.py"):
                try:
                    target_pids.append(int(pid_s.strip()))
                except ValueError:
                    pass
        for pid in target_pids:
            kill = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, text=True)
            if kill.returncode == 0:
                stopped_pids.append(pid)
    else:
        res = subprocess.run(["pkill", "-f", "TG_Auto_Download.*main.py"], capture_output=True, text=True)
        if res.returncode == 0:
            stopped_pids.append(-1)

    return {"ok": True, "stopped_pids": stopped_pids}


def _ensure_running(cfg: dict[str, Any], auto_start: bool) -> None:
    alive, err = _is_service_alive(cfg)
    if alive:
        if err:
            raise RuntimeError(err)
        return
    if not auto_start:
        raise RuntimeError(f"TG Auto Downloader 服务未运行 ({cfg['base_url']})，可先执行 start 或省略 --no-auto-start。")
    _start_service_process(cfg)


def _classify_media_item(item: dict[str, Any]) -> str:
    ext = str(item.get("type") or "").strip().lower().lstrip(".")
    if not ext:
        name = str(item.get("original_name") or item.get("message_name") or "")
        if "." in name:
            ext = name.rsplit(".", 1)[-1].lower()
    if ext in VIDEO_EXTENSIONS or item.get("duration"):
        return "video"
    if ext in PHOTO_EXTENSIONS:
        return "photo"
    return "document"


def _sanitize_filename(name: str, fallback_ext: str = "") -> str:
    cleaned = "".join("_" if ch in INVALID_FILENAME_CHARS else ch for ch in name).strip().strip(".")
    if not cleaned:
        cleaned = "media"
    if fallback_ext and "." not in cleaned:
        ext = fallback_ext.lstrip(".")
        if ext:
            cleaned = f"{cleaned}.{ext}"
    return cleaned


def _dedupe_target_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    idx = 1
    while True:
        alt = directory / f"{stem}_{idx}{suffix}"
        if not alt.exists():
            return alt
        idx += 1


def _probe_file(file_path: Path) -> dict[str, Any]:
    if not file_path.is_file():
        return {"exists": False, "valid": False, "error": "文件不存在"}
    size_bytes = file_path.stat().st_size
    if size_bytes <= 0:
        return {"exists": True, "size_bytes": 0, "valid": False, "error": "文件为空 (0 字节)"}

    result: dict[str, Any] = {
        "exists": True,
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 2),
        "valid": True,
    }

    ext = file_path.suffix.lower().lstrip(".")
    ffprobe_bin = _find_ffprobe()
    if ext in (VIDEO_EXTENSIONS | PHOTO_EXTENSIONS) and ffprobe_bin:
        cmd = [
            ffprobe_bin,
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(file_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
        if proc.returncode != 0:
            result["valid"] = False
            result["ffprobe_error"] = proc.stderr.strip() or f"ffprobe exit {proc.returncode}"
            return result
        try:
            info = json.loads(proc.stdout)
            streams = info.get("streams") or []
            fmt = info.get("format") or {}
            v_streams = [s for s in streams if s.get("codec_type") == "video"]
            a_streams = [s for s in streams if s.get("codec_type") == "audio"]
            is_photo = ext in PHOTO_EXTENSIONS
            result["ffprobe"] = {
                "format_name": fmt.get("format_name"),
                "duration_sec": None if is_photo else (float(fmt["duration"]) if fmt.get("duration") else None),
                "has_video": False if is_photo else bool(v_streams),
                "has_audio": False if is_photo else bool(a_streams),
                "width": v_streams[0].get("width") if v_streams else None,
                "height": v_streams[0].get("height") if v_streams else None,
                "codec": v_streams[0].get("codec_name") if v_streams else None,
                "audio_codec": None if is_photo else (a_streams[0].get("codec_name") if a_streams else None),
            }
            if not streams:
                result["valid"] = False
                result["ffprobe_error"] = "未检测到有效媒体流"
        except Exception as exc:
            result["ffprobe_error"] = str(exc)

    return result


def _emit(payload: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for k, v in payload.items():
            if isinstance(v, (dict, list)):
                print(f"{k}: {json.dumps(v, ensure_ascii=False)}")
            else:
                print(f"{k}: {v}")


def cmd_status(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    if args.start:
        _start_service_process(cfg)

    alive, err = _is_service_alive(cfg)
    download_dir: Path = cfg["download_dir"]
    ffprobe_bin = _find_ffprobe()
    payload = {
        "ok": alive and err is None,
        "service_running": alive,
        "auth_error": err,
        "base_url": cfg["base_url"],
        "repo_dir": str(cfg["repo_dir"]) if cfg["repo_dir"] else None,
        "has_env": cfg["has_env"],
        "has_session": cfg["has_session"],
        "session_file": str(cfg["session_file"]),
        "mock_mode": cfg["mock_mode"],
        "download_dir": str(download_dir),
        "download_dir_exists": download_dir.exists(),
        "ffprobe_path": ffprobe_bin,
    }
    if cfg["repo_dir"]:
        out_log = Path(cfg["repo_dir"]) / "logs" / "tg_downloader.out.log"
        if out_log.is_file():
            payload["recent_log"] = _tail_text(out_log, 8)
    _emit(payload, args.json)
    return 0 if payload["ok"] else 1


def cmd_start(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    res = _start_service_process(cfg, wait_seconds=args.wait_seconds)
    _emit(res, args.json)
    return 0


def cmd_stop(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    res = _stop_service_processes(cfg)
    _emit(res, args.json)
    return 0


def cmd_parse(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    _ensure_running(cfg, auto_start=not args.no_auto_start)
    status, data = _api_request(cfg, "POST", "/api/parse", {"link": args.link}, timeout=60.0)
    if status != 200 or data.get("status") != "success":
        raise RuntimeError(data.get("message") or f"解析失败 (HTTP {status})")

    media = []
    for item in data.get("media") or []:
        enriched = dict(item)
        enriched["media_category"] = _classify_media_item(item)
        media.append(enriched)

    payload = {
        "ok": True,
        "link": args.link,
        "count": len(media),
        "media": media,
    }
    _emit(payload, args.json)
    return 0


def cmd_download(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    _ensure_running(cfg, auto_start=not args.no_auto_start)

    status, parse_data = _api_request(cfg, "POST", "/api/parse", {"link": args.link}, timeout=60.0)
    if status != 200 or parse_data.get("status") != "success":
        raise RuntimeError(parse_data.get("message") or f"解析链接失败 (HTTP {status})")

    raw_media = parse_data.get("media") or []
    if not raw_media:
        raise RuntimeError("该消息未包含任何可下载媒体")

    wanted = args.media_type
    categorized = [(item, _classify_media_item(item)) for item in raw_media]
    if wanted == "auto":
        video_items = [(item, cat) for item, cat in categorized if cat == "video"]
        selected = video_items if video_items else categorized
    elif wanted == "all":
        selected = categorized
    else:
        selected = [(item, cat) for item, cat in categorized if cat == wanted]

    if not selected:
        available = [f"{item.get('original_name')} ({cat})" for item, cat in categorized]
        raise RuntimeError(
            f"消息中没有类型为 '{wanted}' 的媒体。实际包含: {', '.join(available)}。"
            "如需下载其他类型，请传 --media-type all。"
        )

    download_dir: Path = cfg["download_dir"]
    download_dir.mkdir(parents=True, exist_ok=True)

    out_dir = Path(args.out_dir).resolve() if args.out_dir else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)

    items_payload = []
    planned_saves: list[dict[str, Any]] = []

    for idx, (item, cat) in enumerate(selected, start=1):
        ext = str(item.get("type") or "").lstrip(".")
        if args.filename:
            req_name = Path(args.filename)
            base_stem = req_name.stem if req_name.suffix else req_name.name
            target_ext = req_name.suffix.lstrip(".") or ext
            raw_save = f"{base_stem}_{idx}.{target_ext}" if len(selected) > 1 else f"{base_stem}.{target_ext}"
            save_name = _sanitize_filename(raw_save, target_ext)
        else:
            raw_name = (
                item.get("message_name") if args.name_mode == "message" else item.get("original_name")
            ) or item.get("original_name") or f"{item.get('id', 'media')}.{ext or 'bin'}"
            save_name = _sanitize_filename(str(raw_name), ext)

        # 避免覆盖 DOWNLOAD_DIR 已有同名文件
        actual_in_download_dir = _dedupe_target_path(download_dir, save_name)
        save_name = actual_in_download_dir.name

        items_payload.append(
            {
                "link": args.link,
                "media_info": item,
                "save_name": save_name,
            }
        )
        planned_saves.append(
            {
                "save_name": save_name,
                "download_path": actual_in_download_dir,
                "media_category": cat,
                "original_name": item.get("original_name"),
                "size": item.get("size"),
                "duration": item.get("duration"),
            }
        )

    status, dl_data = _api_request(cfg, "POST", "/api/download", {"items": items_payload}, timeout=30.0)
    if status != 200 or dl_data.get("status") != "success":
        raise RuntimeError(dl_data.get("message") or f"创建下载任务失败 (HTTP {status})")

    task_ids: list[str] = dl_data.get("task_ids") or []
    for idx, tid in enumerate(task_ids):
        if idx < len(planned_saves):
            planned_saves[idx]["task_id"] = tid

    if args.no_wait:
        _emit(
            {
                "ok": True,
                "queued": True,
                "link": args.link,
                "task_ids": task_ids,
                "items": [
                    {
                        "task_id": p.get("task_id"),
                        "save_name": p["save_name"],
                        "download_path": str(p["download_path"]),
                        "media_category": p["media_category"],
                    }
                    for p in planned_saves
                ],
            },
            args.json,
        )
        return 0

    deadline = time.time() + args.timeout
    pending_ids = set(task_ids)
    task_map: dict[str, dict[str, Any]] = {}

    while pending_ids and time.time() < deadline:
        _, tasks_res = _api_request(cfg, "GET", "/api/tasks", timeout=15.0)
        for task in tasks_res.get("tasks") or []:
            tid = task.get("id")
            if tid in task_ids:
                task_map[tid] = task
                if task.get("status") in {"completed", "failed"}:
                    pending_ids.discard(tid)
        if pending_ids:
            time.sleep(1.5)

    if pending_ids:
        raise RuntimeError(f"等待下载超时 ({args.timeout}s)，未完成任务: {sorted(pending_ids)}")

    final_files = []
    failed_tasks = []

    for planned in planned_saves:
        tid = planned.get("task_id")
        task = task_map.get(tid or "", {})
        t_status = task.get("status")
        if t_status != "completed":
            failed_tasks.append(
                {
                    "task_id": tid,
                    "save_name": planned["save_name"],
                    "status": t_status,
                    "error": task.get("error_msg") or "下载失败",
                }
            )
            continue

        src_path: Path = planned["download_path"]
        final_path = src_path
        if out_dir and out_dir != download_dir.resolve():
            dest_path = _dedupe_target_path(out_dir, src_path.name)
            if args.keep_source:
                shutil.copy2(src_path, dest_path)
            else:
                shutil.move(str(src_path), str(dest_path))
            final_path = dest_path

        probe_info = _probe_file(final_path) if not args.no_probe else {
            "exists": final_path.is_file(),
            "size_bytes": final_path.stat().st_size if final_path.is_file() else 0,
            "valid": final_path.is_file() and final_path.stat().st_size > 0,
        }

        final_files.append(
            {
                "task_id": tid,
                "file_name": final_path.name,
                "saved_path": str(final_path),
                "media_category": planned["media_category"],
                "verification": probe_info,
            }
        )

    ok = len(failed_tasks) == 0 and all(f["verification"].get("valid") for f in final_files)
    payload = {
        "ok": ok,
        "link": args.link,
        "downloaded_count": len(final_files),
        "failed_count": len(failed_tasks),
        "files": final_files,
        "failed": failed_tasks,
    }
    _emit(payload, args.json)
    return 0 if ok else 1


def cmd_tasks(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    _ensure_running(cfg, auto_start=not args.no_auto_start)
    if args.clear:
        status, data = _api_request(cfg, "POST", "/api/tasks/clear", {})
        if status != 200 or data.get("status") != "success":
            raise RuntimeError(data.get("message") or "清理记录失败")
        _emit({"ok": True, "message": data.get("message", "记录已清理")}, args.json)
        return 0

    status, data = _api_request(cfg, "GET", "/api/tasks")
    if status != 200 or data.get("status") != "success":
        raise RuntimeError(data.get("message") or "获取任务失败")

    tasks = data.get("tasks") or []
    if args.status:
        tasks = [t for t in tasks if t.get("status") == args.status]
    if args.limit > 0:
        tasks = tasks[: args.limit]

    download_dir: Path = cfg["download_dir"]
    simplified = []
    for t in tasks:
        save_name = t.get("save_name") or ""
        simplified.append(
            {
                "id": t.get("id"),
                "save_name": save_name,
                "expected_path": str(download_dir / save_name) if save_name else None,
                "status": t.get("status"),
                "progress": t.get("progress"),
                "speed": t.get("speed"),
                "error_msg": t.get("error_msg"),
                "original_link": t.get("original_link"),
                "created_at": t.get("created_at"),
            }
        )

    _emit({"ok": True, "count": len(simplified), "tasks": simplified}, args.json)
    return 0


def cmd_monitor(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    _ensure_running(cfg, auto_start=not args.no_auto_start)
    action = args.monitor_action

    if action == "list":
        status, data = _api_request(cfg, "GET", "/api/monitor/rules")
        if status != 200 or data.get("status") != "success":
            raise RuntimeError(data.get("message") or "获取监控规则失败")
        _emit({"ok": True, "rules": data.get("rules") or []}, args.json)
        return 0

    if action == "add":
        status, data = _api_request(
            cfg,
            "POST",
            "/api/monitor/rules",
            {"link": args.link, "catchup_limit": args.catchup, "enabled": not args.disabled},
        )
        if status != 200 or data.get("status") != "success":
            raise RuntimeError(data.get("message") or "添加监控规则失败")
        _emit({"ok": True, "rule": data.get("rule")}, args.json)
        return 0

    if action in {"enable", "disable"}:
        status, data = _api_request(
            cfg,
            "PATCH",
            f"/api/monitor/rules/{args.rule_id}",
            {"enabled": action == "enable"},
        )
        if status != 200 or data.get("status") != "success":
            raise RuntimeError(data.get("message") or "更新监控规则失败")
        _emit({"ok": True, "rule": data.get("rule")}, args.json)
        return 0

    if action == "update":
        payload: dict[str, Any] = {}
        if args.catchup is not None:
            payload["catchup_limit"] = args.catchup
        if args.enabled is not None:
            payload["enabled"] = args.enabled.lower() == "true"
        status, data = _api_request(cfg, "PATCH", f"/api/monitor/rules/{args.rule_id}", payload)
        if status != 200 or data.get("status") != "success":
            raise RuntimeError(data.get("message") or "更新监控规则失败")
        _emit({"ok": True, "rule": data.get("rule")}, args.json)
        return 0

    if action == "catchup":
        status, data = _api_request(cfg, "POST", f"/api/monitor/rules/{args.rule_id}/catchup", {})
        if status != 200 or data.get("status") != "success":
            raise RuntimeError(data.get("message") or "触发补抓失败")
        _emit({"ok": True, "message": data.get("message")}, args.json)
        return 0

    if action == "delete":
        status, data = _api_request(cfg, "DELETE", f"/api/monitor/rules/{args.rule_id}")
        if status != 200 or data.get("status") != "success":
            raise RuntimeError(data.get("message") or "删除监控规则失败")
        _emit({"ok": True, "message": data.get("message")}, args.json)
        return 0

    raise RuntimeError(f"不支持的 monitor 操作: {action}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="TG Auto Downloader CLI")
    parser.add_argument("--repo-dir", help="TG_Auto_Download 项目目录路径（默认自动发现）")
    parser.add_argument("--url", help="服务基础 URL，默认读取 .env PORT 生成 http://127.0.0.1:<PORT>")

    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", aliases=["doctor"], help="检查服务状态、登录会话与下载目录")
    p_status.add_argument("--start", action="store_true", help="如果未运行则自动拉起服务")
    p_status.add_argument("--json", action="store_true", help="输出 JSON")

    p_start = sub.add_parser("start", help="在后台启动 TG Auto Downloader 服务")
    p_start.add_argument("--wait-seconds", type=int, default=25, help="等待端口就绪的最长秒数")
    p_start.add_argument("--json", action="store_true", help="输出 JSON")

    p_stop = sub.add_parser("stop", help="停止后台运行的 TG Auto Downloader 服务")
    p_stop.add_argument("--json", action="store_true", help="输出 JSON")

    p_parse = sub.add_parser("parse", help="解析 Telegram 消息/相册链接中的媒体")
    p_parse.add_argument("--link", required=True, help="Telegram 消息链接，如 https://t.me/channel/123")
    p_parse.add_argument("--no-auto-start", action="store_true", help="服务未运行时不自动启动")
    p_parse.add_argument("--json", action="store_true", help="输出 JSON")

    p_dl = sub.add_parser("download", help="解析并下载 Telegram 消息中的视频/媒体")
    p_dl.add_argument("--link", required=True, help="Telegram 消息链接，如 https://t.me/channel/123")
    p_dl.add_argument(
        "--media-type",
        choices=["auto", "video", "photo", "document", "all"],
        default="auto",
        help="筛选媒体类型，默认 auto（消息含视频时优先下载视频；纯图片/相册/文件自动全量下载）",
    )
    p_dl.add_argument(
        "--name-mode",
        choices=["original", "message"],
        default="original",
        help="文件名来源：original（原始文件名）或 message（消息文本名）",
    )
    p_dl.add_argument("--filename", help="自定义保存文件名（自动保留后缀，多文件时自动追加序号）")
    p_dl.add_argument("--out-dir", help="指定最终保存目录（默认保存在服务 DOWNLOAD_DIR）")
    p_dl.add_argument("--keep-source", action="store_true", help="配合 --out-dir 使用，复制而非移动源文件")
    p_dl.add_argument("--no-wait", action="store_true", help="只入队不等待下载完成")
    p_dl.add_argument("--timeout", type=int, default=1200, help="等待下载完成的超时秒数，默认 1200")
    p_dl.add_argument("--no-probe", action="store_true", help="跳过下载后 ffprobe 完整性检查")
    p_dl.add_argument("--no-auto-start", action="store_true", help="服务未运行时不自动启动")
    p_dl.add_argument("--json", action="store_true", help="输出 JSON")

    p_tasks = sub.add_parser("tasks", help="查看或清理下载任务")
    p_tasks.add_argument("--limit", type=int, default=20, help="返回最近条数，默认 20")
    p_tasks.add_argument("--status", choices=["pending", "downloading", "completed", "failed"], help="按状态筛选")
    p_tasks.add_argument("--clear", action="store_true", help="清空数据库下载记录（不删磁盘文件）")
    p_tasks.add_argument("--no-auto-start", action="store_true", help="服务未运行时不自动启动")
    p_tasks.add_argument("--json", action="store_true", help="输出 JSON")

    p_mon = sub.add_parser("monitor", help="管理 Telegram 频道/群组自动监控规则")
    mon_sub = p_mon.add_subparsers(dest="monitor_action", required=True)

    p_mlist = mon_sub.add_parser("list", help="列出监控规则")
    p_mlist.add_argument("--no-auto-start", action="store_true")
    p_mlist.add_argument("--json", action="store_true")

    p_madd = mon_sub.add_parser("add", help="添加监控规则")
    p_madd.add_argument("--link", required=True, help="频道/群组链接或 @username")
    p_madd.add_argument("--catchup", default="10", help="历史补抓条数，数字或 all，默认 10")
    p_madd.add_argument("--disabled", action="store_true", help="创建为停用状态")
    p_madd.add_argument("--no-auto-start", action="store_true")
    p_madd.add_argument("--json", action="store_true")

    for act in ("enable", "disable", "catchup", "delete"):
        p_mact = mon_sub.add_parser(act, help=f"按 ID 执行监控规则 {act}")
        p_mact.add_argument("rule_id", type=int)
        p_mact.add_argument("--no-auto-start", action="store_true")
        p_mact.add_argument("--json", action="store_true")

    p_mupd = mon_sub.add_parser("update", help="更新监控规则配置")
    p_mupd.add_argument("rule_id", type=int)
    p_mupd.add_argument("--catchup", help="历史补抓条数，数字或 all")
    p_mupd.add_argument("--enabled", choices=["true", "false"])
    p_mupd.add_argument("--no-auto-start", action="store_true")
    p_mupd.add_argument("--json", action="store_true")

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    cfg = _resolve_runtime_config(args.repo_dir, args.url)
    as_json = getattr(args, "json", False)

    try:
        if args.command in {"status", "doctor"}:
            return cmd_status(args, cfg)
        if args.command == "start":
            return cmd_start(args, cfg)
        if args.command == "stop":
            return cmd_stop(args, cfg)
        if args.command == "parse":
            return cmd_parse(args, cfg)
        if args.command == "download":
            return cmd_download(args, cfg)
        if args.command == "tasks":
            return cmd_tasks(args, cfg)
        if args.command == "monitor":
            return cmd_monitor(args, cfg)
        parser.print_help()
        return 2
    except Exception as exc:
        if as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
