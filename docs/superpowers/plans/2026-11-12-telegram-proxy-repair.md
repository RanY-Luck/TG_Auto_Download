# Telegram Proxy Repair Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Restore real Telegram downloads using the existing local proxy.

**Architecture:** Parse one optional proxy URL in a small configuration helper and
pass its result to the existing TelegramClient. Keep queue, login, persistence,
and download semantics unchanged. Diagnose any additional runtime failures from
fresh evidence rather than extending this repair speculatively.

**Tech Stack:** Python 3.11, Telethon, python-socks asyncio backend, Flask, unittest.

---

### Task 1: Reproduce missing proxy wiring in isolated tests

**Files:** Create `tests/test_telegram_proxy.py`.

- [x] Run subprocess imports of the real `tg_client` with dummy `API_ID`/`API_HASH`,
  `PYTHON_DOTENV_DISABLED=1`, a temporary `SESSION_FILE`, and no network requests.
- [x] Assert `client._proxy` is the parsed SOCKS5 dictionary when
  `TELEGRAM_PROXY_URL=socks5://127.0.0.1:7897`; demonstrate failure before repair.
- [x] Cover absent/blank values, HTTP/SOCKS4, IPv6, percent-encoded credentials,
  invalid protocol/host/port, and credential-safe validation errors.
- [x] Run `.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p test_telegram_proxy.py -v`.

### Task 2: Implement the minimal connection repair

**Files:** Create `services/telegram_proxy.py`; modify `tg_client.py`,
`requirements.txt`, `.env.example`, and `README.md`; update ignored `.env` locally.

- [x] Implement `parse_telegram_proxy_url(value)` using `urllib.parse.urlsplit`
  and `unquote`: return `None` for blank input; otherwise validate
  `socks5`/`socks4`/`http`, host and explicit port in 1..65535, no query/fragment
  or non-root path; return `proxy_type`, `addr`, `port`, `rdns=True`, decoded
  `username`, and decoded `password`. Raise a generic ValueError, without
  including the input URL or chained parsing exception, for invalid input.
- [x] Pass `proxy=parse_telegram_proxy_url(os.getenv("TELEGRAM_PROXY_URL"))` to
  the existing TelegramClient constructor. Do not modify the user's timeout.
- [x] Add `python-socks[asyncio]` to requirements and install with the project venv.
- [x] Document optional proxy setup, direct fallback, and Docker host addressing.
- [x] Set only `TELEGRAM_PROXY_URL=socks5://127.0.0.1:7897` in the local ignored
  `.env`, preserving other values and retaining a private backup.
- [x] Re-run regression tests, compilation, `pip check`, and `git diff --check`.

### Task 3: Restart and verify real downloads

- [x] Stop only the diagnostic main.py process owned by this session, verifying
  PID, executable, and child process ancestry first.
- [x] Start `.venv/Scripts/python.exe -X utf8 -u main.py` with a hidden window,
  project working directory, and stdout/stderr redirected to ignored local logs.
- [x] Confirm real Telegram authorization and enabled monitoring activity.
- [x] Verify authenticated local web and API responses; do not print credentials.
- [x] Observe or enqueue one real media download from existing project task data;
  use a unique output path if manually enqueuing to avoid replacing user files.
- [x] Check its completed database status and a non-empty file on disk. If
  possible compare its byte count with Telegram's declared file size.
- [x] Review the diff, preserve user changes, leave the service running, and report
  the URL, exact root cause, download evidence, and remaining limitations.

No commits, history rewriting, data clearing, or global network changes are part
of this repair. Work in the user's existing runtime directory to preserve its
configured session and virtual environment.

### Additional verified repair: nonblocking monitor startup

- [x] Reproduce blocked Flask startup with an isolated `tests/test_startup.py`
  regression (fake Telegram authorization, real main startup, slow catchup).
- [x] Change only the monitor start call in `main.py` to `run_async_task`.
- [x] Verify the startup regression, full suite, and live HTTP/download behavior.

### Additional verified runtime repairs and final results

- [x] Reproduce premature queue recovery and failed-login recovery in tests; gate
  recovery on client readiness without changing the existing 1000-second timeout.
- [x] Verify WinError 10013 against Windows excluded port ranges and configure
  only the local `.env` to use the available port 17979.
- [x] Benchmark the slow pure-Python crypto fallback, install cryptg, and include
  it in requirements so future installations also use native media encryption.
- [x] Run the complete suite: 11 tests passed; compileall, pip check, diff check passed.
- [x] Review the proxy and startup changes independently; no blocking issues found.
- [x] Complete a real 93,070-byte photo download and verify its database/API status
  and byte-for-byte size agreement with Telegram metadata.
