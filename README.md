# ONT Wi-Fi DHCP Notifier Bot

A small, dependency-free Python bot that watches a Huawei EG8141A5 ONT web UI
and sends a notification when a **new Wi-Fi client obtains a DHCP lease**.

It uses only read-only data endpoints from the catalog in
[`ont_api_endpoints.md`](ont_api_endpoints.md). No router configuration or
state-changing endpoint is ever called; the only `POST` is the normal web UI
login.

## How it works

```text
       +---------------------------+
       |  ONT web UI (read-only)   |
       |  login -> GET two data    |
       |  endpoints every N sec    |
       +-------------+-------------+
                     |  JS-like device + DHCP lease lists
                     v
       +---------------------------+
       |  parsers + detector       |  merge by MAC, require:
       |  (ontbot/parsers.py,      |   DHCP + IP + Wi-Fi + Online
       |   ontbot/detector.py)     |
       +-------------+-------------+
                     |  new MAC? IP changed?
                     v
       +---------------------------+
       |  state (JSON, atomic)     |  known devices + per-channel outbox
       +-------------+-------------+
                     |  pending events
                     v
       +---------------------------+
       |  notifier                 |  console/log, Windows toast,
       |                           |  Telegram, Discord, ntfy, webhook
       +---------------------------+
```

### Data sources

| Endpoint | Method | Purpose |
|---|---|---|
| `/` then `POST /login.cgi` | GET, POST | Log in like the browser (`GetRandCnt()` token, base64 password, `x.X_HW_Token`) and receive the `Cookie=sid=...` session cookie. |
| `/html/bbsp/common/GetLanUserDevInfo.asp` | GET | Client inventory: IP, MAC, Wi-Fi port (`SSID0`/`SSID1`), DHCP/Static, vendor class, `Online`/`Offline`, `WIFI`/`ETH`. |
| `/html/bbsp/common/GetLanUserDhcpInfo.asp` | GET | DHCP leases: hostname, IP, MAC, remaining lease, vendor/OS class, interface (`802.11`/`Ethernet`), address source (`DHCP`/`Static`). |

Only authenticated `GET` requests are sent to these data endpoints. If the
session expires the client logs in again and retries once automatically.

### Detection rules

A client is a Wi-Fi DHCP candidate when both of the following hold:

1. It holds a **DHCP** address (`IpType=DHCP` / `AddressSource=DHCP`) with a
   valid IP.
2. It is on **Wi-Fi**: the lease reports an `802.11` interface or the device
   inventory reports `PortType=WIFI` / port `SSID*` (disable with `WIFI_ONLY=false`).

Online status is tracked as metadata, not a gate for join alerts:

- **First run** records every observed candidate silently as "known", including
  cached offline leases from the router's DHCP table. With
  `ALERT_ON_FIRST_RUN=true`, existing clients alert instead; if `ONLINE_ONLY=true`
  (default) only currently-`Online` clients alert and cached offline leases are
  still seeded silently.
- After the first run, any MAC address not previously recorded triggers a
  **`wifi_dhcp_join`** alert — **even if the client is already Offline or the
  device inventory has not listed it yet**. An unknown MAC in the DHCP lease
  table is proof that the client acquired a lease; this closes the race where
  the lease appears before the device inventory and the case where a guest
  connects and disconnects between polls.
- Each MAC alerts once. To alert for a device again, remove its entry from
  `state/ont_bot_state.json` (or delete the state file to start over).
- For **known clients**, `ONLINE_ONLY=true` means only `Online` observations
  refresh `last_seen` and the stored IP. A cached offline lease cannot overwrite
  the known IP. When the client comes back online with a different IP,
  `NOTIFY_ON_IP_CHANGE=true` triggers `wifi_dhcp_ip_change`. With
  `ONLINE_ONLY=false`, offline observations also update the IP and can trigger
  IP-change alerts.
- If the DHCP endpoint or device endpoint fails temporarily, the bot keeps
  working from the other endpoint where possible; if both fail it logs the error
  and retries on the next poll.
