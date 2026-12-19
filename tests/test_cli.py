import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ontbot import __main__ as cli
from ontbot.client import LoginRejected


class FakeClient:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakeService:
    def __init__(self, config):
        self.config = config
        self.client = FakeClient()
        self.handled = []

    def poll_once(self):
        raise LoginRejected("Login was refused: no session cookie")

    def handle_poll_failure(self, exc):
        self.handled.append(exc)


class OnceCommandTests(unittest.TestCase):
    def test_once_failure_records_health_and_returns_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = cli.load_config(
                Path(tmp) / "missing.env",
                environ={
                    "ONT_USERNAME": "u",
                    "ONT_PASSWORD": "p",
                    "STATE_FILE": str(Path(tmp) / "state.json"),
                    "LOG_FILE": "",
                },
            )
            service = FakeService(cfg)
            with mock.patch.object(cli, "OntBotService", return_value=service):
                code = cli.cmd_once(cfg, dry_run=False)
            self.assertEqual(code, 1)
            self.assertEqual(len(service.handled), 1)
            self.assertIsInstance(service.handled[0], LoginRejected)
            self.assertTrue(service.client.closed)


if __name__ == "__main__":
    unittest.main()
