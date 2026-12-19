import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from ontbot.detector import (
    EVENT_IP_CHANGE,
    EVENT_JOIN,
    apply_snapshot,
    build_wifi_clients,
)
from ontbot.parsers import DhcpLeaseRecord, UserDeviceRecord
from ontbot.state import StateStore, new_state


def make_device(
    mac,
    ip="192.168.100.50",
    port="SSID1",
    port_type="WIFI",
    ip_type="DHCP",
    status="Online",
    hostname="phone",
    dev_type="android-dhcp-15",
):
    return UserDeviceRecord(
        domain="InternetGatewayDevice.LANDevice.1.X_HW_UserDev.1",
        ip=ip,
        mac=mac,
        port=port,
        ip_type=ip_type,
        dev_type=dev_type,
        status=status,
        port_type=port_type,
        time="0:10",
        hostname=hostname,
        ipv4_enabled="1",
        ipv6_enabled="1",
        device_type="0",
    )


def make_lease(
    mac,
    ip="192.168.100.50",
    source="DHCP",
    iface="802.11",
    hostname="phone",
    vendor="android-dhcp-15",
    remaining=3600,
):
    return DhcpLeaseRecord(
        domain="InternetGatewayDevice.LANDevice.1.Hosts.Host.1",
        hostname=hostname,
        ip=ip,
        mac=mac,
        lease_remaining_raw=str(remaining),
        vendor_class=vendor,
        interface_type=iface,
        address_source=source,
    )


NOW = datetime(2026, 12, 19, 16, 30, 0, tzinfo=timezone.utc)


class BuildClientsTests(unittest.TestCase):
    def test_merges_and_filters_wifi_dhcp_online(self):
        devices = [
            make_device("aa:aa:aa:aa:aa:01", ip="192.168.100.50", hostname="pixel"),
            make_device("aa:aa:aa:aa:aa:02", ip="192.168.100.51", port_type="ETH", port="LAN1"),
            make_device("aa:aa:aa:aa:aa:03", ip="192.168.100.52", status="Offline"),
            make_device("aa:aa:aa:aa:aa:04", ip="192.168.100.53", ip_type="Static"),
        ]
        leases = [
            make_lease("aa:aa:aa:aa:aa:01", ip="192.168.100.50", hostname="", vendor="android-dhcp-15"),
            make_lease("aa:aa:aa:aa:aa:02", ip="192.168.100.51", iface="Ethernet"),
            make_lease("aa:aa:aa:aa:aa:03", ip="192.168.100.52"),
            make_lease("aa:aa:aa:aa:aa:04", ip="192.168.100.53", source="Static"),
            make_lease("aa:aa:aa:aa:aa:05", ip="192.168.100.54"),
        ]
        clients = build_wifi_clients(devices, leases)
        self.assertEqual([c.mac for c in clients], ["aa:aa:aa:aa:aa:01"])

        client = clients[0]
        self.assertEqual(client.ip, "192.168.100.50")
        self.assertEqual(client.hostname, "pixel")  # device hostname preferred
        self.assertEqual(client.ssid, "SSID1")
        self.assertEqual(client.vendor, "android-dhcp-15")
        self.assertEqual(client.lease_remaining_seconds, 3600)
        self.assertEqual(client.status, "Online")

    def test_wifi_only_false_includes_ethernet(self):
        devices = [
            make_device("aa:aa:aa:aa:aa:01"),
            make_device("aa:aa:aa:aa:aa:02", ip="192.168.100.51", port="LAN1", port_type="ETH"),
        ]
        leases = [
            make_lease("aa:aa:aa:aa:aa:01", ip="192.168.100.50"),
            make_lease("aa:aa:aa:aa:aa:02", ip="192.168.100.51", iface="Ethernet"),
        ]
        clients = build_wifi_clients(devices, leases, wifi_only=False)
        self.assertEqual([c.mac for c in clients], ["aa:aa:aa:aa:aa:01", "aa:aa:aa:aa:aa:02"])

    def test_online_only_false_includes_offline(self):
        devices = [make_device("aa:aa:aa:aa:aa:01", status="Offline")]
        leases = [make_lease("aa:aa:aa:aa:aa:01")]
        self.assertEqual(build_wifi_clients(devices, leases), [])
        clients = build_wifi_clients(devices, leases, online_only=False)
        self.assertEqual(len(clients), 1)
        self.assertEqual(clients[0].status, "Offline")

    def test_lease_only_when_device_inventory_unavailable(self):
        leases = [make_lease("aa:aa:aa:aa:aa:01")]
        clients = build_wifi_clients(None, leases, online_only=True)
        self.assertEqual(len(clients), 1)
        self.assertEqual(clients[0].ssid, "802.11")
        self.assertEqual(clients[0].status, "")

    def test_device_only_when_dhcp_endpoint_unavailable(self):
        devices = [make_device("aa:aa:aa:aa:aa:01")]
        clients = build_wifi_clients(devices, None)
        self.assertEqual(len(clients), 1)
        self.assertEqual(clients[0].lease_remaining_seconds, None)

    def test_sorted_by_ip(self):
        devices = [
            make_device("aa:aa:aa:aa:aa:01", ip="192.168.100.100"),
            make_device("aa:aa:aa:aa:aa:02", ip="192.168.100.20"),
        ]
        leases = [
            make_lease("aa:aa:aa:aa:aa:01", ip="192.168.100.100"),
            make_lease("aa:aa:aa:aa:aa:02", ip="192.168.100.20"),
        ]
        clients = build_wifi_clients(devices, leases)
        self.assertEqual([c.ip for c in clients], ["192.168.100.20", "192.168.100.100"])


