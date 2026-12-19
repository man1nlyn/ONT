"""Persistent state for the ONT Wi-Fi DHCP notifier.

The state file records every Wi-Fi DHCP client that has been seen so that a
device triggers a notification only once (unless it later obtains a new IP and
IP-change alerts are enabled), plus a small outbox of notifications that could
not be delivered yet.

Writes are atomic (temporary file + os.replace) so a crash or power loss cannot
leave a half-written JSON file.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

LOG = logging.getLogger("ontbot.state")

STATE_VERSION = 2


def new_state() -> dict[str, Any]:
    """Return a fresh, empty state document."""
    return {
        "version": STATE_VERSION,
        "initialized": False,
        "updated_at": None,
        "known": {},
        "pending": [],
        "stats": {
            "polls": 0,
            "last_poll_at": None,
            "last_success_at": None,
            "last_error": None,
        },
        "health": {
            "consecutive_failures": 0,
            "failing_since": None,
            "failure_alerted": False,
            "alerted_at": None,
            "last_error_at": None,
            "last_error_type": None,
            "recovered_at": None,
        },
    }


def _normalize_state(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("state root is not an object")
    try:
        incoming_version = int(data.get("version") or 1)
    except (TypeError, ValueError):
        incoming_version = 1

    state = new_state()
    state["version"] = STATE_VERSION
    state["initialized"] = bool(data.get("initialized", False))
    state["updated_at"] = data.get("updated_at")
    known = data.get("known")
    if isinstance(known, dict):
        state["known"] = {str(k): v for k, v in known.items() if isinstance(v, dict)}
    pending = data.get("pending")
    if isinstance(pending, list):
        state["pending"] = [e for e in pending if isinstance(e, dict)]
    stats = data.get("stats")
    if isinstance(stats, dict):
        state["stats"].update(stats)
    health = data.get("health")
    if isinstance(health, dict):
        state["health"].update(health)

    if incoming_version < STATE_VERSION:
        # v1 states only recorded online clients and had no per-channel outbox.
        # Re-baseline once (initialized=False): the next poll silently seeds any
        # cached offline Wi-Fi leases that v1 skipped, preventing a burst of
        # false "new client" alerts under the lease-first join policy.
        state["initialized"] = False
        LOG.info(
            "Migrated state from version %d to %d; baseline will be refreshed on the next poll",
            incoming_version,
            STATE_VERSION,
        )
    return state


class StateStore:
    """Load/save the bot state JSON file."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def load(self) -> dict[str, Any]:
        """Load state, returning a fresh state if the file does not exist.

        A corrupt state file is preserved as ``<name>.corrupt-<timestamp>`` and
        a fresh state is returned so the bot can keep running.
        """
        if not self.path.exists():
            return new_state()
        try:
            raw = self.path.read_text(encoding="utf-8")
            if not raw.strip():
                return new_state()
            return _normalize_state(json.loads(raw))
        except (OSError, ValueError) as exc:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = self.path.with_name(f"{self.path.name}.corrupt-{stamp}")
            try:
                os.replace(self.path, backup)
                LOG.warning("Corrupt state file moved to %s (%s)", backup.name, type(exc).__name__)
            except OSError:
                LOG.warning("Corrupt state file could not be backed up (%s)", type(exc).__name__)
            return new_state()

    def save(self, state: dict[str, Any]) -> None:
        """Atomically write state to disk."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.", suffix=".tmp", dir=str(self.path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(payload)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
