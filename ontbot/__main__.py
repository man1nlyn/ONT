"""Command-line entry point: ``python -m ontbot <command>``."""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import signal
import sys
import threading
from datetime import datetime
from typing import Any

from .client import OntClient, OntError
from .config import Config, ConfigError, load_config
from .detector import WifiClient
from .notifier import Notifier, format_duration
from .runner import InstanceLock, OntBotService
from .state import StateStore

LOG = logging.getLogger("ontbot")


def setup_logging(config: Config) -> None:
    logger = logging.getLogger("ontbot")
    level = getattr(logging, str(config.log_level).upper(), logging.INFO)
    logger.setLevel(level)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    if config.log_file:
        try:
            config.log_file.parent.mkdir(parents=True, exist_ok=True)
            file_handler = logging.handlers.RotatingFileHandler(
                config.log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
            )
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
        except OSError as exc:
            print(f"Warning: could not open log file ({exc})", file=sys.stderr)
    if sys.stderr is not None:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)


def _print_table(headers: list[str], rows: list[list[str]]) -> None:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)).rstrip()
    print(line)
    print("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in rows:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip())


def _client_rows(clients: list[WifiClient], status_for: Any) -> list[list[str]]:
    rows = []
    for c in clients:
        rows.append(
            [
                status_for(c),
                c.ip,
                c.mac,
                c.display_name,
                c.ssid or "-",
                c.vendor or "-",
                format_duration(c.lease_remaining_seconds) or "-",
            ]
        )
    return rows


def _print_deliveries(delivered: list[Any]) -> None:
    for item in delivered:
        if item.ok:
            print(f"  delivered via {item.channel}")
        else:
            print(f"  FAILED via {item.channel}: {item.error}")


# ----------------------------------------------------------------- commands
def cmd_run(config: Config) -> int:
    service = OntBotService(config)
    stop = threading.Event()

    def _stop(signum: int, frame: Any) -> None:  # noqa: ARG001
        LOG.info("Received signal %s; stopping...", signum)
        stop.set()

    for name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, _stop)
            except (ValueError, OSError):
                pass
    try:
        service.run_forever(stop_event=stop)
    except RuntimeError as exc:
        LOG.error("%s", exc)
        return 1
    return 0


def cmd_once(config: Config, dry_run: bool) -> int:
    if dry_run:
        service = OntBotService(config)
        store = service.store
        try:
            clients, dev_ok, dhcp_ok = service.fetch_clients()
        except (OntError, OSError) as exc:
            print(f"ONT request failed: {exc}", file=sys.stderr)
            return 1
        finally:
            service.client.close()
        state = store.load()
        known: dict[str, Any] = state.get("known", {})
        first_run = not state.get("initialized", False)
        print("Dry run: no state changes and no notifications will be sent.")
        print(
            "ONT endpoints: device inventory "
            + ("OK" if dev_ok else "FAILED")
            + ", DHCP leases "
            + ("OK" if dhcp_ok else "FAILED")
        )
        print(f"State initialized: {not first_run}; known devices: {len(known)}; pending notifications: {len(state.get('pending', []))}")

        def _status(c: WifiClient) -> str:
            if c.mac in known:
                return "KNOWN"
            if first_run:
                if not config.alert_on_first_run:
                    return "NEW (would seed)"
                if config.online_only and not c.is_online:
                    return "NEW (would seed offline)"
            return "NEW (would alert)"

        rows = _client_rows(clients, _status)
        print(f"Eligible Wi-Fi DHCP clients: {len(clients)}")
        if rows:
            _print_table(["Status", "IP", "MAC", "Hostname", "Wi-Fi", "Vendor/OS class", "Lease left"], rows)
        else:
            print("  (none)")
        return 0

    lock = InstanceLock(str(config.state_file) + ".lock")
    if not lock.acquire():
        print(
            "Another ONT bot instance is already running (lock file "
            f"{lock.path}). Use 'status' or 'once --dry-run' for diagnostics.",
            file=sys.stderr,
        )
        return 1
    service = OntBotService(config)
    try:
        result = service.poll_once()
    except (OntError, OSError) as exc:
        # Record health/stats and notify if this is a login/credential failure
        # (or a configured failure threshold is reached); also retry any
        # notification that was already pending before the router failed.
        service.handle_poll_failure(exc)
        print(f"ONT request failed: {exc}", file=sys.stderr)
        return 1
    finally:
        service.client.close()
        lock.release()
    det = result.detection
    print(
        f"Poll complete: {len(result.clients)} eligible Wi-Fi DHCP client(s); "
        f"first_run={det.first_run}; seeded={len(det.seeded_macs)}; "
        f"new={len(det.new_macs)}; ip_changed={len(det.ip_changed)}; "
        f"pending={result.pending_remaining}"
    )
    if det.new_macs:
        rows = []
        for c in result.clients:
            if c.mac in det.new_macs:
                rows.append([c.mac, c.ip, c.display_name, c.ssid or "-", c.vendor or "-"])
        _print_table(["New MAC", "IP", "Hostname", "Wi-Fi", "Vendor/OS class"], rows)
    _print_deliveries(result.delivered)
    return 0 if result.pending_remaining == 0 else 1


