# Telegram Proxy Repair Design

## Goal and evidence

Restore real Telegram downloads, not only the Flask page. The current environment
can connect to Telegram through its local SOCKS5 proxy, while direct TCP connections
time out. Telethon does not inherit the Windows system proxy, and the application
currently does not pass a proxy to TelegramClient.

## Scope

- Add optional `TELEGRAM_PROXY_URL`, with explicit SOCKS5, SOCKS4, or HTTP URL syntax.
- Parse the URL into Telethon's documented proxy dictionary. Require a host and
  valid explicit port, decode optional credentials, and never echo a secret URL
  when reporting invalid configuration.
- Keep direct connections unchanged when the variable is absent or empty.
- Add `python-socks[asyncio]`, and configure the existing local proxy in the ignored
  `.env`. Do not change the Windows proxy, Telegram account, or monitor rules.
- Preserve the existing local 1000-second timeout modification in `main.py`.

## Safety and verification

Use isolated subprocesses with dummy API credentials and a temporary session for
regression tests; never open the user's session or database during unit tests.
Retain database/session backups under the ignored `.venv/run-diagnostics` directory.
After restarting the real application, verify Telegram login, web/API responses,
and a real downloaded file with a completed task. Do not mistake Mock-mode results
or proxy TCP connectivity for a successful download.

## Additional startup failure reproduced during real verification

After Telegram login succeeded, synchronous monitor history catchup kept port
7979 closed while hundreds of downloads were enqueued. Run the existing
`monitor_service.start()` through the existing `run_async_task` helper so that
Flask starts while backfill runs. Keep authentication and task recovery unchanged.
An isolated startup regression test must reproduce the old blocking behavior and
verify both HTTP startup ordering and eventual background monitor execution.

## Verified runtime follow-ups

- Recover pending downloads only after successful Telegram initialization (or in
  Mock mode). Leave queued tasks untouched if real login fails. Startup regression
  tests cover connected, failed-login, Mock, and slow-backfill cases.
- Windows reserved TCP ports 7936..8035 on this machine, so binding 7979 failed
  with WinError 10013. Configure the existing PORT setting to 17979 locally; do
  not remove system port reservations or change the default for other deployments.
- Add cryptg to avoid the observed pure-Python crypto fallback. A local 256-KiB
  AES test measured about 0.25 MiB/s before and 283 MiB/s afterwards. This is an
  encryption benchmark, not a claim about network transfer speed.

## Acceptance evidence

- 11 unittest cases passed; compilation, pip check, and git diff --check passed.
- Authenticated home, tasks, and monitor APIs returned HTTP 200.
- A uniquely named real photo verification task completed at 100%; its file was
  93,070 bytes, exactly matching Telegram's declared size. Existing video tasks
  continued transferring data. No Mock download was used for acceptance.
