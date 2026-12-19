import json
import tempfile
import unittest
from pathlib import Path

from ontbot.config import ConfigError, load_config, load_env_file


class ConfigTests(unittest.TestCase):
    def _write_env(self, tmp: str, text: str) -> Path:
        path = Path(tmp) / ".env"
        path.write_text(text, encoding="utf-8")
        return path

    def test_minimal_env_and_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._write_env(tmp, "ONT_HOST=192.168.100.1\n")
            cfg = load_config(env, environ={"ONT_USERNAME": "admin", "ONT_PASSWORD": "pw"})
            self.assertEqual(cfg.host, "192.168.100.1")
            self.assertEqual(cfg.port, 80)
            self.assertEqual(cfg.username, "admin")
            self.assertEqual(cfg.password, "pw")
            self.assertEqual(cfg.poll_interval_seconds, 20)
            self.assertEqual(cfg.login_retry_seconds, 300)
            self.assertEqual(cfg.max_backoff_seconds, 300)
            self.assertEqual(cfg.failure_alert_threshold, 3)
            self.assertTrue(cfg.wifi_only)
            self.assertTrue(cfg.online_only)
            self.assertFalse(cfg.alert_on_first_run)
            self.assertFalse(cfg.notify_on_ip_change)
            self.assertTrue(cfg.console_notify)
            self.assertFalse(cfg.windows_toast)
            self.assertEqual(cfg.state_file, Path(tmp) / "state" / "ont_bot_state.json")
            self.assertEqual(cfg.log_file, Path(tmp) / "state" / "ont_bot.log")
            self.assertEqual(cfg.public_summary()["channels"], ["console"])

    def test_process_env_overrides_file_and_summary_hides_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._write_env(
                tmp,
                "ONT_USERNAME=fileuser\nONT_PASSWORD=filepass\nPOLL_INTERVAL_SECONDS=30\n",
            )
            cfg = load_config(
                env,
                environ={
                    "ONT_USERNAME": "envuser",
                    "ONT_PASSWORD": "supersecret",
                    "POLL_INTERVAL_SECONDS": "5",
                    "WINDOWS_TOAST": "true",
                    "TELEGRAM_BOT_TOKEN": "bot-token-123",
                    "TELEGRAM_CHAT_ID": "42",
                    "DISCORD_WEBHOOK_URL": "https://discord.example/hook",
                    "NTFY_TOPIC": "ont-alerts",
                    "WEBHOOK_URL": "https://hooks.example/ont",
                    "WEBHOOK_SECRET": "hook-secret-456",
                },
            )
            self.assertEqual(cfg.username, "envuser")
            self.assertEqual(cfg.password, "supersecret")
            self.assertEqual(cfg.poll_interval_seconds, 5)
            summary = cfg.public_summary()
            self.assertEqual(summary["poll_interval_seconds"], 5)
            self.assertEqual(
                summary["channels"],
                ["console", "windows_toast", "telegram", "discord", "ntfy", "webhook"],
            )
            dumped = json.dumps(summary)
            for secret in ("supersecret", "bot-token-123", "hook-secret-456", "discord.example", "hooks.example"):
                self.assertNotIn(secret, dumped)

    def test_no_channel_enabled_is_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._write_env(tmp, "CONSOLE_NOTIFY=false\n")
            with self.assertRaises(ConfigError):
                load_config(env, environ={"ONT_USERNAME": "u", "ONT_PASSWORD": "p"})

    def test_missing_credentials_is_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._write_env(tmp, "ONT_HOST=192.168.100.1\n")
            with self.assertRaises(ConfigError):
                load_config(env, environ={})
            with self.assertRaises(ConfigError):
                load_config(env, environ={"ONT_USERNAME": "u"})

    def test_validation_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._write_env(tmp, "WIFI_ONLY=maybe\n")
            with self.assertRaises(ConfigError):
                load_config(env, environ={"ONT_USERNAME": "u", "ONT_PASSWORD": "p"})
            env = self._write_env(tmp, "POLL_INTERVAL_SECONDS=1\n")
            with self.assertRaises(ConfigError):
                load_config(env, environ={"ONT_USERNAME": "u", "ONT_PASSWORD": "p"})
            env = self._write_env(tmp, "NTFY_TOKEN=abc\n")
            with self.assertRaises(ConfigError):
                load_config(env, environ={"ONT_USERNAME": "u", "ONT_PASSWORD": "p"})
            env = self._write_env(tmp, "POLL_INTERVAL_SECONDS=60\nMAX_BACKOFF_SECONDS=30\n")
            with self.assertRaises(ConfigError):
                load_config(env, environ={"ONT_USERNAME": "u", "ONT_PASSWORD": "p"})
            env = self._write_env(tmp, "FAILURE_ALERT_THRESHOLD=0\n")
            with self.assertRaises(ConfigError):
                load_config(env, environ={"ONT_USERNAME": "u", "ONT_PASSWORD": "p"})
            env = self._write_env(tmp, "LOGIN_RETRY_SECONDS=1\n")
            with self.assertRaises(ConfigError):
                load_config(env, environ={"ONT_USERNAME": "u", "ONT_PASSWORD": "p"})

    def test_env_file_parser_quotes_comments_and_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text(
                "\n".join(
                    [
                        "# comment",
                        "A=plain value # trailing comment",
                        'B="quoted # not comment"',
                        "C='single quoted'",
                        "export D=exported",
                        'E="line1\\nline2\\t\\"quoted\\""',
                        "F=",
                    ]
                ),
                encoding="utf-8",
            )
            values = load_env_file(path)
            self.assertEqual(values["A"], "plain value")
            self.assertEqual(values["B"], "quoted # not comment")
            self.assertEqual(values["C"], "single quoted")
            self.assertEqual(values["D"], "exported")
            self.assertEqual(values["E"], 'line1\nline2\t"quoted"')
            self.assertEqual(values["F"], "")
            self.assertEqual(load_env_file(Path(tmp) / "missing.env"), {})


if __name__ == "__main__":
    unittest.main()
