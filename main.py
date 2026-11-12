import asyncio
from concurrent.futures import TimeoutError as FuturesTimeoutError
import os
import queue
import threading
import time
import uuid
from functools import wraps

from flask import Flask, Response, jsonify, render_template, request

from database import (
    add_task,
    clear_all_tasks,
    get_all_tasks,
    init_db,
    recover_incomplete_tasks,
    update_task_progress,
    update_task_status,
)
from services import monitor_rules
from services.monitor_runtime import MonitorRuntimeService
from tg_client import download_media, init_client


app = Flask(__name__, template_folder="templates", static_folder="static")

init_db()

DEBUG_MOCK_MODE = os.getenv("DEBUG_MOCK_MODE", "true").lower() == "true"
DOWNLOAD_DIR = os.getenv("DOWNLOAD_DIR", "downloads")
DOWNLOAD_CONCURRENCY = 2
DOWNLOAD_TASK_TIMEOUT_SECONDS = 1000
DEFAULT_MONITOR_CATCHUP_LIMIT = 10
DEFAULT_MONITOR_SAVE_TEMPLATE = "{channel}/{channel}_{date}_{message_id}{ext}"

os.makedirs(DOWNLOAD_DIR, exist_ok=True)

download_queue = queue.Queue()

WEB_USERNAME = os.getenv("WEB_USERNAME", "admin")
WEB_PASSWORD = os.getenv("WEB_PASSWORD", "admin")


def run_async_task(coro):
    from tg_client import run_async_in_thread

    def background_run():
        try:
            run_async_in_thread(coro)
        except Exception as exc:
            print(f"后台异步任务失败: {exc}")

    threading.Thread(target=background_run, daemon=True).start()


def check_auth(username, password):
    return username == WEB_USERNAME and password == WEB_PASSWORD


def authenticate():
    return Response("需验证身份才能访问\n", 401, {"WWW-Authenticate": 'Basic realm="Login Required"'})


def requires_auth(func):
    @wraps(func)
    def decorated(*args, **kwargs):
        auth = request.authorization
        if not auth or not check_auth(auth.username, auth.password):
            return authenticate()
        return func(*args, **kwargs)

    return decorated


def enqueue_download_task(original_link, media_info, save_name):
    task_id = str(uuid.uuid4())
    add_task(task_id, original_link, media_info, save_name)
    download_queue.put(
        {
            "task_id": task_id,
            "media_info": media_info,
            "save_name": save_name,
        }
    )
    return task_id


monitor_service = MonitorRuntimeService(enqueue_download_task=enqueue_download_task)


def _log_download_event(event_type, task_id, save_name, progress=None, speed=None, error=None):
    if event_type == "start":
        print(f"[下载开始] task={task_id} file={save_name}")
        return

    if event_type == "progress":
        progress_text = f"{progress}%" if progress is not None else "--"
        speed_text = speed or "--"
        print(f"[下载进度] task={task_id} file={save_name} progress={progress_text} speed={speed_text}")
        return

    if event_type == "complete":
        print(f"[下载完成] task={task_id} file={save_name}")
        return

    if event_type == "failed":
        print(f"[下载失败] task={task_id} file={save_name} error={error or '未知错误'}")
        return


def _update_monitor_processed_status(media_info, status, file_path=None):
    origin = media_info.get("origin") or {}
    if origin.get("type") != "monitor_rule":
        return

    monitor_rules.update_processed_media_status(
        rule_id=origin["rule_id"],
        chat_id=origin["chat_id"],
        message_id=origin["message_id"],
        status=status,
        file_path=file_path,
        media_key=origin.get("media_key"),
    )