- Pending alerts are saved in the state file **before** delivery and tracked
  **per channel**. If console succeeds but Telegram fails, the event stays
  pending with only `telegram` left and only that channel is retried on later
  polls; channels disabled later are dropped from the outbox. An event completes
  when all targeted channels succeed (or no targeted channel remains enabled).
- **Upgrading from state v1:** v2 stores per-channel outbox data and seeds
  cached offline leases. A v1 state file is migrated automatically and
  re-baselines on the next poll (existing known clients are kept), so stale
  offline leases do not produce a burst of false "new client" alerts.

Example notification:

```text
New Wi-Fi client got a DHCP lease

Hostname: Pixel 8
IP address: 192.168.100.50
MAC address: aa:bb:cc:dd:ee:01
Wi-Fi: SSID1
Vendor/OS class: android-dhcp-15
DHCP lease remaining: 15h 24m
Detected: 2026-12-19T16:30:00+08:00
```

## When the bot cannot log in or reach the ONT

The bot never assumes the router is always reachable. Failure handling:

| Scenario | Detection | Behaviour |
|---|---|---|
| Wrong/rejected credentials (password changed, account locked) | `POST /login.cgi` returns no `sid=` cookie (`LoginRejected`) | **One** login attempt per poll (the second data endpoint never retries the login), immediate health alert, then retries every `LOGIN_RETRY_SECONDS` (default 300s) to avoid tripping the ONT's admin lockout. |
| Unexpected login page / redirect / firmware change | `GET /` non-200 or missing `GetRandCnt()` token (`LoginPageError`) | Same as above: one attempt per poll, immediate alert, fixed login cooldown. |
| Router unreachable / timeout / connection reset | Transport `OntError` | Existing state is untouched, health streak increments; exponential backoff from `POLL_INTERVAL_SECONDS` up to `MAX_BACKOFF_SECONDS`; alert after `FAILURE_ALERT_THRESHOLD` consecutive failures (default 3). |
| One data endpoint fails or returns an unexpected page | Parse/page validation error on that endpoint | The other endpoint is still used; if both fail it is treated as a failed poll. Unexpected HTTP 200 pages are **not** mistaken for “zero clients”. |
| Recovery | Any subsequent successful poll | Failure streak resets; if an outage alert was sent, a single **“ONT bot recovered”** notification is delivered. |

Health alerts go through the same notification channels and per-channel outbox,
so a login failure can trigger a Windows toast/Telegram alert even though the
router is unreachable. Pending notifications from before the outage are also
retried on every failed poll, not only after the router comes back. Nothing is
lost: known clients stay in state, and a new-client lease observed after
recovery is still detected as new.

Inspect health without contacting the router:

```powershell
python -m ontbot status   # shows consecutive_failures, failing_since, failure_alerted, recovered_at, last_error
```

`python -m ontbot once` records a failed poll in state the same way and returns
exit code `1`. `python -m ontbot once --dry-run` does not modify state.

## Project layout

```text
ontbot/
  __main__.py     CLI: run, once [--dry-run], test-notify, status
  client.py       Read-only ONT HTTP client (single-attempt login, session retry, error types)
  config.py       .env + environment configuration loader
  detector.py     Merge device/DHCP records, filter Wi-Fi DHCP clients, detect changes
  notifier.py     Message formatting + console/Windows/Telegram/Discord/ntfy/webhook channels
  parsers.py      Safe parser for the ONT's JavaScript-like data output + payload validation
  runner.py       Poll loop, backoff, health alerts/recovery, outbox retry, instance lock
  state.py        Atomic JSON state store with corrupt-file quarantine
scripts/
  install_task.ps1    Register a Windows Task Scheduler job at logon
  uninstall_task.ps1  Remove the scheduled task
  run_bot.cmd         Run in the foreground
tests/            Unit tests (70 tests, stdlib unittest, no network)
.env.example      Example configuration (copy to .env)
```

## Quick start (Windows)

