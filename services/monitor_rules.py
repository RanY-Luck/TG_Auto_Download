import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

import database


INVALID_PATH_CHARS = '<>:"/\\|?*'
VALID_TARGET_TYPES = {"channel", "chat", "user"}
VALID_MEDIA_TYPES = {"photo", "video", "document", "audio"}
VALID_DEDUPE_MODES = {"channel_msg_media"}
ASIA_SHANGHAI = timezone(timedelta(hours=8))
UNSET = object()


def _connect():
    return sqlite3.connect(database.DB_PATH)


def _utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _download_root():
    return Path(os.getenv("DOWNLOAD_DIR", "downloads"))


def _sanitize_part(value):
    cleaned = "".join("_" if ch in INVALID_PATH_CHARS else ch for ch in str(value).strip())
    cleaned = "_".join(cleaned.split())
    return cleaned or "unknown"


def _parse_timestamp(value):
    if not value:
        return None

    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _normalize_media_types(media_types):
    if not isinstance(media_types, list) or not media_types:
        raise ValueError("media_types must be a non-empty list")

    normalized = []
    for media_type in media_types:
        value = str(media_type).strip().lower()
        if value not in VALID_MEDIA_TYPES:
            raise ValueError(f"unsupported media type: {media_type}")
        if value not in normalized:
            normalized.append(value)
    return normalized


def _row_to_rule(row):
    if row is None:
        return None

    rule = dict(row)
    rule["media_types"] = json.loads(rule["media_types"])
    rule["catchup_enabled"] = bool(rule["catchup_enabled"])
    rule["enabled"] = bool(rule["enabled"])
    return rule


def _row_to_runtime(row):
    if row is None:
        return None

    runtime = dict(row)
    runtime["is_running"] = bool(runtime["is_running"])
    return runtime


def validate_monitor_rule_payload(rule_data, partial=False):
    if not isinstance(rule_data, dict):
        raise ValueError("rule_data must be a dictionary")

    validated = {}

    if not partial or "target_type" in rule_data:
        target_type = str(rule_data.get("target_type", "channel")).strip().lower()
        if target_type not in VALID_TARGET_TYPES:
            raise ValueError("target_type must be channel, chat, or user")
        validated["target_type"] = target_type

    if not partial or "target_value" in rule_data:
        target_value = str(rule_data.get("target_value", "")).strip()
        if not target_value:
            raise ValueError("target_value is required")
        validated["target_value"] = target_value

    if not partial or "media_types" in rule_data:
        validated["media_types"] = _normalize_media_types(rule_data.get("media_types"))

    if not partial or "catchup_enabled" in rule_data:
        validated["catchup_enabled"] = bool(rule_data.get("catchup_enabled", False))

    if not partial or "catchup_limit" in rule_data:
        catchup_limit = int(rule_data.get("catchup_limit", 0))
        if catchup_limit < 0:
            raise ValueError("catchup_limit must be >= 0")
        validated["catchup_limit"] = catchup_limit

    if not partial or "save_template" in rule_data:
        save_template = str(rule_data.get("save_template", "")).strip()
        if not save_template:
            raise ValueError("save_template is required")
        validated["save_template"] = save_template

    if not partial or "dedupe_mode" in rule_data:
        dedupe_mode = str(rule_data.get("dedupe_mode", "channel_msg_media")).strip()
        if dedupe_mode not in VALID_DEDUPE_MODES:
            raise ValueError("unsupported dedupe_mode")
        validated["dedupe_mode"] = dedupe_mode

    if not partial or "enabled" in rule_data:
        validated["enabled"] = bool(rule_data.get("enabled", True))

    if "last_checked_message_id" in rule_data:
        last_checked = rule_data["last_checked_message_id"]
        validated["last_checked_message_id"] = int(last_checked) if last_checked is not None else None

    if "last_error" in rule_data:
        last_error = rule_data["last_error"]
        validated["last_error"] = str(last_error).strip() if last_error else None

    return validated