def _mock_download_task(task_id, media_info, save_name):
    try:
        update_task_progress(task_id, 0, "0 MB/s")
        _update_monitor_processed_status(media_info, "downloading", file_path=save_name)
        _log_download_event("start", task_id=task_id, save_name=save_name)
        for percent in range(1, 101):
            time.sleep(0.05)
            speed = f"{max(percent / 8, 0.5):.1f} MB/s"
            update_task_progress(task_id, percent, speed)
            if percent == 1 or percent % 10 == 0 or percent == 100:
                _log_download_event("progress", task_id=task_id, save_name=save_name, progress=percent, speed=speed)
        update_task_status(task_id, "completed")
        _update_monitor_processed_status(media_info, "completed", file_path=save_name)
        _log_download_event("complete", task_id=task_id, save_name=save_name)
    except Exception as exc:
        update_task_status(task_id, "failed", str(exc))
        _update_monitor_processed_status(media_info, "failed", file_path=save_name)
        _log_download_event("failed", task_id=task_id, save_name=save_name, error=str(exc))


async def _real_download_task(task_id, media_info, save_name):
    chat_id = media_info.get("raw_chat_id")
    msg_id = media_info.get("raw_msg_id")
    save_path = os.path.join(DOWNLOAD_DIR, save_name)

    update_task_progress(task_id, 0, "0 MB/s")
    _update_monitor_processed_status(media_info, "downloading", file_path=save_name)
    _log_download_event("start", task_id=task_id, save_name=save_name)

    last_time = time.time()
    last_bytes = 0

    async def progress_callback(current, total):
        nonlocal last_time, last_bytes
        now = time.time()
        if now - last_time < 1.0 and current != total:
            return

        percent = int(current * 100 / total) if total else 0
        speed_bytes = current - last_bytes
        elapsed = now - last_time
        speed_mb = speed_bytes / (1024 * 1024) / elapsed if elapsed > 0 else 0
        speed = f"{speed_mb:.1f} MB/s"
        update_task_progress(task_id, percent, speed)
        _log_download_event("progress", task_id=task_id, save_name=save_name, progress=percent, speed=speed)
        last_time = now
        last_bytes = current

    success = await download_media(chat_id, msg_id, save_path, progress_callback)
    if success:
        update_task_status(task_id, "completed")
        _update_monitor_processed_status(media_info, "completed", file_path=save_name)
        _log_download_event("complete", task_id=task_id, save_name=save_name)
        return

    update_task_status(task_id, "failed", "下载失败")
    _update_monitor_processed_status(media_info, "failed", file_path=save_name)
    _log_download_event("failed", task_id=task_id, save_name=save_name, error="下载失败")


def _execute_download_task(task):
    from tg_client import run_async_in_thread

    try:
        if DEBUG_MOCK_MODE:
            _mock_download_task(task["task_id"], task["media_info"], task["save_name"])
            return

        run_async_in_thread(
            _real_download_task(task["task_id"], task["media_info"], task["save_name"]),
            timeout=DOWNLOAD_TASK_TIMEOUT_SECONDS,
        )
    except FuturesTimeoutError:
        error_message = f"下载超时，已超过 {DOWNLOAD_TASK_TIMEOUT_SECONDS} 秒"
        update_task_status(task["task_id"], "failed", error_message)
        _update_monitor_processed_status(task["media_info"], "failed", file_path=task["save_name"])
        _log_download_event("failed", task_id=task["task_id"], save_name=task["save_name"], error=error_message)
    except Exception as exc:
        update_task_status(task["task_id"], "failed", str(exc))
        _update_monitor_processed_status(task["media_info"], "failed", file_path=task["save_name"])
        _log_download_event("failed", task_id=task["task_id"], save_name=task["save_name"], error=str(exc))


def _download_worker():
    while True:
        task = download_queue.get()
        try:
            _execute_download_task(task)
        finally:
            download_queue.task_done()


for _ in range(DOWNLOAD_CONCURRENCY):
    threading.Thread(target=_download_worker, daemon=True).start()


