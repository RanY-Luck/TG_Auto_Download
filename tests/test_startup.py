import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
STARTUP_PROBE = r"""
import asyncio
import runpy
import sys
import threading
from unittest.mock import patch

from flask import Flask
import database
import tg_client
from services.monitor_runtime import MonitorRuntimeService

mode = sys.argv[2]
verify_recovery_order = sys.argv[3] == 'true'
client_ready = threading.Event()
queue_recovered = threading.Event()
release_catchup = threading.Event()
catchup_started = threading.Event()
catchup_finished = threading.Event()
web_started = threading.Event()

async def initialized_client():
    if mode == 'failed':
        return False
    client_ready.set()
    return True

def recover_empty_queue():
    if verify_recovery_order and mode != 'mock':
        assert client_ready.is_set(), 'Queued downloads were restored before Telegram connected'
    queue_recovered.set()
    return []

async def slow_monitor_start(self):
    catchup_started.set()
    while not release_catchup.is_set():
        await asyncio.sleep(0.01)
    catchup_finished.set()
    return True

def start_web(self, *args, **kwargs):
    assert not catchup_finished.is_set(), 'Web startup waited for monitor catchup to finish'
    web_started.set()
    release_catchup.set()

# Ensure the pre-fix application exits with an assertion instead of hanging.
watchdog = threading.Timer(4, release_catchup.set)
watchdog.start()
try:
    with patch.object(tg_client, 'init_client', initialized_client), \
         patch.object(database, 'recover_incomplete_tasks', recover_empty_queue), \
         patch.object(MonitorRuntimeService, 'start', slow_monitor_start), \
         patch.object(Flask, 'run', start_web):
        runpy.run_path(sys.argv[1], run_name='__main__')
    assert web_started.is_set()
    if mode == 'connected':
        assert queue_recovered.is_set(), 'Queue was not restored after Telegram connected'
        assert catchup_started.wait(3), 'Monitor service was never started'
        assert catchup_finished.wait(3), 'Background catchup did not finish'
    else:
        assert not catchup_started.is_set(), 'Monitor service started without Telegram'
        if mode == 'failed':
            assert not queue_recovered.is_set(), 'Failed login must leave pending tasks untouched'
        else:
            assert queue_recovered.is_set(), 'Mock mode must still restore its queue'
finally:
    release_catchup.set()
    watchdog.cancel()
    tg_client.client.session.close()
    tg_client.telethon_loop.call_soon_threadsafe(tg_client.telethon_loop.stop)
"""


class StartupTests(unittest.TestCase):
    def run_startup_probe(self, mode="connected", verify_recovery_order=False):
        with tempfile.TemporaryDirectory(prefix="tg-startup-test-") as directory:
            env = os.environ.copy()
            env.update(
                API_ID="1",
                API_HASH="0" * 32,
                SESSION_FILE=str(Path(directory) / "test.session"),
                DOWNLOAD_DIR=str(Path(directory) / "downloads"),
                DEBUG_MOCK_MODE="true" if mode == "mock" else "false",
                TELEGRAM_PROXY_URL="",
                PYTHON_DOTENV_DISABLED="1",
                PYTHONPATH=str(PROJECT_ROOT),
            )
            result = subprocess.run(
                [sys.executable, "-X", "utf8", "-c", STARTUP_PROBE, str(PROJECT_ROOT / "main.py"), mode, str(verify_recovery_order).lower()],
                cwd=directory,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_web_starts_without_waiting_for_monitor_catchup(self):
        self.run_startup_probe()

    def test_queue_recovery_waits_for_telegram_connection(self):
        self.run_startup_probe(verify_recovery_order=True)

    def test_failed_login_leaves_pending_tasks_untouched(self):
        self.run_startup_probe(mode="failed")

    def test_mock_mode_still_restores_tasks_without_telegram(self):
        self.run_startup_probe(mode="mock")


if __name__ == "__main__":
    unittest.main()