def cmd_test_notify(config: Config) -> int:
    notifier = Notifier(config)
    print(f"Configured channels: {', '.join(notifier.channel_names) or '(none)'}")
    report = notifier.send_test()
    _print_deliveries(report.results)
    print("Result:", "OK (at least one channel delivered)" if report.ok else "FAILED (no channel delivered)")
    return 0 if report.ok else 1


def cmd_status(config: Config) -> int:
    summary = config.public_summary()
    print("Configuration")
    for key, value in summary.items():
        print(f"  {key}: {value}")
    state = StateStore(config.state_file).load()
    stats = state.get("stats", {})
    health = state.get("health", {}) or {}
    print("\nState")
    print(f"  file: {config.state_file}")
    print(f"  initialized: {state.get('initialized')}")
    print(f"  polls: {stats.get('polls', 0)}")
    print(f"  last_poll_at: {stats.get('last_poll_at')}")
    print(f"  last_success_at: {stats.get('last_success_at')}")
    print(f"  last_error: {stats.get('last_error')}")
    print(f"  consecutive_failures: {health.get('consecutive_failures', 0)}")
    print(f"  failing_since: {health.get('failing_since')}")
    print(f"  failure_alerted: {health.get('failure_alerted', False)}")
    print(f"  recovered_at: {health.get('recovered_at')}")
    print(f"  known devices: {len(state.get('known', {}))}")
    print(f"  pending notifications: {len(state.get('pending', []))}")
    known = sorted(
        state.get("known", {}).values(),
        key=lambda r: str(r.get("first_seen") or ""),
        reverse=True,
    )
    if known:
        rows = []
        for r in known:
            rows.append(
                [
                    str(r.get("first_seen") or "-"),
                    str(r.get("last_seen") or "-"),
                    str(r.get("mac") or "-"),
                    str(r.get("ip") or "-"),
                    str(r.get("hostname") or "(unknown)"),
                    str(r.get("ssid") or r.get("port") or "-"),
                    str(r.get("status") or "-"),
                    "yes" if r.get("notified") else "no",
                ]
            )
        print("\nKnown Wi-Fi DHCP clients (most recently first seen first)")
        _print_table(
            ["First seen", "Last seen", "MAC", "IP", "Hostname", "Wi-Fi", "Status", "Notified"],
            rows,
        )
    pending = state.get("pending", [])
    if pending:
        print("\nPending notifications (will be retried)")
        for event in pending:
            channels = event.get("pending_channels")
            channels_text = f" channels={','.join(channels)}" if channels else ""
            target = event.get("mac") or event.get("event_type") or "-"
            print(
                f"  {event.get('detected_at')} {event.get('event_type')} "
                f"{target} attempts={event.get('attempts', 0)}{channels_text}"
            )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m ontbot",
        description="Watch the Huawei ONT web UI and notify when a new Wi-Fi client obtains a DHCP lease.",
    )
    parser.add_argument(
        "--env-file",
        default=None,
        help="Path to the .env file (default: <repo>/.env). Process environment variables override it.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run", help="Run the continuous polling loop (use under Task Scheduler).")
    once = sub.add_parser("once", help="Run a single poll cycle and exit.")
    once.add_argument(
        "--dry-run",
        action="store_true",
        help="Log in and show eligible clients and how they would be classified, without saving state or notifying.",
    )
    sub.add_parser("test-notify", help="Send a test notification to every configured channel.")
    sub.add_parser("status", help="Show configuration summary and saved state (no router login).")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.env_file)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    setup_logging(config)
    if args.command == "run":
        return cmd_run(config)
    if args.command == "once":
        return cmd_once(config, dry_run=args.dry_run)
    if args.command == "test-notify":
        return cmd_test_notify(config)
    if args.command == "status":
        return cmd_status(config)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
