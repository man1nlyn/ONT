import json
import unittest
import urllib.error
from unittest import mock

from ontbot.config import Config
from ontbot.detector import EVENT_IP_CHANGE, EVENT_JOIN
from ontbot.notifier import (
    Notifier,
    _describe_error,
    format_duration,
    format_event,
)


def make_config(**overrides):
    values = dict(
        host="192.168.100.1",
        port=80,
        scheme="http",
        username="u",
        password="p",
    )
    values.update(overrides)
    return Config(**values)


SAMPLE_EVENT = {
    "event_type": EVENT_JOIN,
    "mac": "aa:bb:cc:dd:ee:01",
    "ip": "192.168.100.50",
    "hostname": "Pixel 8",
    "ssid": "SSID1",
    "port": "SSID1",
    "port_type": "WIFI",
    "vendor": "android-dhcp-15",
    "lease_remaining_seconds": 55495,
    "detected_at": "2026-12-19T16:30:00+08:00",
}


class FormatTests(unittest.TestCase):
    def test_format_duration(self):
        self.assertEqual(format_duration(55495), "15h 24m")
        self.assertEqual(format_duration(59), "0m")
        self.assertEqual(format_duration(3600), "1h")
        self.assertEqual(format_duration(86400 + 120), "1d 2m")
        self.assertEqual(format_duration(None), "")
        self.assertEqual(format_duration(-1), "")

    def test_format_join_event(self):
        title, body = format_event(SAMPLE_EVENT)
        self.assertEqual(title, "New Wi-Fi client got a DHCP lease")
        self.assertIn("Hostname: Pixel 8", body)
        self.assertIn("IP address: 192.168.100.50", body)
        self.assertIn("MAC address: aa:bb:cc:dd:ee:01", body)
        self.assertIn("Wi-Fi: SSID1", body)
        self.assertIn("Vendor/OS class: android-dhcp-15", body)
        self.assertIn("DHCP lease remaining: 15h 24m", body)
        self.assertIn("Detected: 2026-12-19T16:30:00+08:00", body)

    def test_format_ip_change_event(self):
        event = dict(SAMPLE_EVENT, event_type=EVENT_IP_CHANGE, previous_ip="192.168.100.10")
        title, body = format_event(event)
        self.assertEqual(title, "Wi-Fi client IP address changed")
        self.assertIn("Previous IP: 192.168.100.10", body)

    def test_hostile_hostname_cannot_inject_lines(self):
        event = dict(SAMPLE_EVENT, hostname="Evil\nIP address: 1.2.3.4\r\n\x00", vendor="", lease_remaining_seconds=None)
        title, body = format_event(event)
        self.assertEqual(title, "New Wi-Fi client got a DHCP lease")
        lines = body.splitlines()
        ip_lines = [line for line in lines if line.startswith("IP address:")]
        self.assertEqual(ip_lines, ["IP address: 192.168.100.50"])
        host_line = next(line for line in lines if line.startswith("Hostname:"))
        self.assertNotIn("\r", host_line)
        self.assertNotIn("\x00", host_line)
        self.assertNotIn("Vendor/OS class", body)
        self.assertNotIn("DHCP lease", body)

    def test_unknown_hostname_default(self):
        event = dict(SAMPLE_EVENT, hostname="")
        _, body = format_event(event)
        self.assertIn("Hostname: (unknown)", body)


