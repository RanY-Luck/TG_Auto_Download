import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CLIENT_PROBE = """
import json
import tg_client

print(json.dumps(tg_client.client._proxy))
tg_client.client.session.close()
tg_client.telethon_loop.call_soon_threadsafe(tg_client.telethon_loop.stop)
"""


class TelegramProxyTests(unittest.TestCase):
    def run_client_probe(self, proxy_url):
        # Import the real client without connecting or opening the user's session.
        with tempfile.TemporaryDirectory(prefix="tg-proxy-test-") as directory:
            env = os.environ.copy()
            env.update(
                API_ID="1",
                API_HASH="0" * 32,
                SESSION_FILE=str(Path(directory) / "test.session"),
                PYTHON_DOTENV_DISABLED="1",
                PYTHONPATH=str(PROJECT_ROOT),
            )
            if proxy_url is None:
                env.pop("TELEGRAM_PROXY_URL", None)
            else:
                env["TELEGRAM_PROXY_URL"] = proxy_url
            return subprocess.run(
                [sys.executable, "-X", "utf8", "-c", CLIENT_PROBE],
                cwd=directory,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=15,
            )

    def probe_proxy(self, url):
        result = self.run_client_probe(url)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_configured_socks5_proxy_reaches_telethon(self):
        self.assertEqual(
            self.probe_proxy("socks5://127.0.0.1:7897"),
            {
                "proxy_type": "socks5",
                "addr": "127.0.0.1",
                "port": 7897,
                "rdns": True,
                "username": None,
                "password": None,
            },
        )

    def test_no_proxy_preserves_direct_connections(self):
        for value in (None, "", "   "):
            with self.subTest(value=value):
                self.assertIsNone(self.probe_proxy(value))

    def test_supported_protocols_and_whitespace(self):
        for protocol in ("http", "socks4", "socks5"):
            with self.subTest(protocol=protocol):
                proxy = self.probe_proxy(f"  {protocol}://proxy.example:1080/  ")
                self.assertEqual(proxy["proxy_type"], protocol)
                self.assertEqual(proxy["addr"], "proxy.example")
                self.assertEqual(proxy["port"], 1080)

    def test_ipv6_proxy(self):
        proxy = self.probe_proxy("socks5://[::1]:1080")
        self.assertEqual(proxy["addr"], "::1")
        self.assertEqual(proxy["port"], 1080)

    def test_percent_encoded_credentials(self):
        proxy = self.probe_proxy("socks5://user%40example:p%3Ass%2Fword@localhost:1080")
        self.assertEqual(proxy["username"], "user@example")
        self.assertEqual(proxy["password"], "p:ss/word")

    def test_invalid_configuration_is_rejected(self):
        for value in (
            "127.0.0.1:7897",
            "https://localhost:1080",
            "ftp://localhost:1080",
            "socks5://:1080",
            "socks5://localhost",
            "socks5://localhost:0",
            "socks5://localhost:65536",
            "socks5://localhost:not-a-port",
            "socks5://localhost:1080/path",
            "socks5://localhost:1080?param=value",
            "socks5://localhost:1080#fragment",
            "socks5://bad host:1080",
        ):
            with self.subTest(value=value):
                result = self.run_client_probe(value)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("TELEGRAM_PROXY_URL", result.stderr)

    def test_invalid_proxy_errors_do_not_expose_credentials(self):
        url = "socks5://private-user:private-password@localhost:not-a-port"
        result = self.run_client_probe(url)
        self.assertNotEqual(result.returncode, 0)
        output = result.stdout + result.stderr
        self.assertIn("TELEGRAM_PROXY_URL", output)
        self.assertNotIn("private-user", output)
        self.assertNotIn("private-password", output)
        self.assertNotIn(url, output)


if __name__ == "__main__":
    unittest.main()