Requirements: Python 3.11+ (tested on 3.11.9), no third-party packages.

```powershell
cd D:\VS_PROJECT\ONT

# 1. Configure .env (already present on this PC; elsewhere copy .env.example)
#    Set ONT_USERNAME / ONT_PASSWORD, and at least one notification channel.

# 2. Check read-only detection without changing state or notifying
python -m ontbot once --dry-run

# 3. Seed existing clients once (silent first run)
python -m ontbot once

# 4. Verify notifications arrive
python -m ontbot test-notify

# 5. Run continuously (Ctrl+C to stop)
python -m ontbot run
```

Or simply double-click / run `scripts\run_bot.cmd`.

### Run automatically at logon

```powershell
.\scripts\install_task.ps1
Start-ScheduledTask -TaskName "ONT Wi-Fi DHCP Bot"
Get-ScheduledTask -TaskName "ONT Wi-Fi DHCP Bot" | Get-ScheduledTaskInfo
```

The task runs `pythonw.exe -m ontbot run` at logon in the current user's
session (so Windows toast notifications are visible), with the repository root
as its working directory. Remove it with `.\scripts\uninstall_task.ps1`.

## Notification channels

Configure any combination in `.env`. `CONSOLE_NOTIFY=true` logs alerts and
keeps them in `state/ont_bot.log`; it is on by default. At least one channel
must be enabled.

| Channel | Variables | Notes |
|---|---|---|
| Console / log | `CONSOLE_NOTIFY=true` | Writes to `state/ont_bot.log` and stderr; works under `pythonw` via the log file. |
| Windows toast | `WINDOWS_TOAST=true` | Balloon notification via PowerShell; no account needed; shows for interactive logon sessions. |
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, optional `TELEGRAM_API_BASE` | Create a bot with `@BotFather`; get your chat id (e.g. `@userinfobot`) and send the bot a message first. |
| Discord | `DISCORD_WEBHOOK_URL` | Server Settings -> Integrations -> Webhooks -> New Webhook. |
| ntfy | `NTFY_TOPIC`, optional `NTFY_URL` (default `https://ntfy.sh`), optional `NTFY_TOKEN` | Subscribe to a secret topic in the ntfy app or self-host. |
| Generic webhook | `WEBHOOK_URL`, optional `WEBHOOK_SECRET` | POSTs JSON `{"event": {...}, "title": ..., "message": ..., "text": ..., "sent_at": ...}`; secret is sent as `X-ONTBot-Secret`. |

`NOTIFY_TIMEOUT_SECONDS` (default `10`) controls the HTTP timeout per channel.
Home Assistant webhook automations and similar services can consume the generic
webhook payload.

## Configuration reference

`.env` is read from the repository root (or `--env-file <path>`). Process
environment variables override `.env` values. Relative paths are resolved
against the `.env` directory.

