"""Merge ONT data sources and detect newly connected Wi-Fi DHCP clients.

Detection rules:
  * A candidate must hold a DHCP-assigned IPv4/IPv6 address.
  * A candidate must be on Wi-Fi (the DHCP lease reports an ``802.11`` interface
    or the device inventory reports port type ``WIFI`` / port ``SSID*``).
  * Online status is advisory metadata, not a prerequisite for join alerts. A
    new MAC that appears in the DHCP lease table has acquired a lease even if
    it has already disconnected or the device inventory lags behind the lease
    table, so it still triggers ``wifi_dhcp_join``.

A client is identified by its normalized MAC address. The first poll seeds all
observed Wi-Fi DHCP clients (online and cached offline leases) without alerting
unless ``alert_on_first_run`` is set; after that, any MAC that was not previously
recorded triggers a ``wifi_dhcp_join`` notification. Optionally an existing
client whose IP changes while online triggers ``wifi_dhcp_ip_change`` (with
``online_only`` enabled, offline cached lease IPs never overwrite the known IP).
"""

from __future__ import annotations

import ipaddress
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable

from .parsers import DhcpLeaseRecord, UserDeviceRecord

LOG = logging.getLogger("ontbot.detector")

EVENT_JOIN = "wifi_dhcp_join"
EVENT_IP_CHANGE = "wifi_dhcp_ip_change"
EVENT_TEST = "test"
EVENT_POLL_FAILURE = "ont_poll_failure"
EVENT_POLL_RECOVERED = "ont_poll_recovered"

STATUS_ONLINE = "Online"


def _ip_sort_key(ip: str) -> tuple[int, int, str]:
    try:
        addr = ipaddress.ip_address(ip)
        return (0 if addr.version == 4 else 1, int(addr), ip)
    except ValueError:
        return (2, 0, ip)


@dataclass(frozen=True)
class WifiClient:
    """A Wi-Fi client that currently holds a DHCP address."""

    mac: str
    ip: str
    hostname: str = ""
    ssid: str = ""
    port: str = ""
    port_type: str = ""
    status: str = ""
    vendor: str = ""
    lease_remaining_seconds: int | None = None
    domain: str = ""

    @property
    def display_name(self) -> str:
        return self.hostname or "(unknown host)"

    @property
    def is_online(self) -> bool:
        return self.status.strip().lower() == STATUS_ONLINE.lower()

    def to_known_record(self, first_seen: str, last_seen: str, notified: bool) -> dict[str, Any]:
        return {
            "mac": self.mac,
            "ip": self.ip,
            "hostname": self.hostname,
            "ssid": self.ssid,
            "port": self.port,
            "port_type": self.port_type,
            "status": self.status,
            "vendor": self.vendor,
            "lease_remaining_seconds": self.lease_remaining_seconds,
            "domain": self.domain,
            "first_seen": first_seen,
            "last_seen": last_seen,
            "notified": notified,
            "last_notified_at": None,
        }

    def to_event(self, event_type: str, detected_at: str, previous_ip: str | None = None) -> dict[str, Any]:
        event: dict[str, Any] = {
            "id": uuid.uuid4().hex,
            "event_type": event_type,
            "mac": self.mac,
            "ip": self.ip,
            "previous_ip": previous_ip,
            "hostname": self.hostname,
            "ssid": self.ssid,
            "port": self.port,
            "port_type": self.port_type,
            "vendor": self.vendor,
            "lease_remaining_seconds": self.lease_remaining_seconds,
            "detected_at": detected_at,
            "attempts": 0,
        }
        return event


def build_wifi_clients(
    devices: Iterable[UserDeviceRecord] | None,
    leases: Iterable[DhcpLeaseRecord] | None,
    *,
    wifi_only: bool = True,
) -> list[WifiClient]:
    """Merge device-inventory and DHCP-lease records into Wi-Fi DHCP clients.

    ``devices`` / ``leases`` may be ``None`` when the corresponding ONT endpoint
    failed; the remaining source is still used. Offline clients are included and
    carry their ``status``/``is_online`` metadata so the detector can decide how
    to treat them (join alerts accept them; first-run seeding and IP-change
    tracking honour ``online_only``).
    """
    device_list = list(devices) if devices is not None else None
    lease_list = list(leases) if leases is not None else None

    devices_by_mac: dict[str, UserDeviceRecord] = {}
    for dev in device_list or []:
        if dev.mac and dev.mac not in devices_by_mac:
            devices_by_mac[dev.mac] = dev
    leases_by_mac: dict[str, DhcpLeaseRecord] = {}
    for lease in lease_list or []:
        if lease.mac and lease.mac not in leases_by_mac:
            leases_by_mac[lease.mac] = lease

    macs = sorted(set(devices_by_mac) | set(leases_by_mac))
    clients: list[WifiClient] = []

    for mac in macs:
        dev = devices_by_mac.get(mac)
        lease = leases_by_mac.get(mac)

        # --- DHCP evidence -------------------------------------------------
        # A lease that explicitly says it is not DHCP (e.g. "Static") rules the
        # client out; otherwise either source reporting DHCP is sufficient.
        if lease is not None and lease.address_source and not lease.is_dhcp:
            continue
        if dev is not None and dev.ip_type and not dev.is_dhcp:
            continue
        has_dhcp = bool(
            (lease is not None and lease.is_dhcp) or (dev is not None and dev.is_dhcp)
        )
        if not has_dhcp:
            continue

        ip = ""
        if lease is not None and lease.ip:
            ip = lease.ip
        elif dev is not None and dev.ip:
            ip = dev.ip
        if not ip:
            continue

        # --- Wi-Fi evidence ------------------------------------------------
        wifi_evidence = False
        if lease is not None and lease.is_wifi:
            wifi_evidence = True
        if dev is not None and dev.is_wifi:
            wifi_evidence = True
        if wifi_only and not wifi_evidence:
            continue

        # Online status is metadata, not an eligibility gate: a lease that has
        # not yet appeared in the device inventory (or has already gone offline)
        # still proves the client acquired a DHCP address.
        status = dev.status if dev is not None else ""

        hostname = ""
        if dev is not None and dev.hostname:
            hostname = dev.hostname
        elif lease is not None and lease.hostname:
            hostname = lease.hostname

        vendor = ""
        if lease is not None and lease.vendor_class:
            vendor = lease.vendor_class
        elif dev is not None and dev.dev_type:
            vendor = dev.dev_type

        port = dev.port if dev is not None else ""
        port_type = dev.port_type if dev is not None else ""
        ssid = ""
        if port.upper().startswith("SSID"):
            ssid = port
        elif lease is not None and lease.is_wifi:
            ssid = lease.interface_type

        clients.append(
            WifiClient(
                mac=mac,
                ip=ip,
                hostname=hostname,
                ssid=ssid,
                port=port,
                port_type=port_type,
                status=status,
                vendor=vendor,
                lease_remaining_seconds=(
                    lease.lease_remaining_seconds if lease is not None else None
                ),
                domain=(lease.domain if lease is not None else (dev.domain if dev else "")) or "",
            )
        )

    clients.sort(key=lambda c: (_ip_sort_key(c.ip), c.mac))
    return clients