def create_monitor_rule(rule_data):
    validated = validate_monitor_rule_payload(rule_data)
    conn = _connect()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO monitor_rules (
            target_type,
            target_value,
            media_types,
            catchup_enabled,
            catchup_limit,
            save_template,
            dedupe_mode,
            enabled
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            validated["target_type"],
            validated["target_value"],
            json.dumps(validated["media_types"]),
            int(validated["catchup_enabled"]),
            validated["catchup_limit"],
            validated["save_template"],
            validated["dedupe_mode"],
            int(validated["enabled"]),
        ),
    )
    conn.commit()
    created_id = cursor.lastrowid
    cursor.execute("SELECT * FROM monitor_rules WHERE id = ?", (created_id,))
    rule = _row_to_rule(cursor.fetchone())
    conn.close()
    return rule


def get_monitor_rule(rule_id):
    conn = _connect()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM monitor_rules WHERE id = ?", (rule_id,))
    rule = _row_to_rule(cursor.fetchone())
    conn.close()
    return rule


def list_monitor_rules(enabled_only=False):
    conn = _connect()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    query = "SELECT * FROM monitor_rules"
    params = ()
    if enabled_only:
        query += " WHERE enabled = 1"
    query += " ORDER BY id ASC"
    cursor.execute(query, params)
    rules = [_row_to_rule(row) for row in cursor.fetchall()]
    conn.close()
    return rules


def update_monitor_rule(rule_id, rule_data):
    validated = validate_monitor_rule_payload(rule_data, partial=True)
    if not validated:
        return get_monitor_rule(rule_id)

    assignments = []
    values = []
    for key, value in validated.items():
        assignments.append(f"{key} = ?")
        if key == "media_types":
            values.append(json.dumps(value))
        elif key in {"catchup_enabled", "enabled"}:
            values.append(int(value))
        else:
            values.append(value)

    assignments.append("updated_at = CURRENT_TIMESTAMP")
    values.append(rule_id)

    conn = _connect()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute(
        f"UPDATE monitor_rules SET {', '.join(assignments)} WHERE id = ?",
        tuple(values),
    )
    conn.commit()
    cursor.execute("SELECT * FROM monitor_rules WHERE id = ?", (rule_id,))
    rule = _row_to_rule(cursor.fetchone())
    conn.close()
    return rule


def delete_monitor_rule(rule_id):
    conn = _connect()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM processed_media WHERE rule_id = ?", (rule_id,))
    cursor.execute("DELETE FROM monitor_runtime WHERE rule_id = ?", (rule_id,))
    cursor.execute("DELETE FROM monitor_rules WHERE id = ?", (rule_id,))
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return deleted


def set_monitor_rule_enabled(rule_id, enabled):
    return update_monitor_rule(rule_id, {"enabled": bool(enabled)})


def render_save_path(template, context):
    safe_context = {key: _sanitize_part(value) for key, value in context.items()}
    rendered = template.format(**safe_context)
    normalized_parts = [part for part in PurePosixPath(rendered).parts if part not in ("", ".")]
    sanitized_parts = [_sanitize_part(part) for part in normalized_parts]
    return str(PurePosixPath(*sanitized_parts))


def is_media_processed(rule_id, chat_id, message_id, media_key):
    conn = _connect()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT file_path, status
        FROM processed_media
        WHERE rule_id = ? AND chat_id = ? AND message_id = ? AND media_key = ?
        ORDER BY id DESC
        """,
        (rule_id, str(chat_id), message_id, media_key),
    )
    rows = cursor.fetchall()
    conn.close()

    if not rows:
        return False

    download_root = _download_root()
    for row in rows:
        if row["status"] != "completed":
            continue
        file_path = row["file_path"]
        if not file_path:
            continue
        target = download_root / file_path
        if target.exists() and target.is_file() and target.stat().st_size > 0:
            return True

    return False


def has_active_download_task(chat_id, message_id):
    conn = _connect()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT media_info, status, created_at
        FROM download_tasks
        WHERE status IN ('pending', 'preparing', 'downloading')
        ORDER BY created_at DESC
        """
    )
    rows = cursor.fetchall()
    conn.close()

    normalized_chat_id = str(chat_id)

    for row in rows:
        media_info = json.loads(row["media_info"])
        if str(media_info.get("raw_chat_id")) != normalized_chat_id or media_info.get("raw_msg_id") != message_id:
            continue
        return True

    return False