| Variable | Default | Description |
|---|---|---|
| `ONT_HOST` | `192.168.100.1` | ONT address. |
| `ONT_PORT` | `80` | ONT web port. |
| `ONT_SCHEME` | `http` | `http` or `https`. |
| `ONT_USERNAME` | (required) | Web UI username. |
| `ONT_PASSWORD` | (required) | Web UI password. |
| `ONT_LANGUAGE` | `english` | Language identifier used in the login cookie. |
| `ONT_TIMEOUT_SECONDS` | `20` | Router HTTP timeout. |
| `ONT_SSL_VERIFY` | `true` | Verify TLS certificates when `ONT_SCHEME=https`. |
| `POLL_INTERVAL_SECONDS` | `20` | Polling interval (minimum 2). |
| `LOGIN_RETRY_SECONDS` | `300` | Cooldown after a login failure (`LoginError`); one login attempt per poll, so failed credentials do not hammer the ONT admin login (minimum 2). |
| `MAX_BACKOFF_SECONDS` | `300` | Cap for exponential retry backoff after network/poll failures (must be >= `POLL_INTERVAL_SECONDS`). |
| `FAILURE_ALERT_THRESHOLD` | `3` | Consecutive non-login poll failures before a health notification is queued (minimum 1). Login failures alert on the first failure. |
| `STATE_FILE` | `state/ont_bot_state.json` | Known devices, pending alerts, stats, health. |
| `LOG_FILE` | `state/ont_bot.log` | Rotating log (1 MB x 3); empty disables the file. |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`. |
| `WIFI_ONLY` | `true` | Only Wi-Fi clients are eligible. |
| `ONLINE_ONLY` | `true` | First-run alerts and known-client IP tracking only use clients marked `Online`; new-MAC join alerts still fire from lease evidence even if the client is offline or not yet in the device list. Set `false` to also track IP changes from cached offline leases. |
| `ALERT_ON_FIRST_RUN` | `false` | Alert for existing clients on the first run instead of seeding silently (with `ONLINE_ONLY=true`, only currently-online clients alert). |
| `NOTIFY_ON_IP_CHANGE` | `false` | Alert when a known client is seen online with a different IP. |
| `CONSOLE_NOTIFY` | `true` | Log alerts to file/stderr. |
| `WINDOWS_TOAST` | `false` | Show Windows balloon notifications. |
| `NOTIFY_TIMEOUT_SECONDS` | `10` | Timeout for HTTP notification channels. |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | empty | Enable Telegram when both are set. |
| `TELEGRAM_API_BASE` | `https://api.telegram.org` | Override for a local Bot API server. |
| `DISCORD_WEBHOOK_URL` | empty | Enable Discord webhook. |
| `NTFY_URL`, `NTFY_TOPIC`, `NTFY_TOKEN` | `https://ntfy.sh`, empty, empty | Enable ntfy when topic is set. |
| `WEBHOOK_URL`, `WEBHOOK_SECRET` | empty | Enable generic JSON webhook. |

## CLI

```text
python -m ontbot [--env-file PATH] run
python -m ontbot [--env-file PATH] once [--dry-run]
python -m ontbot [--env-file PATH] test-notify
python -m ontbot [--env-file PATH] status
```

- `run` — continuous polling loop; holds a lock file so two copies cannot run
  at once; logs errors and keeps polling.
- `once` — single poll, saves state and sends alerts. Holds the same
  single-instance lock as `run` (fails if the service is already running; use
  `once --dry-run` or `status` for diagnostics). Exit code `1` if a notification
  is still pending after retries.
- `once --dry-run` — logs in, fetches data, shows eligible clients and how each
  would be classified (`KNOWN`, `NEW (would seed)`, `NEW (would alert)`) without
  writing state or notifying.
- `test-notify` — sends a test message through every configured channel and
  prints each result.
- `status` — shows non-secret configuration, poll stats, known clients, and
  pending alerts; does not contact the router.

## Tests

```powershell
python -m unittest discover -s tests -t . -v
```

The tests cover parsing (including JS escapes, hostile hostnames, empty valid
payloads and unexpected pages), login failure classification and single-attempt
login (wrong credentials, missing token, HTTP error, transport error, expired
session re-auth, failed mid-poll re-auth), client filtering, first-run seeding
(online and offline), join alerts for offline and lease-only clients,
known-client IP changes while online/offline, state persistence, v1→v2
migration and corrupt-file recovery, configuration validation, every
notification payload format, per-channel failure/retry behavior, health
alerts/recovery, failure backoff, pending-outbox delivery during router
outages, and the instance lock.

## Security notes

- `.env` and `state/` are git-ignored. They contain router credentials, device
  MAC/IP/hostname data, and alert history; never commit or share them.
- The bot never calls reboot/reset/config/logout endpoints; it only logs in and
  reads the two data endpoints.
- Notification text includes the client's hostname (sanitized to a single
  line), IP, MAC, Wi-Fi port, vendor class, and lease time. Send it only to
  private channels.
- Logs and error records redact webhook URLs/tokens; only the channel name and
  HTTP status or error type are written.
