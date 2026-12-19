"""Notification formatting and delivery channels.

Supported channels (all optional, configured through .env):
  * console       - log/file alert (always available; on by default)
  * windows_toast - Windows balloon/toast notification via PowerShell
  * telegram      - Telegram Bot API sendMessage
  * discord       - Discord webhook
  * ntfy          - ntfy.sh or self-hosted ntfy topic
  * webhook       - generic JSON webhook (with optional shared secret header)

Only the Python standard library is used. Error messages returned to logs never
include webhook URLs or bot tokens.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from .config import Config
from .detector import (
    EVENT_IP_CHANGE,
    EVENT_JOIN,
    EVENT_POLL_FAILURE,
    EVENT_POLL_RECOVERED,
    EVENT_TEST,
    STATUS_ONLINE,
)

LOG = logging.getLogger("ontbot.notifier")

Sender = Callable[[str, str, dict[str, Any]], None]


class DeliveryError(RuntimeError):
    """A channel-level failure whose message is safe to show in logs."""


# --------------------------------------------------------------------- format
def _clean(value: Any, default: str = "", limit: int = 120) -> str:
    """Make untrusted device data single-line and bounded for notifications."""
    if value is None:
        return default
    text = "".join(
        ch if (ch.isprintable() and ch not in "\r\n\t") else " " for ch in str(value)
    )
    text = " ".join(text.split()).strip()
    if not text:
        return default
    return text[:limit]


def format_duration(seconds: int | None) -> str:
    """Format a lease duration in seconds as e.g. '15h 24m'."""
    if seconds is None or seconds < 0:
        return ""
    days, rem = divmod(int(seconds), 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes or not parts:
        parts.append(f"{minutes}m")
    return " ".join(parts)


def _wifi_label(event: dict[str, Any]) -> str:
    ssid = _clean(event.get("ssid"), limit=32)
    port = _clean(event.get("port"), limit=32)
    port_type = _clean(event.get("port_type"), limit=16)
    if ssid and port and ssid != port:
        return f"{ssid} ({port})"
    if ssid:
        return ssid
    if port:
        return port
    if port_type:
        return port_type
    return "Wi-Fi"


def format_event(event: dict[str, Any]) -> tuple[str, str]:
    """Return ``(title, body)`` plain-text notification for an event dict."""
    event_type = str(event.get("event_type") or EVENT_JOIN)

    if event_type == EVENT_TEST:
        title = "ONT bot test notification"
        body = _clean(event.get("message"), "Notifications are configured correctly.", limit=500)
        return title, body

    if event_type == EVENT_POLL_FAILURE:
        category = str(event.get("category") or "connection")
        if category == "login":
            title = "ONT bot cannot log in to the router"
        else:
            title = "ONT bot cannot reach the router"
        lines = [f"Reason: {_clean(event.get('reason'), 'unknown error', 240)}"]
        failures = _clean(event.get("failures"), "", 20)
        if failures:
            lines.append(f"Consecutive failed polls: {failures}")
        detected_at = _clean(event.get("detected_at"), limit=40)
        if detected_at:
            lines.append(f"Detected: {detected_at}")
        lines.append("The bot keeps retrying in the background and will notify when it recovers.")
        return title, "\n".join(lines)

    if event_type == EVENT_POLL_RECOVERED:
        title = "ONT bot recovered"
        lines = ["The ONT bot can log in and poll the router again."]
        failures = _clean(event.get("failures"), "", 20)
        if failures:
            lines.append(f"Consecutive failed polls before recovery: {failures}")
        failing_since = _clean(event.get("failing_since"), "", 40)
        if failing_since:
            lines.append(f"Failing since: {failing_since}")
        detected_at = _clean(event.get("detected_at"), limit=40)
        if detected_at:
            lines.append(f"Recovered at: {detected_at}")
        return title, "\n".join(lines)

    if event_type == EVENT_IP_CHANGE:
        title = "Wi-Fi client IP address changed"
    else:
        title = "New Wi-Fi client got a DHCP lease"

    lines = [
        f"Hostname: {_clean(event.get('hostname'), '(unknown)', 80)}",
        f"IP address: {_clean(event.get('ip'), 'unknown', 64)}",
    ]
    if event_type == EVENT_IP_CHANGE and event.get("previous_ip"):
        lines.append(f"Previous IP: {_clean(event.get('previous_ip'), '', 64)}")
    lines.extend(
        [
            f"MAC address: {_clean(event.get('mac'), 'unknown', 32)}",
            f"Wi-Fi: {_wifi_label(event)}",
        ]
    )
    vendor = _clean(event.get("vendor"), limit=80)
    if vendor:
        lines.append(f"Vendor/OS class: {vendor}")
    lease = format_duration(event.get("lease_remaining_seconds"))
    if lease:
        lines.append(f"DHCP lease remaining: {lease}")
    detected_at = _clean(event.get("detected_at"), limit=40)
    if detected_at:
        lines.append(f"Detected: {detected_at}")
    return title, "\n".join(lines)


# -------------------------------------------------------------------- results
@dataclass(frozen=True)
class DeliveryResult:
    channel: str
    ok: bool
    error: str = ""


@dataclass
class DeliveryReport:
    results: list[DeliveryResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True if at least one channel delivered the notification."""
        return any(r.ok for r in self.results)

    @property
    def failed(self) -> list[DeliveryResult]:
        return [r for r in self.results if not r.ok]


