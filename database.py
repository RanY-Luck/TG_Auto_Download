import json
import sqlite3


DB_PATH = "tasks.db"


def _connect():
    return sqlite3.connect(DB_PATH)


def init_db():
    conn = _connect()
    cursor = conn.cursor()
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS download_tasks (
            id TEXT PRIMARY KEY,
            original_link TEXT,
            media_info TEXT,
            save_name TEXT,
            status TEXT,
            progress INTEGER DEFAULT 0,
            speed TEXT DEFAULT '',
            error_msg TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS parse_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            link TEXT,
            media_count INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS monitor_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_type TEXT NOT NULL,
            target_value TEXT NOT NULL,
            media_types TEXT NOT NULL,
            catchup_enabled INTEGER NOT NULL DEFAULT 1,
            catchup_limit INTEGER NOT NULL DEFAULT 10,
            save_template TEXT NOT NULL,
            dedupe_mode TEXT NOT NULL DEFAULT 'channel_msg_media',
            enabled INTEGER NOT NULL DEFAULT 1,
            last_checked_message_id INTEGER,
            last_error TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS monitor_runtime (
            rule_id INTEGER PRIMARY KEY,
            is_running INTEGER NOT NULL DEFAULT 0,
            last_seen_at TEXT,
            last_message_id INTEGER,
            last_scan_at TEXT,
            last_error TEXT,
            FOREIGN KEY(rule_id) REFERENCES monitor_rules(id) ON DELETE CASCADE
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS processed_media (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule_id INTEGER NOT NULL,
            chat_id TEXT NOT NULL,
            message_id INTEGER NOT NULL,
            media_key TEXT NOT NULL,
            file_path TEXT,
            status TEXT NOT NULL DEFAULT 'queued',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(rule_id) REFERENCES monitor_rules(id) ON DELETE CASCADE
        )
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_processed_media_lookup
        ON processed_media(rule_id, chat_id, message_id, media_key)
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_download_tasks_status
        ON download_tasks(status, created_at)
        """
    )
    conn.commit()
    conn.close()


def add_task(task_id, link, media_info, save_name):
    conn = _connect()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO download_tasks (id, original_link, media_info, save_name, status)
        VALUES (?, ?, ?, ?, 'pending')
        """,
        (task_id, link, json.dumps(media_info, ensure_ascii=False), save_name),
    )
    conn.commit()
    conn.close()


def update_task_progress(task_id, progress, speed, status="downloading"):
    conn = _connect()
    cursor = conn.cursor()
    cursor.execute(
        """
        UPDATE download_tasks
        SET progress = ?, speed = ?, status = ?
        WHERE id = ?
        """,
        (progress, speed, status, task_id),
    )
    conn.commit()
    conn.close()


def update_task_status(task_id, status, error_msg=""):
    conn = _connect()
    cursor = conn.cursor()
    cursor.execute(
        """
        UPDATE download_tasks
        SET status = ?, error_msg = ?
        WHERE id = ?
        """,
        (status, error_msg, task_id),
    )
    conn.commit()
    conn.close()


def clear_all_tasks():
    conn = _connect()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM download_tasks")
    conn.commit()
    conn.close()


def get_all_tasks():
    conn = _connect()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM download_tasks ORDER BY created_at DESC")
    rows = cursor.fetchall()
    conn.close()

    tasks = []
    for row in rows:
        task = dict(row)
        task["media_info"] = json.loads(task["media_info"])
        tasks.append(task)
    return tasks


def recover_incomplete_tasks():
    conn = _connect()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT *
        FROM download_tasks
        WHERE status IN ('pending', 'preparing', 'downloading')
        ORDER BY created_at ASC
        """
    )
    rows = cursor.fetchall()

    cursor.execute(
        """
        UPDATE download_tasks
        SET status = 'pending', progress = 0, speed = '', error_msg = ''
        WHERE status IN ('pending', 'preparing', 'downloading')
        """
    )
    conn.commit()
    conn.close()

    tasks = []
    for row in rows:
        task = dict(row)
        task["media_info"] = json.loads(task["media_info"])
        task["status"] = "pending"
        task["progress"] = 0
        task["speed"] = ""
        task["error_msg"] = ""
        tasks.append(task)
    return tasks


def clear_completed_tasks():
    conn = _connect()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM download_tasks WHERE status IN ('completed', 'failed')")
    conn.commit()
    conn.close()


if __name__ == "__main__":
    init_db()
    print("Database initialized.")
