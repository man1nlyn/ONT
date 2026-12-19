"""Merge ONT data sources and detect newly connected Wi-Fi DHCP clients.

Detection rules (defaults):
  * The client must hold a DHCP-assigned IPv4/IPv6 address.
  * The client must be connected over Wi-Fi (either the DHCP lease reports an
    ``802.11`` interface or the device inventory reports port type ``WIFI`` /
    port ``SSID*``).
  * The client must be ``Online`` in the device inventory when that inventory
    is available and ``online_only`` is enabled.

A client is identified by its normalized MAC address. The first poll seeds all
currently connected clients without alerting (unless ``alert_on_first_run`` is
set); after that, any MAC that was not previously recorded triggers a
``wifi_dhcp_join`` notification. Optionally an existing client whose IP changes
triggers ``wifi_dhcp_ip_change``.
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
    online_only: bool = True,
) -> list[WifiClient]:
    """Merge device-inventory and DHCP-lease records into Wi-Fi DHCP clients.

    ``devices`` / ``leases`` may be ``None`` when the corresponding ONT endpoint
    failed. If ``devices`` is ``None`` the online filter cannot be evaluated and
    lease-only evidence is accepted (when ``wifi_only`` is satisfied and the
    DHCP endpoint supplied the data).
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

        # --- Online evidence -----------------------------------------------
        status = dev.status if dev is not None else ""
        if online_only and device_list is not None:
            if dev is None or not dev.is_online:
                continue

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
) -> DetectionResult:
    """Update ``state`` in place for the current client snapshot.

    Pending notifications are appended to ``state["pending"]``; delivery is the
    caller's job (see :mod:`ontbot.notifier`).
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
            # Unknown MAC: record it and decide whether to alert.
            record = client.to_known_record(stamp, stamp, notified=True)
            known[mac] = record
            if result.first_run and not alert_on_first_run:
                result.seeded_macs.append(mac)
            else:
                record["notified"] = False
                pending.append(client.to_event(EVENT_JOIN, stamp))
                result.new_macs.append(mac)
            continue

        # Known MAC: refresh mutable fields.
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
