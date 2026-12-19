import dataclasses
import tempfile
import unittest
from pathlib import Path

from ontbot.config import Config
from ontbot.notifier import DeliveryReport, DeliveryResult
from ontbot.runner import InstanceLock, OntBotService
from ontbot.state import StateStore
from tests.test_detector import make_device, make_lease


def make_config(tmp: str, **overrides) -> Config:
    values = dict(
        host="192.168.100.1",
        port=80,
        scheme="http",
        username="u",
        password="p",
        state_file=Path(tmp) / "state.json",
        log_file=None,
    )
    values.update(overrides)
    return Config(**values)


class FakeClient:
    def __init__(self, devices, leases, dev_ok=True, dhcp_ok=True):
        self.devices = devices
        self.leases = leases
        self.dev_ok = dev_ok
        self.dhcp_ok = dhcp_ok
        self.closed = False
        self.calls = 0

    def fetch_client_snapshot(self):
        self.calls += 1
        return self.devices, self.leases, self.dev_ok, self.dhcp_ok

    def close(self):
        self.closed = True


class FakeNotifier:
    def __init__(self, channel_names=("fake",), failing=()):
        self.channel_names = list(channel_names)
        self.failing = set(failing)
        self.messages = []
        self.calls = []

    def notify(self, title, body, event, channels=None):
        selected = list(self.channel_names if channels is None else channels)
        self.calls.append(selected)
        self.messages.append((title, body, event))
        results = []
        for channel in selected:
            ok = channel not in self.failing
            results.append(DeliveryResult(channel, ok, "" if ok else "boom"))
        return DeliveryReport(results)


