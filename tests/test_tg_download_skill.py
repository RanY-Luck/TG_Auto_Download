import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CLI_PATH = PROJECT_ROOT / ".agents" / "skills" / "tg-auto-download" / "scripts" / "tg_download_cli.py"

spec = importlib.util.spec_from_file_location("tg_download_cli", CLI_PATH)
tg_download_cli = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(tg_download_cli)


class MockTGDownloaderState:
    def __init__(self, download_dir: Path):
        self.download_dir = download_dir
        self.tasks: list[dict] = []
        self.rules: list[dict] = []
        self.next_rule_id = 1
        self.auth_header = "Basic " + base64.b64encode(b"admin:secret123").decode("ascii")


def make_handler(state: MockTGDownloaderState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def _check_auth(self) -> bool:
            if self.headers.get("Authorization") != state.auth_header:
                self.send_response(401)
                self.end_headers()
                self.wfile.write(b"Unauthorized")
                return False
            return True

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length else b"{}"
            return json.loads(raw.decode("utf-8"))

        def _send_json(self, code: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            if not self._check_auth():
                return
            if self.path == "/api/tasks":
                self._send_json(200, {"status": "success", "tasks": state.tasks})
                return
            if self.path == "/api/monitor/rules":
                self._send_json(200, {"status": "success", "rules": state.rules})
                return
            self._send_json(404, {"status": "error", "message": "not found"})

        def do_POST(self):  # noqa: N802
            if not self._check_auth():
                return
            data = self._read_json()
            if self.path == "/api/parse":
                if "photo_only" in data.get("link", ""):
                    self._send_json(
                        200,
                        {
                            "status": "success",
                            "media": [
                                {
                                    "id": "tg_3647",
                                    "original_name": "photo_3647.jpg",
                                    "message_name": "media_3647.jpg",
                                    "type": "jpg",
                                    "size": "0.4 MB",
                                    "duration": "",
                                    "raw_msg_id": 3647,
                                    "raw_chat_id": "wlplplp",
                                }
                            ],
                        },
                    )
                    return

                self._send_json(
                    200,
                    {
                        "status": "success",
                        "media": [
                            {
                                "id": "tg_101",
                                "original_name": "demo:video.mp4",
                                "message_name": "测试视频.mp4",
                                "type": "mp4",
                                "size": "1.2 MB",
                                "duration": "00:05",
                                "raw_msg_id": 101,
                                "raw_chat_id": "demo_channel",
                            },
                            {
                                "id": "tg_102",
                                "original_name": "cover.jpg",
                                "message_name": "测试封面.jpg",
                                "type": "jpg",
                                "size": "0.3 MB",
                                "duration": "",
                                "raw_msg_id": 102,
                                "raw_chat_id": "demo_channel",
                            },
                        ],
                    },
                )
                return

            if self.path == "/api/download":
                task_ids = []
                for idx, item in enumerate(data.get("items", []), start=1):
                    tid = f"task-{len(state.tasks) + idx}"
                    save_name = item["save_name"]
                    target_file = state.download_dir / save_name
                    target_file.parent.mkdir(parents=True, exist_ok=True)
                    target_file.write_bytes(b"fake-media-payload")
                    state.tasks.insert(
                        0,
                        {
                            "id": tid,
                            "original_link": item.get("link"),
                            "media_info": item.get("media_info"),
                            "save_name": save_name,
                            "status": "completed",
                            "progress": 100,
                            "speed": "10.0 MB/s",
                            "error_msg": "",
                            "created_at": "2026-11-26 12:00:00",
                        },
                    )
                    task_ids.append(tid)
                self._send_json(200, {"status": "success", "task_ids": task_ids})
                return

            if self.path == "/api/tasks/clear":
                state.tasks.clear()
                self._send_json(200, {"status": "success", "message": "记录已清理"})
                return

            if self.path == "/api/monitor/rules":
                rid = state.next_rule_id
                state.next_rule_id += 1
                rule = {
                    "id": rid,
                    "target_type": "channel",
                    "target_value": data["link"],
                    "catchup_limit": 0 if str(data.get("catchup_limit")).lower() == "all" else int(data.get("catchup_limit", 10)),
                    "enabled": bool(data.get("enabled", True)),
                }
                state.rules.append(rule)
                self._send_json(200, {"status": "success", "rule": rule})
                return

            if self.path.startswith("/api/monitor/rules/") and self.path.endswith("/catchup"):
                self._send_json(200, {"status": "success", "message": "已触发历史补抓"})
                return

            self._send_json(404, {"status": "error", "message": "not found"})

        def do_PATCH(self):  # noqa: N802
            if not self._check_auth():
                return
            rid = int(self.path.rsplit("/", 1)[-1])
            data = self._read_json()
            for rule in state.rules:
                if rule["id"] == rid:
                    if "enabled" in data:
                        rule["enabled"] = bool(data["enabled"])
                    if "catchup_limit" in data:
                        rule["catchup_limit"] = int(data["catchup_limit"])
                    self._send_json(200, {"status": "success", "rule": rule})
                    return
            self._send_json(404, {"status": "error", "message": "not found"})

        def do_DELETE(self):  # noqa: N802
            if not self._check_auth():
                return
            rid = int(self.path.rsplit("/", 1)[-1])
            state.rules = [r for r in state.rules if r["id"] != rid]
            self._send_json(200, {"status": "success", "message": "监控规则已删除"})

    return Handler


class TGDownloadCliTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(prefix="tg-skill-test-")
        self.root = Path(self.tmpdir.name)
        self.repo_dir = self.root / "repo"
        self.repo_dir.mkdir()
        (self.repo_dir / "main.py").write_text("# stub\n", encoding="utf-8")
        (self.repo_dir / "tg_client.py").write_text("# stub\n", encoding="utf-8")
        self.download_dir = self.root / "downloads"
        self.download_dir.mkdir()
        self.out_dir = self.root / "custom_out"

        self.state = MockTGDownloaderState(self.download_dir)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.state))
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        (self.repo_dir / ".env").write_text(
            "\n".join(
                [
                    f"PORT={self.port}",
                    f"DOWNLOAD_DIR={self.download_dir}",
                    "WEB_USERNAME=admin",
                    "WEB_PASSWORD=secret123",
                    "DEBUG_MOCK_MODE=false",
                ]
            ),
            encoding="utf-8",
        )

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmpdir.cleanup()

    def _run_cli(self, *args: str) -> dict:
        cmd = [
            sys.executable,
            "-X",
            "utf8",
            str(CLI_PATH),
            "--repo-dir",
            str(self.repo_dir),
            *args,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        return json.loads(res.stdout)

    def test_status_parse_download_tasks_and_monitor(self):
        status = self._run_cli("status", "--json")
        self.assertTrue(status["ok"])
        self.assertTrue(status["service_running"])
        self.assertEqual(status["port"] if "port" in status else self.port, self.port)

        parsed = self._run_cli("parse", "--link", "https://t.me/demo_channel/101", "--json")
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["count"], 2)
        self.assertEqual(parsed["media"][0]["media_category"], "video")
        self.assertEqual(parsed["media"][1]["media_category"], "photo")

        # 默认仅下载 video，并移动到自定义 --out-dir，跳过 ffprobe 以避免伪造字节报错
        dl = self._run_cli(
            "download",
            "--link",
            "https://t.me/demo_channel/101",
            "--out-dir",
            str(self.out_dir),
            "--no-probe",
            "--json",
        )
        self.assertTrue(dl["ok"])
        self.assertEqual(dl["downloaded_count"], 1)
        saved_path = Path(dl["files"][0]["saved_path"])
        self.assertEqual(saved_path.parent, self.out_dir.resolve())
        self.assertEqual(saved_path.name, "demo_video.mp4")
        self.assertTrue(saved_path.is_file())

        # 默认 auto：纯图片链接无需手动指定 --media-type 也可直接下载
        dl_photo = self._run_cli(
            "download",
            "--link",
            "https://t.me/wlplplp/photo_only",
            "--no-probe",
            "--json",
        )
        self.assertTrue(dl_photo["ok"])
        self.assertEqual(dl_photo["downloaded_count"], 1)
        self.assertEqual(dl_photo["files"][0]["media_category"], "photo")
        self.assertEqual(dl_photo["files"][0]["file_name"], "photo_3647.jpg")

        tasks = self._run_cli("tasks", "--json")
        self.assertEqual(tasks["count"], 2)

        added = self._run_cli("monitor", "add", "--link", "https://t.me/demo_channel", "--catchup", "20", "--json")
        rule_id = str(added["rule"]["id"])
        self.assertEqual(added["rule"]["catchup_limit"], 20)

        disabled = self._run_cli("monitor", "disable", rule_id, "--json")
        self.assertFalse(disabled["rule"]["enabled"])

        deleted = self._run_cli("monitor", "delete", rule_id, "--json")
        self.assertTrue(deleted["ok"])

        cleared = self._run_cli("tasks", "--clear", "--json")
        self.assertTrue(cleared["ok"])


if __name__ == "__main__":
    unittest.main()