def _describe_error(exc: BaseException) -> str:
    """Return a short, secret-free description of a delivery failure."""
    if isinstance(exc, DeliveryError):
        return str(exc)[:120] or "delivery failed"
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
            return "network timeout"
        return f"network error ({type(reason).__name__})"
    if isinstance(exc, TimeoutError):
        return "timeout"
    return type(exc).__name__


def _http_post(url: str, payload: bytes, headers: dict[str, str], timeout: float) -> int:
    request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        response.read()
        return int(response.status)


# ------------------------------------------------------------------- channels
class Notifier:
    """Fan out notifications to every configured channel."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self._timeout = float(config.notify_timeout_seconds)
        self._senders: list[tuple[str, Sender]] = []
        self._build_senders()

    @property
    def channel_names(self) -> list[str]:
        return [name for name, _ in self._senders]

    def _build_senders(self) -> None:
        cfg = self.config
        if cfg.console_notify:
            self._senders.append(("console", self._send_console))
        if cfg.windows_toast:
            self._senders.append(("windows_toast", self._send_windows_toast))
        if cfg.telegram_bot_token and cfg.telegram_chat_id:
            self._senders.append(("telegram", self._send_telegram))
        if cfg.discord_webhook_url:
            self._senders.append(("discord", self._send_discord))
        if cfg.ntfy_topic:
            self._senders.append(("ntfy", self._send_ntfy))
        if cfg.webhook_url:
            self._senders.append(("webhook", self._send_webhook))

    def notify(
        self,
        title: str,
        body: str,
        event: dict[str, Any],
        channels: Iterable[str] | None = None,
    ) -> DeliveryReport:
        """Deliver to all configured channels, or only the named subset.

        Restricting ``channels`` lets the outbox retry only the channels that
        failed for an earlier event without re-sending it to channels that
        already succeeded.
        """
        report = DeliveryReport()
        selected = None if channels is None else set(channels)
        for name, sender in self._senders:
            if selected is not None and name not in selected:
                continue
            try:
                sender(title, body, event)
                report.results.append(DeliveryResult(name, True))
                LOG.debug("Notification delivered via %s", name)
            except Exception as exc:  # noqa: BLE001 - one channel must not block others
                detail = _describe_error(exc)
                report.results.append(DeliveryResult(name, False, detail))
                LOG.warning("Notification via %s failed: %s", name, detail)
        return report

    def send_test(self) -> DeliveryReport:
        event = {"event_type": EVENT_TEST, "message": "ONT bot test notification — channels are working."}
        title, body = format_event(event)
        return self.notify(title, body, event)

    # -- console --------------------------------------------------------
    def _send_console(self, title: str, body: str, event: dict[str, Any]) -> None:
        LOG.info("NOTIFICATION | %s | %s", title, body.replace("\n", " | "))

    # -- telegram -------------------------------------------------------
    def _send_telegram(self, title: str, body: str, event: dict[str, Any]) -> None:
        cfg = self.config
        base = cfg.telegram_api_base.rstrip("/")
        url = f"{base}/bot{cfg.telegram_bot_token}/sendMessage"
        text = f"{title}\n\n{body}"
        payload = json.dumps(
            {
                "chat_id": cfg.telegram_chat_id,
                "text": text[:4096],
                "disable_web_page_preview": True,
            }
        ).encode("utf-8")
        status = _http_post(url, payload, {"Content-Type": "application/json"}, self._timeout)
        if status < 200 or status >= 300:
            raise DeliveryError(f"HTTP {status}")

    # -- discord --------------------------------------------------------
    def _send_discord(self, title: str, body: str, event: dict[str, Any]) -> None:
        cfg = self.config
        payload = json.dumps(
            {
                "username": "ONT Bot",
                "content": f"**{title}**\n{body}"[:2000],
                "allowed_mentions": {"parse": []},
            }
        ).encode("utf-8")
        status = _http_post(
            cfg.discord_webhook_url, payload, {"Content-Type": "application/json"}, self._timeout
        )
        if status < 200 or status >= 300:
            raise DeliveryError(f"HTTP {status}")

    # -- ntfy -----------------------------------------------------------
    def _send_ntfy(self, title: str, body: str, event: dict[str, Any]) -> None:
        cfg = self.config
        url = cfg.ntfy_url.rstrip("/")
        payload = json.dumps(
            {
                "topic": cfg.ntfy_topic,
                "title": title,
                "message": body,
                "tags": ["wifi", "rotating_light"],
            }
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if cfg.ntfy_token:
            headers["Authorization"] = f"Bearer {cfg.ntfy_token}"
        status = _http_post(url, payload, headers, self._timeout)
        if status < 200 or status >= 300:
            raise DeliveryError(f"HTTP {status}")

    # -- generic webhook ------------------------------------------------
    def _send_webhook(self, title: str, body: str, event: dict[str, Any]) -> None:
        cfg = self.config
        payload = json.dumps(
            {
                "event": event,
                "title": title,
                "message": body,
                "text": f"{title}\n{body}",
                "sent_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            },
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {"Content-Type": "application/json", "User-Agent": "ONTBot/1.0"}
        if cfg.webhook_secret:
            headers["X-ONTBot-Secret"] = cfg.webhook_secret
        status = _http_post(cfg.webhook_url, payload, headers, self._timeout)
        if status < 200 or status >= 300:
            raise DeliveryError(f"HTTP {status}")

    # -- windows toast --------------------------------------------------
    def _send_windows_toast(self, title: str, body: str, event: dict[str, Any]) -> None:
        if os.name != "nt":
            raise DeliveryError("Windows toast is only available on Windows")
        powershell = shutil.which("powershell.exe") or shutil.which("powershell")
        if not powershell:
            raise DeliveryError("powershell.exe not found")

        # The title/body are passed through environment variables, never
        # interpolated into the script, so untrusted hostnames cannot inject code.
        script = (
            "$ErrorActionPreference = 'Stop'; "
            "Add-Type -AssemblyName System.Windows.Forms; "
            "Add-Type -AssemblyName System.Drawing; "
            "$n = New-Object System.Windows.Forms.NotifyIcon; "
            "$n.Icon = [System.Drawing.SystemIcons]::Information; "
            "$n.BalloonTipTitle = $env:ONTBOT_TOAST_TITLE; "
            "$n.BalloonTipText = $env:ONTBOT_TOAST_BODY; "
            "$n.Visible = $true; "
            "$n.ShowBalloonTip(10000); "
            "Start-Sleep -Milliseconds 5500; "
            "$n.Dispose()"
        )
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        env = os.environ.copy()
        env["ONTBOT_TOAST_TITLE"] = title[:120]
        env["ONTBOT_TOAST_BODY"] = body[:900]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        completed = subprocess.run(
            [
                powershell,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-EncodedCommand",
                encoded,
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            creationflags=creationflags,
            check=False,
        )
        if completed.returncode != 0:
            raise DeliveryError(f"PowerShell exited with code {completed.returncode}")
