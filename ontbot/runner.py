"""Polling service that ties the ONT client, detector, state and notifier together."""

from __future__ import annotations

import logging
import os
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .client import LoginError, OntClient, OntError
from .config import Config
from .detector import (
    EVENT_POLL_FAILURE,
    EVENT_POLL_RECOVERED,
    DetectionResult,
    WifiClient,
    apply_snapshot,
    build_wifi_clients,
)
from .notifier import DeliveryResult, Notifier, format_event
from .state import StateStore

LOG = logging.getLogger("ontbot.runner")


def _now() -> datetime:
    return datetime.now().astimezone()


def _stamp(moment: datetime | None = None) -> str:
    return (moment or _now()).isoformat(timespec="seconds")


def retry_delay(config: Config, failures: int, login_failure: bool = False) -> int:
    """Delay before the next poll after ``failures`` consecutive failures.

    Login failures use the fixed ``LOGIN_RETRY_SECONDS`` cooldown right away
    so repeated bad credentials do not trip the ONT's admin login lockout.
    Other failures back off exponentially from the normal poll interval up to
    ``MAX_BACKOFF_SECONDS``.
    """
    if login_failure:
        return max(2, int(config.login_retry_seconds))
    exponent = min(max(int(failures), 1) - 1, 10)
    delay = int(config.poll_interval_seconds) * (2 ** exponent)
    return max(
        int(config.poll_interval_seconds),
        min(int(config.max_backoff_seconds), delay),
    )


def _safe_reason(exc: BaseException) -> str:
    """Short failure description safe to put in a notification."""
    if isinstance(exc, (LoginError, OntError)):
        return (str(exc) or type(exc).__name__)[:200]
    return f"{type(exc).__name__}: {str(exc)[:160]}"


