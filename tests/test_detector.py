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
LATER = datetime(2026, 12, 19, 16, 35, 0, tzinfo=timezone.utc)


class BuildClientsTests(unittest.TestCase):
    def test_merges_and_filters_wifi_dhcp_clients_with_online_metadata(self):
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
            # Lease present before the device inventory lists the client.
            make_lease("aa:aa:aa:aa:aa:05", ip="192.168.100.54"),
        ]
        clients = build_wifi_clients(devices, leases)
        # Ethernet and Static clients are excluded; offline and lease-only
        # Wi-Fi DHCP clients are kept with their online metadata.
        self.assertEqual(
            [c.mac for c in clients],
            ["aa:aa:aa:aa:aa:01", "aa:aa:aa:aa:aa:03", "aa:aa:aa:aa:aa:05"],
        )

        online = clients[0]
        self.assertEqual(online.ip, "192.168.100.50")
        self.assertEqual(online.hostname, "pixel")  # device hostname preferred
        self.assertEqual(online.ssid, "SSID1")
        self.assertEqual(online.vendor, "android-dhcp-15")
        self.assertEqual(online.lease_remaining_seconds, 3600)
        self.assertEqual(online.status, "Online")
        self.assertTrue(online.is_online)

        offline = clients[1]
        self.assertEqual(offline.status, "Offline")
        self.assertFalse(offline.is_online)

        lease_only = clients[2]
        self.assertEqual(lease_only.status, "")
        self.assertFalse(lease_only.is_online)
        self.assertEqual(lease_only.ssid, "802.11")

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

    def test_offline_clients_are_built_with_offline_status(self):
        devices = [make_device("aa:aa:aa:aa:aa:01", status="Offline")]
        leases = [make_lease("aa:aa:aa:aa:aa:01")]
        clients = build_wifi_clients(devices, leases)
        self.assertEqual(len(clients), 1)
        self.assertEqual(clients[0].status, "Offline")
        self.assertFalse(clients[0].is_online)

    def test_lease_only_when_device_inventory_unavailable(self):
        leases = [make_lease("aa:aa:aa:aa:aa:01")]
        clients = build_wifi_clients(None, leases)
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
    def _client(self, mac="aa:aa:aa:aa:aa:01", ip="192.168.100.50", status="Online"):
        return build_wifi_clients(
            [make_device(mac, ip=ip, status=status)],
            [make_lease(mac, ip=ip)],
        )

    def _lease_only_client(self, mac="aa:aa:aa:aa:aa:07", ip="192.168.100.70"):
        return build_wifi_clients(None, [make_lease(mac, ip=ip)])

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

    def test_first_run_seeds_all_offline_clients_silently(self):
        state = new_state()
        clients = self._client("aa:aa:aa:aa:aa:01") + self._client(
            "aa:aa:aa:aa:aa:02", ip="192.168.100.51", status="Offline"
        )
        result = apply_snapshot(state, clients, now=NOW, alert_on_first_run=False)
        self.assertTrue(result.first_run)
        self.assertEqual(result.new_macs, [])
        self.assertEqual(
            sorted(result.seeded_macs), ["aa:aa:aa:aa:aa:01", "aa:aa:aa:aa:aa:02"]
        )
        self.assertEqual(state["pending"], [])
        self.assertEqual(len(state["known"]), 2)

    def test_new_offline_client_after_initialization_alerts(self):
        state = new_state()
        apply_snapshot(state, self._client(), now=NOW)
        # Guest connected, got a lease via DHCP, and already went offline
        # before the poll; the join alert must still fire.
        clients = self._client() + self._client(
            "aa:aa:aa:aa:aa:09", ip="192.168.100.99", status="Offline"
        )
        result = apply_snapshot(state, clients, now=LATER, online_only=True)
        self.assertEqual(result.new_macs, ["aa:aa:aa:aa:aa:09"])
        self.assertEqual(len(state["pending"]), 1)
        event = state["pending"][0]
        self.assertEqual(event["event_type"], EVENT_JOIN)
        self.assertEqual(event["ip"], "192.168.100.99")
        record = state["known"]["aa:aa:aa:aa:aa:09"]
        self.assertFalse(record["notified"])
        self.assertEqual(record["status"], "Offline")

    def test_new_lease_only_client_alerts_when_inventory_lags(self):
        state = new_state()
        apply_snapshot(state, self._client(), now=NOW)
        clients = self._client() + self._lease_only_client()
        result = apply_snapshot(state, clients, now=LATER, online_only=True)
        self.assertEqual(result.new_macs, ["aa:aa:aa:aa:aa:07"])
        self.assertEqual(state["pending"][0]["ip"], "192.168.100.70")

    def test_first_run_alert_on_offline_respects_online_only(self):
        offline_clients = self._client(
            "aa:aa:aa:aa:aa:02", ip="192.168.100.51", status="Offline"
        )
        online_clients = self._client("aa:aa:aa:aa:aa:01")
        clients = online_clients + offline_clients

        state_online = new_state()
        res = apply_snapshot(
            state_online, clients, now=NOW, alert_on_first_run=True, online_only=True
        )
        self.assertEqual(res.new_macs, ["aa:aa:aa:aa:aa:01"])
        self.assertEqual(res.seeded_macs, ["aa:aa:aa:aa:aa:02"])
        self.assertEqual(len(state_online["pending"]), 1)

        state_all = new_state()
        res_all = apply_snapshot(
            state_all, clients, now=NOW, alert_on_first_run=True, online_only=False
        )
        self.assertEqual(sorted(res_all.new_macs), ["aa:aa:aa:aa:aa:01", "aa:aa:aa:aa:aa:02"])
        self.assertEqual(res_all.seeded_macs, [])

    def test_known_offline_client_waits_for_online_before_ip_change(self):
        state = new_state()
        apply_snapshot(state, self._client(ip="192.168.100.50"), now=NOW)
        first_seen = state["known"]["aa:aa:aa:aa:aa:01"]["last_seen"]

        # Cached offline lease shows a new IP; it must not overwrite the known
        # IP or last_seen while the device is offline.
        offline = self._client(ip="192.168.100.77", status="Offline")
        result_offline = apply_snapshot(
            state, offline, now=LATER, notify_on_ip_change=True, online_only=True
        )
        self.assertEqual(result_offline.ip_changed, [])
        self.assertEqual(state["pending"], [])
        record = state["known"]["aa:aa:aa:aa:aa:01"]
        self.assertEqual(record["ip"], "192.168.100.50")
        self.assertEqual(record["status"], "Offline")
        self.assertEqual(record["last_seen"], first_seen)

        # When it returns online with the new IP, the IP-change alert fires.
        online_again = self._client(ip="192.168.100.77", status="Online")
        result_online = apply_snapshot(
            state, online_again, now=LATER, notify_on_ip_change=True, online_only=True
        )
        self.assertEqual(
            result_online.ip_changed,
            [("aa:aa:aa:aa:aa:01", "192.168.100.50", "192.168.100.77")],
        )
        self.assertEqual(len(state["pending"]), 1)
        self.assertEqual(state["pending"][0]["event_type"], EVENT_IP_CHANGE)
        self.assertEqual(state["pending"][0]["previous_ip"], "192.168.100.50")
        self.assertEqual(state["known"]["aa:aa:aa:aa:aa:01"]["ip"], "192.168.100.77")

    def test_offline_known_client_ip_changes_when_online_only_disabled(self):
        state = new_state()
        apply_snapshot(state, self._client(ip="192.168.100.50"), now=NOW)
        offline = self._client(ip="192.168.100.77", status="Offline")
        result = apply_snapshot(
            state,
            offline,
            now=LATER,
            notify_on_ip_change=True,
            online_only=False,
        )
        self.assertEqual(
            result.ip_changed,
            [("aa:aa:aa:aa:aa:01", "192.168.100.50", "192.168.100.77")],
        )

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

    def test_v1_state_is_migrated_and_rebaselined(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "initialized": True,
                        "known": {"aa:aa:aa:aa:aa:01": {"mac": "aa:aa:aa:aa:aa:01"}},
                        "pending": [],
                        "stats": {"polls": 7},
                    }
                ),
                encoding="utf-8",
            )
            state = StateStore(path).load()
            self.assertEqual(state["version"], 2)
            self.assertFalse(state["initialized"])  # re-baseline on next poll
            self.assertIn("aa:aa:aa:aa:aa:01", state["known"])
            self.assertEqual(state["stats"]["polls"], 7)

    def test_v2_state_stays_initialized(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            store = StateStore(path)
            state = new_state()
            state["initialized"] = True
            store.save(state)
            self.assertTrue(store.load()["initialized"])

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