class ChannelTests(unittest.TestCase):
    def test_console_only(self):
        notifier = Notifier(make_config(console_notify=True))
        self.assertEqual(notifier.channel_names, ["console"])
        report = notifier.notify("Title", "Body", SAMPLE_EVENT)
        self.assertTrue(report.ok)
        self.assertEqual(report.results[0].channel, "console")

    @mock.patch("ontbot.notifier._http_post", return_value=200)
    def test_telegram_payload(self, post):
        cfg = make_config(
            console_notify=False,
            telegram_bot_token="123:abc",
            telegram_chat_id="999",
            telegram_api_base="https://tg.example/",
        )
        report = Notifier(cfg).notify("Hello", "World", SAMPLE_EVENT)
        self.assertTrue(report.ok)
        url, payload, headers, timeout = post.call_args.args
        self.assertEqual(url, "https://tg.example/bot123:abc/sendMessage")
        self.assertEqual(headers["Content-Type"], "application/json")
        data = json.loads(payload.decode("utf-8"))
        self.assertEqual(data["chat_id"], "999")
        self.assertEqual(data["text"], "Hello\n\nWorld")
        self.assertTrue(data["disable_web_page_preview"])
        self.assertEqual(timeout, 10.0)

    @mock.patch("ontbot.notifier._http_post", return_value=204)
    def test_discord_payload(self, post):
        cfg = make_config(console_notify=False, discord_webhook_url="https://discord.example/webhook")
        report = Notifier(cfg).notify("Hello", "World", SAMPLE_EVENT)
        self.assertTrue(report.ok)
        url, payload, headers, _ = post.call_args.args
        self.assertEqual(url, "https://discord.example/webhook")
        data = json.loads(payload.decode("utf-8"))
        self.assertEqual(data["content"], "**Hello**\nWorld")
        self.assertEqual(data["allowed_mentions"], {"parse": []})

    @mock.patch("ontbot.notifier._http_post", return_value=200)
    def test_ntfy_payload_and_token(self, post):
        cfg = make_config(
            console_notify=False,
            ntfy_url="https://ntfy.example/",
            ntfy_topic="ont-alerts",
            ntfy_token="tk_secret",
        )
        report = Notifier(cfg).notify("Hello", "World", SAMPLE_EVENT)
        self.assertTrue(report.ok)
        url, payload, headers, _ = post.call_args.args
        self.assertEqual(url, "https://ntfy.example")
        self.assertEqual(headers["Authorization"], "Bearer tk_secret")
        data = json.loads(payload.decode("utf-8"))
        self.assertEqual(data["topic"], "ont-alerts")
        self.assertEqual(data["title"], "Hello")
        self.assertEqual(data["message"], "World")

    @mock.patch("ontbot.notifier._http_post", return_value=200)
    def test_webhook_payload_and_secret(self, post):
        cfg = make_config(
            console_notify=False,
            webhook_url="https://hooks.example/ont",
            webhook_secret="s3cret",
        )
        report = Notifier(cfg).notify("Hello", "World", SAMPLE_EVENT)
        self.assertTrue(report.ok)
        url, payload, headers, _ = post.call_args.args
        self.assertEqual(url, "https://hooks.example/ont")
        self.assertEqual(headers["X-ONTBot-Secret"], "s3cret")
        data = json.loads(payload.decode("utf-8"))
        self.assertEqual(data["title"], "Hello")
        self.assertEqual(data["message"], "World")
        self.assertEqual(data["event"]["mac"], SAMPLE_EVENT["mac"])
        self.assertEqual(data["text"], "Hello\nWorld")

    @mock.patch("ontbot.notifier._http_post", return_value=204)
    def test_channel_subset_limits_delivery(self, post):
        cfg = make_config(
            console_notify=True,
            discord_webhook_url="https://discord.example/webhook",
        )
        notifier = Notifier(cfg)
        self.assertEqual(notifier.channel_names, ["console", "discord"])
        report = notifier.notify("Hello", "World", SAMPLE_EVENT, channels=["discord"])
        self.assertEqual([r.channel for r in report.results], ["discord"])
        self.assertTrue(report.ok)
        post.assert_called_once()

    def test_channel_failure_does_not_leak_url_and_other_channels_still_run(self):
        cfg = make_config(
            console_notify=True,
            webhook_url="https://hooks.example/secret-token-value",
        )
        notifier = Notifier(cfg)
        with mock.patch(
            "ontbot.notifier._http_post",
            side_effect=urllib.error.HTTPError(cfg.webhook_url, 500, "err", {}, None),
        ):
            report = notifier.notify("Hello", "World", SAMPLE_EVENT)
        self.assertTrue(report.ok)  # console succeeded
        self.assertEqual(report.results[0].channel, "console")
        self.assertTrue(report.results[0].ok)
        failed = report.failed[0]
        self.assertEqual(failed.channel, "webhook")
        self.assertEqual(failed.error, "HTTP 500")
        self.assertNotIn("secret-token", failed.error)

    def test_all_channels_fail(self):
        cfg = make_config(
            console_notify=False,
            discord_webhook_url="https://discord.example/webhook",
        )
        with mock.patch("ontbot.notifier._http_post", return_value=503):
            report = Notifier(cfg).notify("Hello", "World", SAMPLE_EVENT)
        self.assertFalse(report.ok)
        self.assertEqual(report.failed[0].error, "HTTP 503")

    def test_describe_error(self):
        self.assertEqual(_describe_error(TimeoutError("x")), "timeout")
        self.assertEqual(
            _describe_error(urllib.error.URLError("boom")),
            "network error (str)",
        )
        self.assertEqual(_describe_error(ValueError("secret")), "ValueError")


if __name__ == "__main__":
    unittest.main()