def restore_incomplete_download_tasks():
    recovered_tasks = recover_incomplete_tasks()
    for task in recovered_tasks:
        task_payload = {
            "task_id": task["id"],
            "media_info": task["media_info"],
            "save_name": task["save_name"],
        }
        _update_monitor_processed_status(task["media_info"], "queued", file_path=task["save_name"])
        download_queue.put(task_payload)
    return len(recovered_tasks)


def _serialize_monitor_rule(rule):
    runtime = monitor_rules.get_runtime_state(rule["id"]) or {}
    return {
        **rule,
        "runtime": runtime,
        "catchup_limit_display": "全部" if rule["catchup_limit"] == 0 else str(rule["catchup_limit"]),
        "last_seen_at_display": monitor_rules.format_runtime_timestamp_for_display(runtime.get("last_seen_at")),
        "last_scan_at_display": monitor_rules.format_runtime_timestamp_for_display(runtime.get("last_scan_at")),
    }


def _parse_catchup_limit(value):
    if value is None or value == "":
        return DEFAULT_MONITOR_CATCHUP_LIMIT

    if isinstance(value, str) and value.strip().lower() in {"all", "全部"}:
        return 0

    catchup_limit = int(value)
    if catchup_limit <= 0:
        raise ValueError("历史回补条数必须大于 0，或者填写 all / 全部")
    return catchup_limit


def _create_monitor_rule_payload(data):
    link = str(data.get("link", "")).strip()
    if not link:
        raise ValueError("群组链接不能为空")

    catchup_limit = _parse_catchup_limit(data.get("catchup_limit", DEFAULT_MONITOR_CATCHUP_LIMIT))

    return {
        "target_type": "channel",
        "target_value": link,
        "media_types": ["photo", "video"],
        "catchup_enabled": True,
        "catchup_limit": catchup_limit,
        "save_template": DEFAULT_MONITOR_SAVE_TEMPLATE,
        "dedupe_mode": "channel_msg_media",
        "enabled": bool(data.get("enabled", True)),
    }


def _refresh_rule_runtime_state(rule):
    if DEBUG_MOCK_MODE:
        monitor_rules.upsert_runtime_state(
            rule["id"],
            is_running=False,
            last_error="DEBUG_MOCK_MODE 已启用，未连接 Telegram 实时监控",
        )
        return

    if rule["enabled"]:
        run_async_task(monitor_service.activate_rule(rule["id"], run_catchup=True))
    else:
        monitor_rules.upsert_runtime_state(rule["id"], is_running=False, last_error=None)
        run_async_task(monitor_service.refresh_subscriptions())


@app.route("/")
@requires_auth
def index():
    return render_template("index.html")


@app.route("/api/parse", methods=["POST"])
@requires_auth
def parse_link():
    data = request.get_json() or {}
    link = data.get("link", "")

    if DEBUG_MOCK_MODE:
        time.sleep(1.0)
        if "error" in link:
            return jsonify({"status": "error", "message": "该消息无媒体或无权访问"})
        return jsonify(
            {
                "status": "success",
                "media": [
                    {
                        "id": "mock_01",
                        "thumb": "",
                        "original_name": "cat_video_hd.mp4",
                        "message_name": "cute_cat.mp4",
                        "type": "mp4",
                        "size": "15.4 MB",
                    },
                    {
                        "id": "mock_02",
                        "thumb": "",
                        "original_name": "album_01.jpg",
                        "message_name": "photo_album_1.jpg",
                        "type": "jpg",
                        "size": "2.1 MB",
                    },
                ],
            }
        )

    if not link:
        return jsonify({"status": "error", "message": "链接不能为空"})

    try:
        from tg_client import parse_message, run_async_in_thread

        result = run_async_in_thread(parse_message(link))
        return jsonify(result)
    except Exception as exc:
        return jsonify({"status": "error", "message": f"服务器内部错误: {exc}"})


@app.route("/api/tasks", methods=["GET"])
@requires_auth
def get_tasks():
    return jsonify({"status": "success", "tasks": get_all_tasks()})