@dataclass
class DetectionResult:
    first_run: bool = False
    seeded_macs: list[str] = field(default_factory=list)
    new_macs: list[str] = field(default_factory=list)
    ip_changed: list[tuple[str, str, str]] = field(default_factory=list)  # mac, old, new


def _iso_now(now: datetime | None = None) -> str:
    moment = now or datetime.now().astimezone()
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return moment.isoformat(timespec="seconds")


def apply_snapshot(
    state: dict[str, Any],
    clients: Iterable[WifiClient],
    *,
    now: datetime | None = None,
    alert_on_first_run: bool = False,
    notify_on_ip_change: bool = False,
    online_only: bool = True,
) -> DetectionResult:
    """Update ``state`` in place for the current client snapshot.

    Pending notifications are appended to ``state["pending"]``; delivery is the
    caller's job (see :mod:`ontbot.notifier`).

    Policy:
      * First run seeds every observed Wi-Fi DHCP client silently. If
        ``alert_on_first_run`` is set, only currently-online clients alert when
        ``online_only`` is set; cached offline leases are still seeded silently.
      * Any unknown MAC after initialisation alerts, even if the client is
        offline or absent from the device inventory at poll time.
      * Known clients that are offline are not treated as "last seen" and their
        cached lease IP cannot overwrite the known IP. When they come back
        online with a different IP, the IP-change alert fires (if enabled).
    """
    stamp = _iso_now(now)
    known: dict[str, dict[str, Any]] = state.setdefault("known", {})
    pending: list[dict[str, Any]] = state.setdefault("pending", [])
    result = DetectionResult(first_run=not state.get("initialized", False))
    client_list = list(clients)

    for client in client_list:
        mac = client.mac
        previous = known.get(mac)
        if previous is None:
            # Unknown MAC: join alerts rely on DHCP lease evidence and do not
            # require the client to be Online at poll time.
            should_alert = (not result.first_run) or alert_on_first_run
            if should_alert and result.first_run and online_only and not client.is_online:
                # First-run alerting for pre-existing clients: do not blast
                # stale offline leases; seed them silently instead.
                should_alert = False
            record = client.to_known_record(stamp, stamp, notified=not should_alert)
            known[mac] = record
            if should_alert:
                pending.append(client.to_event(EVENT_JOIN, stamp))
                result.new_macs.append(mac)
            else:
                result.seeded_macs.append(mac)
            continue

        if online_only and not client.is_online:
            # Cached offline lease: remember explicit offline status but do not
            # refresh last_seen or overwrite the known IP from stale lease data.
            if client.status:
                previous["status"] = client.status
            continue

        # Known online client (or online_only disabled): refresh mutable fields.
        old_ip = str(previous.get("ip") or "")
        previous["last_seen"] = stamp
        previous["status"] = client.status
        if client.hostname:
            previous["hostname"] = client.hostname
        if client.ssid:
            previous["ssid"] = client.ssid
        if client.port:
            previous["port"] = client.port
        if client.port_type:
            previous["port_type"] = client.port_type
        if client.vendor:
            previous["vendor"] = client.vendor
        previous["lease_remaining_seconds"] = client.lease_remaining_seconds
        if client.domain:
            previous["domain"] = client.domain
        if old_ip and old_ip != client.ip:
            previous["ip"] = client.ip
            if notify_on_ip_change:
                pending.append(
                    client.to_event(EVENT_IP_CHANGE, stamp, previous_ip=old_ip)
                )
                result.ip_changed.append((mac, old_ip, client.ip))
        else:
            previous["ip"] = client.ip

    state["initialized"] = True
    state["updated_at"] = stamp
    return result