def update_processed_media_status(rule_id, chat_id, message_id, status, file_path=None, media_key=None):
    conn = _connect()
    cursor = conn.cursor()
    values = [status]
    set_clauses = ["status = ?"]
    if file_path is not None:
        set_clauses.append("file_path = ?")
        values.append(file_path)
    where_clause = "WHERE rule_id = ? AND chat_id = ? AND message_id = ?"
    values.extend([rule_id, str(chat_id), message_id])
    if media_key is not None:
        where_clause += " AND media_key = ?"
        values.append(media_key)
    cursor.execute(
        f"""
        UPDATE processed_media
        SET {", ".join(set_clauses)}
        WHERE id = (
            SELECT id
            FROM processed_media
            {where_clause}
            ORDER BY id DESC
            LIMIT 1
        )
        """,
        tuple(values),
    )
    updated = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return updated


def mark_media_processed(rule_id, chat_id, message_id, media_key, file_path="", status="queued"):
    conn = _connect()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO processed_media (
            rule_id,
            chat_id,
            message_id,
            media_key,
            file_path,
            status
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (rule_id, str(chat_id), message_id, media_key, file_path, status),
    )
    conn.commit()
    conn.close()


def upsert_runtime_state(
    rule_id,
    is_running=UNSET,
    last_seen_at=UNSET,
    last_message_id=UNSET,
    last_scan_at=UNSET,
    last_error=UNSET,
):
    current = get_runtime_state(rule_id) or {"rule_id": rule_id}
    payload = {
        "rule_id": rule_id,
        "is_running": current.get("is_running", False) if is_running is UNSET else bool(is_running),
        "last_seen_at": current.get("last_seen_at") if last_seen_at is UNSET else last_seen_at,
        "last_message_id": current.get("last_message_id") if last_message_id is UNSET else last_message_id,
        "last_scan_at": current.get("last_scan_at") if last_scan_at is UNSET else last_scan_at,
        "last_error": current.get("last_error") if last_error is UNSET else last_error,
    }

    conn = _connect()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO monitor_runtime (
            rule_id,
            is_running,
            last_seen_at,
            last_message_id,
            last_scan_at,
            last_error
        ) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(rule_id) DO UPDATE SET
            is_running = excluded.is_running,
            last_seen_at = excluded.last_seen_at,
            last_message_id = excluded.last_message_id,
            last_scan_at = excluded.last_scan_at,
            last_error = excluded.last_error
        """,
        (
            payload["rule_id"],
            int(payload["is_running"]),
            payload["last_seen_at"],
            payload["last_message_id"],
            payload["last_scan_at"],
            payload["last_error"],
        ),
    )
    conn.commit()
    conn.close()
    return get_runtime_state(rule_id)


def get_runtime_state(rule_id):
    conn = _connect()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM monitor_runtime WHERE rule_id = ?", (rule_id,))
    state = _row_to_runtime(cursor.fetchone())
    conn.close()
    return state


def list_runtime_states():
    conn = _connect()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM monitor_runtime ORDER BY rule_id ASC")
    states = [_row_to_runtime(row) for row in cursor.fetchall()]
    conn.close()
    return states


def runtime_timestamp():
    return _utcnow()


def format_runtime_timestamp_for_display(value):
    parsed = _parse_timestamp(value)
    if parsed is None:
        return None
    return parsed.astimezone(ASIA_SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")