@app.route("/api/tasks/clear", methods=["POST"])
@requires_auth
def clear_tasks():
    try:
        clear_all_tasks()
        return jsonify({"status": "success", "message": "记录已清理"})
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)})


@app.route("/api/download", methods=["POST"])
@requires_auth
def start_download():
    data = request.get_json() or {}
    items = data.get("items", [])
    if not items:
        return jsonify({"status": "error", "message": "未选择任何媒体"})

    created_tasks = []
    for item in items:
        media_info = item.get("media_info") or {}
        save_name = item.get("save_name", "")
        original_link = item.get("link", "")
        if not media_info or not save_name:
            continue
        created_tasks.append(enqueue_download_task(original_link, media_info, save_name))

    if not created_tasks:
        return jsonify({"status": "error", "message": "未生成任何下载任务"})

    return jsonify({"status": "success", "message": "下载任务已添加", "task_ids": created_tasks})


@app.route("/api/monitor/rules", methods=["GET"])
@requires_auth
def get_monitor_rules():
    rules = [_serialize_monitor_rule(rule) for rule in monitor_rules.list_monitor_rules()]
    return jsonify({"status": "success", "rules": rules})


@app.route("/api/monitor/rules", methods=["POST"])
@requires_auth
def create_monitor_rule():
    data = request.get_json() or {}
    try:
        rule = monitor_rules.create_monitor_rule(_create_monitor_rule_payload(data))
        _refresh_rule_runtime_state(rule)
        return jsonify({"status": "success", "rule": _serialize_monitor_rule(rule)})
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)})


@app.route("/api/monitor/rules/<int:rule_id>", methods=["PATCH"])
@requires_auth
def patch_monitor_rule(rule_id):
    data = request.get_json() or {}
    try:
        updates = {}
        if "enabled" in data:
            updates["enabled"] = bool(data["enabled"])
        if "catchup_limit" in data:
            updates["catchup_limit"] = _parse_catchup_limit(data["catchup_limit"])

        rule = monitor_rules.update_monitor_rule(rule_id, updates)
        if not rule:
            return jsonify({"status": "error", "message": "监控规则不存在"}), 404

        _refresh_rule_runtime_state(rule)
        return jsonify({"status": "success", "rule": _serialize_monitor_rule(rule)})
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)})


@app.route("/api/monitor/rules/<int:rule_id>", methods=["DELETE"])
@requires_auth
def delete_monitor_rule(rule_id):
    deleted = monitor_rules.delete_monitor_rule(rule_id)
    if not deleted:
        return jsonify({"status": "error", "message": "监控规则不存在"}), 404

    if not DEBUG_MOCK_MODE:
        run_async_task(monitor_service.refresh_subscriptions())

    return jsonify({"status": "success", "message": "监控规则已删除"})


@app.route("/api/monitor/rules/<int:rule_id>/catchup", methods=["POST"])
@requires_auth
def catchup_monitor_rule(rule_id):
    rule = monitor_rules.get_monitor_rule(rule_id)
    if not rule:
        return jsonify({"status": "error", "message": "监控规则不存在"}), 404

    if DEBUG_MOCK_MODE:
        return jsonify({"status": "error", "message": "DEBUG_MOCK_MODE 下无法执行真实补抓"})

    run_async_task(monitor_service.catch_up_rule(rule_id))
    return jsonify({"status": "success", "message": "已触发历史补抓"})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 7979))
    client_ready = DEBUG_MOCK_MODE
    if not DEBUG_MOCK_MODE:
        print("正在初始化 Telegram 客户端...")
        from tg_client import run_async_in_thread

        client_ready = run_async_in_thread(init_client())

    if client_ready:
        restored_count = restore_incomplete_download_tasks()
        if restored_count:
            print(f"已恢复 {restored_count} 个未完成下载任务")

        if not DEBUG_MOCK_MODE:
            run_async_task(monitor_service.start())

    app.run(host="0.0.0.0", port=port, debug=False)