class ServiceTests(unittest.TestCase):
    def _snapshot(self, mac="aa:aa:aa:aa:aa:01", ip="192.168.100.50"):
        return (
            [make_device(mac, ip=ip)],
            [make_lease(mac, ip=ip)],
        )

    def test_first_poll_seeds_and_later_new_client_notifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(tmp)
            devices, leases = self._snapshot()
            client = FakeClient(devices, leases)
            notifier = FakeNotifier()
            service = OntBotService(cfg, client=client, notifier=notifier)

            first = service.poll_once()
            self.assertTrue(first.detection.first_run)
            self.assertEqual(first.detection.seeded_macs, ["aa:aa:aa:aa:aa:01"])
            self.assertEqual(first.detection.new_macs, [])
            self.assertEqual(first.pending_remaining, 0)
            self.assertEqual(notifier.messages, [])

            state = service.store.load()
            self.assertTrue(state["initialized"])
            self.assertEqual(state["stats"]["polls"], 1)
            self.assertTrue(state["known"]["aa:aa:aa:aa:aa:01"]["notified"])

            # New Wi-Fi device joins.
            devices2, leases2 = self._snapshot("aa:aa:aa:aa:aa:09", ip="192.168.100.99")
            client.devices = [devices[0]] + devices2
            client.leases = [leases[0]] + leases2
            second = service.poll_once()
            self.assertFalse(second.detection.first_run)
            self.assertEqual(second.detection.new_macs, ["aa:aa:aa:aa:aa:09"])
            self.assertEqual(second.pending_remaining, 0)
            self.assertEqual(len(notifier.messages), 1)
            title, body, event = notifier.messages[0]
            self.assertEqual(title, "New Wi-Fi client got a DHCP lease")
            self.assertIn("192.168.100.99", body)
            self.assertEqual(event["mac"], "aa:aa:aa:aa:aa:09")

            state = service.store.load()
            self.assertEqual(state["stats"]["polls"], 2)
            self.assertEqual(state["pending"], [])
            self.assertTrue(state["known"]["aa:aa:aa:aa:aa:09"]["notified"])
            self.assertIsNotNone(state["known"]["aa:aa:aa:aa:aa:09"]["last_notified_at"])

            # Next poll with no changes must not re-notify.
            third = service.poll_once()
            self.assertEqual(third.detection.new_macs, [])
            self.assertEqual(len(notifier.messages), 1)

    def test_failed_notification_is_retried_next_poll(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(tmp)
            devices, leases = self._snapshot()
            client = FakeClient(devices, leases)
            notifier = FakeNotifier()
            service = OntBotService(cfg, client=client, notifier=notifier)
            service.poll_once()  # seed

            devices.remove(devices[0])
            leases.remove(leases[0])
            d, l = self._snapshot("aa:aa:aa:aa:aa:09", ip="192.168.100.99")
            client.devices = devices + d
            client.leases = leases + l
            notifier.failing.add("fake")
            failed = service.poll_once()
            self.assertEqual(failed.detection.new_macs, ["aa:aa:aa:aa:aa:09"])
            self.assertEqual(failed.pending_remaining, 1)
            self.assertFalse(failed.delivered[0].ok)
            state = service.store.load()
            self.assertEqual(len(state["pending"]), 1)
            self.assertEqual(state["pending"][0]["attempts"], 1)
            self.assertEqual(state["pending"][0]["pending_channels"], ["fake"])
            self.assertFalse(state["known"]["aa:aa:aa:aa:aa:09"]["notified"])

            notifier.failing.clear()
            retry = service.poll_once()
            self.assertEqual(retry.detection.new_macs, [])
            self.assertEqual(retry.pending_remaining, 0)
            self.assertTrue(retry.delivered[0].ok)
            state = service.store.load()
            self.assertEqual(state["pending"], [])
            self.assertTrue(state["known"]["aa:aa:aa:aa:aa:09"]["notified"])
            self.assertIsNotNone(state["known"]["aa:aa:aa:aa:aa:09"]["last_notified_at"])
            self.assertEqual(len(notifier.messages), 2)

    def test_partial_channel_failure_retries_only_failed_channel(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(tmp)
            devices, leases = self._snapshot()
            client = FakeClient(devices, leases)
            notifier = FakeNotifier(
                channel_names=("console", "telegram"), failing={"telegram"}
            )
            service = OntBotService(cfg, client=client, notifier=notifier)
            service.poll_once()  # seed

            d, l = self._snapshot("aa:aa:aa:aa:aa:09", ip="192.168.100.99")
            client.devices = devices + d
            client.leases = leases + l
            first = service.poll_once()
            self.assertEqual(len(first.detection.new_macs), 1)
            self.assertEqual(first.pending_remaining, 1)
            self.assertEqual(
                [(r.channel, r.ok) for r in first.delivered],
                [("console", True), ("telegram", False)],
            )
            state = service.store.load()
            self.assertEqual(state["pending"][0]["pending_channels"], ["telegram"])
            self.assertFalse(state["known"]["aa:aa:aa:aa:aa:09"]["notified"])

            # Next poll: only the failed channel is attempted again.
            notifier.failing.clear()
            second = service.poll_once()
            self.assertEqual(second.pending_remaining, 0)
            self.assertEqual(
                [(r.channel, r.ok) for r in second.delivered], [("telegram", True)]
            )
            self.assertEqual(notifier.calls, [["console", "telegram"], ["telegram"]])
            state = service.store.load()
            self.assertEqual(state["pending"], [])
            self.assertTrue(state["known"]["aa:aa:aa:aa:aa:09"]["notified"])

    def test_disabled_channel_is_dropped_from_pending_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(tmp)
            devices, leases = self._snapshot()
            client = FakeClient(devices, leases)
            notifier = FakeNotifier(channel_names=("console", "telegram"))
            service = OntBotService(cfg, client=client, notifier=notifier)
            service.poll_once()

            d, l = self._snapshot("aa:aa:aa:aa:aa:09", ip="192.168.100.99")
            client.devices = devices + d
            client.leases = leases + l
            notifier.failing.add("telegram")
            failed = service.poll_once()
            self.assertEqual(failed.pending_remaining, 1)
            self.assertEqual(notifier.calls, [["console", "telegram"]])

            # User disables Telegram; the pending event now has no active
            # target channels and is completed without sending anything new.
            notifier.channel_names = ["console"]
            retry = service.poll_once()
            self.assertEqual(retry.pending_remaining, 0)
            self.assertEqual(retry.delivered, [])
            self.assertEqual(notifier.calls, [["console", "telegram"]])
            state = service.store.load()
            self.assertEqual(state["pending"], [])
            self.assertTrue(state["known"]["aa:aa:aa:aa:aa:09"]["notified"])

    def test_new_client_present_only_in_lease_table_alerts(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(tmp)
            devices, leases = self._snapshot()
            client = FakeClient(devices, leases)
            notifier = FakeNotifier()
            service = OntBotService(cfg, client=client, notifier=notifier)
            service.poll_once()  # seed

            # Device inventory fetch happened before the lease was created, so
            # the new client appears only in DHCP leases for this poll.
            client.devices = devices
            client.leases = leases + [
                make_lease("aa:aa:aa:aa:aa:0a", ip="192.168.100.120", hostname="guest-phone")
            ]
            result = service.poll_once()
            self.assertEqual(result.detection.new_macs, ["aa:aa:aa:aa:aa:0a"])
            self.assertEqual(result.pending_remaining, 0)
            self.assertEqual(len(notifier.messages), 1)
            _, body, event = notifier.messages[0]
            self.assertIn("Hostname: guest-phone", body)
            self.assertIn("192.168.100.120", body)
            self.assertEqual(event["mac"], "aa:aa:aa:aa:aa:0a")

    def test_partial_endpoint_failure_uses_lease_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(tmp)
            default_devices, leases = self._snapshot()
            client = FakeClient([], leases, dev_ok=False, dhcp_ok=True)
            service = OntBotService(cfg, client=client, notifier=FakeNotifier())
            clients, dev_ok, dhcp_ok = service.fetch_clients()
            self.assertFalse(dev_ok)
            self.assertTrue(dhcp_ok)
            self.assertEqual(len(clients), 1)
            self.assertEqual(clients[0].mac, "aa:aa:aa:aa:aa:01")

    def test_ip_change_notification_when_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(tmp, notify_on_ip_change=True)
            devices, leases = self._snapshot()
            client = FakeClient(devices, leases)
            notifier = FakeNotifier()
            service = OntBotService(cfg, client=client, notifier=notifier)
            service.poll_once()

            client.devices, client.leases = self._snapshot(ip="192.168.100.77")
            result = service.poll_once()
            self.assertEqual(result.detection.new_macs, [])
            self.assertEqual(len(result.detection.ip_changed), 1)
            self.assertEqual(len(notifier.messages), 1)
            title, body, event = notifier.messages[0]
            self.assertEqual(title, "Wi-Fi client IP address changed")
            self.assertIn("Previous IP: 192.168.100.50", body)
            self.assertIn("IP address: 192.168.100.77", body)

    def test_record_error_persists_last_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(tmp)
            service = OntBotService(cfg, client=FakeClient([], []), notifier=FakeNotifier())
            service.record_error(RuntimeError("temporary failure"))
            state = service.store.load()
            self.assertIn("RuntimeError: temporary failure", state["stats"]["last_error"])

    def test_run_forever_respects_max_polls_and_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(tmp, poll_interval_seconds=2)
            devices, leases = self._snapshot()
            client = FakeClient(devices, leases)
            service = OntBotService(cfg, client=client, notifier=FakeNotifier())

            lock = InstanceLock(str(cfg.state_file) + ".lock")
            self.assertTrue(lock.acquire())
            with self.assertRaises(RuntimeError):
                service.run_forever(max_polls=1)
            lock.release()

            service.run_forever(max_polls=1)
            self.assertEqual(client.calls, 1)
            self.assertTrue(client.closed)
            state = service.store.load()
            self.assertTrue(state["initialized"])

            # Lock is released after the run, so the next instance can acquire it.
            lock2 = InstanceLock(str(cfg.state_file) + ".lock")
            self.assertTrue(lock2.acquire())
            lock2.release()


if __name__ == "__main__":
    unittest.main()