class InstanceLock:
    """Best-effort cross-platform lock so two bot instances do not run at once."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._handle: Any = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    handle.close()
                    return False
            else:
                import fcntl

                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    handle.close()
                    return False
            self._handle = handle
            return True
        except BaseException:
            handle.close()
            raise

    def release(self) -> None:
        handle = self._handle
        self._handle = None
        if handle is None:
            return
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl

                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            handle.close()

    def __enter__(self) -> "InstanceLock":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.release()


@dataclass
class PollResult:
    polled_at: str
    clients: list[WifiClient]
    detection: DetectionResult
    delivered: list[DeliveryResult] = field(default_factory=list)
    pending_remaining: int = 0


class OntBotService:
    """One poll = fetch snapshot, update state, deliver pending notifications."""

    def __init__(
        self,
        config: Config,
        client: OntClient | None = None,
        notifier: Notifier | None = None,
        store: StateStore | None = None,
    ) -> None:
        self.config = config
        self.client = client or OntClient(
            host=config.host,
            port=config.port,
            scheme=config.scheme,
            username=config.username,
            password=config.password,
            language=config.language,
            timeout_seconds=config.timeout_seconds,
            ssl_verify=config.ssl_verify,
        )
        self.notifier = notifier or Notifier(config)
        self.store = store or StateStore(config.state_file)

    # ----------------------------------------------------------------- data
    def fetch_clients(self) -> tuple[list[WifiClient], bool, bool]:
        """Fetch both read-only endpoints and merge them into eligible clients."""
        devices, leases, dev_ok, dhcp_ok = self.client.fetch_client_snapshot()
        clients = build_wifi_clients(
            devices if dev_ok else None,
            leases if dhcp_ok else None,
            wifi_only=self.config.wifi_only,
        )
        return clients, dev_ok, dhcp_ok

    # ---------------------------------------------------------------- polls
    def poll_once(self) -> PollResult:
        """Run a single poll cycle and persist state/notifications."""
        now = _now()
        stamp = _stamp(now)
        clients, dev_ok, dhcp_ok = self.fetch_clients()
        state = self.store.load()
        detection = apply_snapshot(
            state,
            clients,
            now=now,
            alert_on_first_run=self.config.alert_on_first_run,
            notify_on_ip_change=self.config.notify_on_ip_change,
            online_only=self.config.online_only,
        )
        stats = state.setdefault("stats", {})
        stats["polls"] = int(stats.get("polls") or 0) + 1
        stats["last_poll_at"] = stamp
        stats["last_success_at"] = stamp
        stats["last_error"] = None
        state["updated_at"] = stamp

        # If an outage was previously notified, tell the operator that the bot
        # can poll again. Without a prior alert, recovery is silent.
        health = state.setdefault("health", {})
        was_alerted = bool(health.get("failure_alerted"))
        previous_failures = int(health.get("consecutive_failures") or 0)
        if was_alerted:
            state.setdefault("pending", []).append(
                {
                    "id": uuid.uuid4().hex,
                    "event_type": EVENT_POLL_RECOVERED,
                    "failures": previous_failures,
                    "failing_since": health.get("failing_since"),
                    "detected_at": stamp,
                    "attempts": 0,
                }
            )
            LOG.info(
                "ONT bot recovered after %d failed poll(s); recovery notification queued",
                previous_failures,
            )
        health["consecutive_failures"] = 0
        health["failing_since"] = None
        health["failure_alerted"] = False
        if was_alerted:
            health["alerted_at"] = None
            health["recovered_at"] = stamp

        if detection.first_run:
            if detection.seeded_macs:
                LOG.info(
                    "First run: seeded %d existing Wi-Fi DHCP client(s); no alerts sent "
                    "(set ALERT_ON_FIRST_RUN=true to alert for existing clients).",
                    len(detection.seeded_macs),
                )
            else:
                LOG.info(
                    "First run: initialised state from %d current Wi-Fi DHCP client(s).",
                    len(clients),
                )
        if not dev_ok or not dhcp_ok:
            LOG.warning(
                "Partial ONT data: device inventory %s, DHCP leases %s",
                "OK" if dev_ok else "FAILED",
                "OK" if dhcp_ok else "FAILED",
            )

        # Persist the newly detected devices/outbox before attempting delivery,
        # so a crash during notification cannot cause duplicate join alerts.
        self.store.save(state)
        delivered, remaining = self.flush_pending(state=state, now=now)
        return PollResult(
            polled_at=stamp,
            clients=clients,
            detection=detection,
            delivered=delivered,
            pending_remaining=remaining,
        )

    def flush_pending(
        self, state: dict[str, Any] | None = None, now: datetime | None = None
    ) -> tuple[list[DeliveryResult], int]:
        """Try to deliver queued notifications; keep failures for the next poll."""
        needs_load = state is None
        if state is None:
            state = self.store.load()
        pending: list[dict[str, Any]] = list(state.get("pending") or [])
        if not pending:
            return [], 0

        stamp = _stamp(now)
        delivered: list[DeliveryResult] = []
        remaining: list[dict[str, Any]] = []
        configured = list(self.notifier.channel_names)
        configured_set = set(configured)
        for event in pending:
            # Per-channel outbox: an event records which channels still need
            # delivery. Successful channels are never re-sent on retry, and
            # channels that have since been disabled are dropped silently.
            stored = event.get("pending_channels")
            if isinstance(stored, list):
                channels = [c for c in stored if c in configured_set]
            else:
                channels = list(configured)

            if not channels:
                self._mark_delivered(state, str(event.get("mac") or ""), stamp)
                continue

            title, body = format_event(event)
            report = self.notifier.notify(title, body, event, channels=channels)
            delivered.extend(report.results)
            succeeded = {r.channel for r in report.results if r.ok}
            still_pending = [c for c in channels if c not in succeeded]
            if not still_pending:
                self._mark_delivered(state, str(event.get("mac") or ""), stamp)
            else:
                event["pending_channels"] = still_pending
                event["attempts"] = int(event.get("attempts") or 0) + 1
                event["last_attempt_at"] = stamp
                remaining.append(event)
                LOG.warning(
                    "Notification %s (%s) still pending on channel(s) %s (attempt %d); "
                    "it will be retried on the next poll.",
                    event.get("mac") or event.get("id") or "unknown",
                    event.get("event_type") or "event",
                    ", ".join(still_pending),
                    event["attempts"],
                )

        state["pending"] = remaining
        state["updated_at"] = stamp
        self.store.save(state)
        return delivered, len(remaining)

    @staticmethod
    def _mark_delivered(state: dict[str, Any], mac: str, stamp: str) -> None:
        record = state.get("known", {}).get(mac)
        if isinstance(record, dict):
            record["notified"] = True
            record["last_notified_at"] = stamp

    # ---------------------------------------------------------------- errors
    def record_error(self, exc: BaseException) -> None:
        """Record a poll failure and queue a health alert when warranted.

        Login failures alert immediately (bad/expired credentials or a changed
        login page need operator attention and hammering the ONT risks an admin
        lockout). Other failures alert after ``FAILURE_ALERT_THRESHOLD``
        consecutive failures so a single transient timeout stays quiet. The
        alert is queued once per outage; recovery queues a matching notification.
        """
        try:
            state = self.store.load()
            now = _stamp()
            stats = state.setdefault("stats", {})
            stats["last_poll_at"] = now
            stats["last_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            health = state.setdefault("health", {})
            streak = int(health.get("consecutive_failures") or 0) + 1
            health["consecutive_failures"] = streak
            health["last_error_at"] = now
            health["last_error_type"] = type(exc).__name__
            if not health.get("failing_since"):
                health["failing_since"] = now

            is_login = isinstance(exc, LoginError)
            threshold = max(1, int(self.config.failure_alert_threshold))
            should_alert = is_login or streak >= threshold
            if should_alert and not health.get("failure_alerted"):
                category = "login" if is_login else "connection"
                reason = _safe_reason(exc)
                state.setdefault("pending", []).append(
                    {
                        "id": uuid.uuid4().hex,
                        "event_type": EVENT_POLL_FAILURE,
                        "category": category,
                        "reason": reason,
                        "failures": streak,
                        "detected_at": now,
                        "attempts": 0,
                    }
                )
                health["failure_alerted"] = True
                health["alerted_at"] = now
                LOG.warning(
                    "Queued ONT %s failure notification after %d failed poll(s): %s",
                    category,
                    streak,
                    reason,
                )
            state["updated_at"] = now
            self.store.save(state)
        except Exception as state_exc:  # noqa: BLE001
            LOG.warning("Could not persist poll error: %s", type(state_exc).__name__)

    def handle_poll_failure(self, exc: BaseException) -> None:
        """Record a poll failure and still retry previously queued alerts.

        Delivery of pending notifications must not depend on the ONT being
        reachable: an alert detected before the outage still gets retried on
        every failed poll (and any new health alert is delivered right away).
        """
        self.record_error(exc)
        try:
            self.flush_pending()
        except Exception as flush_exc:  # noqa: BLE001
            LOG.warning(
                "Could not flush pending notifications after poll failure: %s",
                type(flush_exc).__name__,
            )

    # ------------------------------------------------------------------ loop
    def run_forever(
        self,
        stop_event: threading.Event | None = None,
        max_polls: int | None = None,
    ) -> None:
        """Poll until ``stop_event`` is set (or ``max_polls`` attempts in tests)."""
        stop = stop_event or threading.Event()
        lock = InstanceLock(str(self.config.state_file) + ".lock")
        if not lock.acquire():
            raise RuntimeError(
                "Another ONT bot instance is already running "
                f"(lock file: {lock.path})"
            )
        LOG.info("ONT bot starting: %s", self.config.public_summary())
        attempts = 0
        failures = 0
        try:
            while not stop.is_set():
                login_failure = False
                try:
                    result = self.poll_once()
                    failures = 0
                    if result.detection.new_macs:
                        LOG.info(
                            "New Wi-Fi DHCP client(s): %s",
                            ", ".join(result.detection.new_macs),
                        )
                    if result.detection.ip_changed:
                        LOG.info(
                            "IP change(s): %s",
                            ", ".join(f"{m}: {old} -> {new}" for m, old, new in result.detection.ip_changed),
                        )
                    if result.pending_remaining:
                        LOG.warning(
                            "%d notification(s) still pending retry", result.pending_remaining
                        )
                except Exception as exc:  # noqa: BLE001 - keep polling on any failure
                    failures += 1
                    login_failure = isinstance(exc, LoginError)
                    LOG.error("Poll failed: %s: %s", type(exc).__name__, exc)
                    self.handle_poll_failure(exc)
                attempts += 1
                if max_polls is not None and attempts >= max_polls:
                    break
                if failures:
                    delay = retry_delay(self.config, failures, login_failure)
                    LOG.info(
                        "Next poll in %d second(s) after %d consecutive failure(s)",
                        delay,
                        failures,
                    )
                else:
                    delay = self.config.poll_interval_seconds
                if stop.wait(delay):
                    break
        finally:
            self.client.close()
            lock.release()
            LOG.info("ONT bot stopped")