class ApplySnapshotTests(unittest.TestCase):
    def _client(self, mac="aa:aa:aa:aa:aa:01", ip="192.168.100.50"):
        return build_wifi_clients(
            [make_device(mac, ip=ip)],
            [make_lease(mac, ip=ip)],
        )

    def test_first_run_seeds_without_alert(self):
        state = new_state()
        clients = self._client()
        result = apply_snapshot(state, clients, now=NOW)
        self.assertTrue(result.first_run)
        self.assertEqual(result.seeded_macs, ["aa:aa:aa:aa:aa:01"])
        self.assertEqual(result.new_macs, [])
        self.assertEqual(state["pending"], [])
        self.assertTrue(state["initialized"])
        record = state["known"]["aa:aa:aa:aa:aa:01"]
        self.assertTrue(record["notified"])
        self.assertEqual(record["ip"], "192.168.100.50")
        self.assertEqual(record["first_seen"], NOW.isoformat(timespec="seconds"))

    def test_first_run_can_alert_for_existing_clients(self):
        state = new_state()
        result = apply_snapshot(state, self._client(), now=NOW, alert_on_first_run=True)
        self.assertTrue(result.first_run)
        self.assertEqual(result.new_macs, ["aa:aa:aa:aa:aa:01"])
        self.assertEqual(len(state["pending"]), 1)
        event = state["pending"][0]
        self.assertEqual(event["event_type"], EVENT_JOIN)
        self.assertEqual(event["mac"], "aa:aa:aa:aa:aa:01")
        self.assertFalse(state["known"]["aa:aa:aa:aa:aa:01"]["notified"])

    def test_new_client_after_initialization_alerts_once(self):
        state = new_state()
        apply_snapshot(state, self._client(), now=NOW)
        new_clients = self._client("aa:aa:aa:aa:aa:09", ip="192.168.100.99")
        result = apply_snapshot(state, new_clients, now=NOW)
        self.assertFalse(result.first_run)
        self.assertEqual(result.new_macs, ["aa:aa:aa:aa:aa:09"])
        self.assertEqual(len(state["pending"]), 1)
        self.assertEqual(state["pending"][0]["event_type"], EVENT_JOIN)

        # Same snapshot again: no duplicate notification.
        result2 = apply_snapshot(state, new_clients, now=NOW)
        self.assertEqual(result2.new_macs, [])
        self.assertEqual(len(state["pending"]), 1)

    def test_ip_change_event_optional(self):
        state = new_state()
        apply_snapshot(state, self._client(), now=NOW)
        moved = self._client(ip="192.168.100.77")
        result = apply_snapshot(state, moved, now=NOW, notify_on_ip_change=True)
        self.assertEqual(result.ip_changed, [("aa:aa:aa:aa:aa:01", "192.168.100.50", "192.168.100.77")])
        self.assertEqual(len(state["pending"]), 1)
        event = state["pending"][0]
        self.assertEqual(event["event_type"], EVENT_IP_CHANGE)
        self.assertEqual(event["previous_ip"], "192.168.100.50")
        self.assertEqual(event["ip"], "192.168.100.77")
        self.assertEqual(state["known"]["aa:aa:aa:aa:aa:01"]["ip"], "192.168.100.77")

    def test_ip_change_silent_when_disabled(self):
        state = new_state()
        apply_snapshot(state, self._client(), now=NOW)
        moved = self._client(ip="192.168.100.77")
        result = apply_snapshot(state, moved, now=NOW, notify_on_ip_change=False)
        self.assertEqual(result.ip_changed, [])
        self.assertEqual(state["pending"], [])
        self.assertEqual(state["known"]["aa:aa:aa:aa:aa:01"]["ip"], "192.168.100.77")


class StateStoreTests(unittest.TestCase):
    def test_roundtrip_and_atomic_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "state.json"
            store = StateStore(path)
            state = new_state()
            state["known"]["aa:aa:aa:aa:aa:01"] = {"mac": "aa:aa:aa:aa:aa:01", "notified": True}
            state["initialized"] = True
            store.save(state)
            loaded = store.load()
            self.assertTrue(loaded["initialized"])
            self.assertEqual(loaded["known"]["aa:aa:aa:aa:aa:01"]["mac"], "aa:aa:aa:aa:aa:01")
            self.assertEqual([p.name for p in path.parent.iterdir()], ["state.json"])
            json.loads(path.read_text(encoding="utf-8"))

    def test_corrupt_state_is_quarantined(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text("{not valid json", encoding="utf-8")
            store = StateStore(path)
            state = store.load()
            self.assertFalse(state["initialized"])
            backups = list(Path(tmp).glob("state.json.corrupt-*"))
            self.assertEqual(len(backups), 1)


if __name__ == "__main__":
    unittest.main()
