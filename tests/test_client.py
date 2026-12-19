import unittest

from ontbot.client import (
    LoginError,
    LoginPageError,
    LoginRejected,
    OntClient,
    OntError,
)

LOGIN_HTML = (
    b"<html><head><script>function GetRandCnt(){return 'abc123';}</script></head></html>"
)
LOGIN_OK = (
    200,
    [("Set-Cookie", "Cookie=sid=deadbeef:Language:english:id=1; path=/")],
    b"ok",
)
DEV_DATA = (
    b'var UserDevinfo = new Array(new USERDevice('
    b'"InternetGatewayDevice.LANDevice.1.X_HW_UserDev.1",'
    b'"192.168.100.50","aa:bb:cc:dd:ee:01","SSID1","DHCP",'
    b'"android-dhcp-15","Online","WIFI","0:39","phone","1","1","0"), null);'
)
DHCP_DATA = (
    b"var a = new Array(new DHCPInfo("
    b'"InternetGatewayDevice.LANDevice.1.Hosts.Host.1","phone",'
    b'"192.168.100.50","aa:bb:cc:dd:ee:01","3600","android-dhcp-15",'
    b'"802.11","DHCP"), null);'
)


class ScriptedClient(OntClient):
    """OntClient whose HTTP calls return scripted responses/exceptions."""

    def __init__(self, responses):
        super().__init__(host="192.168.100.1", username="u", password="p")
        self.responses = {key: list(value) for key, value in responses.items()}
        self.requests = []

    def _raw_request(
        self,
        method,
        path,
        body=None,
        headers=None,
        cookie=None,
        include_session_cookie=True,
    ):
        self.requests.append((method, path))
        queue = self.responses.get((method, path))
        if not queue:
            raise AssertionError(f"unexpected request {method} {path}")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def count(self, method, path):
        return sum(1 for m, p in self.requests if m == method and p == path)


class LoginFailureTests(unittest.TestCase):
    def test_refused_login_tries_once_and_raises_login_rejected(self):
        client = ScriptedClient(
            {
                ("GET", "/"): [(200, [], LOGIN_HTML)],
                ("POST", "/login.cgi"): [(200, [], b"error")],
            }
        )
        with self.assertRaises(LoginRejected) as ctx:
            client.fetch_client_snapshot()
        self.assertIsInstance(ctx.exception, LoginError)
        self.assertIn("refused", str(ctx.exception))
        self.assertEqual(client.count("POST", "/login.cgi"), 1)
        self.assertEqual(client.count("GET", "/"), 1)

    def test_missing_token_raises_login_page_error(self):
        client = ScriptedClient({("GET", "/"): [(200, [], b"<html>maintenance</html>")]})
        with self.assertRaises(LoginPageError):
            client.fetch_client_snapshot()
        self.assertEqual(client.count("POST", "/login.cgi"), 0)

    def test_login_page_http_error_raises_login_page_error(self):
        client = ScriptedClient({("GET", "/"): [(503, [], b"busy")]})
        with self.assertRaises(LoginPageError) as ctx:
            client.fetch_client_snapshot()
        self.assertIn("503", str(ctx.exception))

    def test_login_transport_failure_is_ont_error_not_login_error(self):
        client = ScriptedClient(
            {
                ("GET", "/"): [
                    OntError("ONT request failed (ConnectionRefusedError)")
                ]
            }
        )
        with self.assertRaises(OntError) as ctx:
            client.fetch_client_snapshot()
        self.assertNotIsInstance(ctx.exception, LoginError)

    def test_happy_path_logs_in_once_and_fetches_both_endpoints(self):
        client = ScriptedClient(
            {
                ("GET", "/"): [(200, [], LOGIN_HTML)],
                ("POST", "/login.cgi"): [LOGIN_OK],
                ("GET", OntClient.DEV_INFO_PATH): [(200, [], DEV_DATA)],
                ("GET", OntClient.DHCP_INFO_PATH): [(200, [], DHCP_DATA)],
            }
        )
        devices, leases, dev_ok, dhcp_ok = client.fetch_client_snapshot()
        self.assertTrue(dev_ok)
        self.assertTrue(dhcp_ok)
        self.assertEqual(len(devices), 1)
        self.assertEqual(len(leases), 1)
        self.assertEqual(client.count("POST", "/login.cgi"), 1)
        self.assertEqual(client.count("GET", "/"), 1)

    def test_expired_session_reauthenticates_mid_poll(self):
        client = ScriptedClient(
            {
                ("GET", OntClient.DEV_INFO_PATH): [
                    (200, [], LOGIN_HTML),
                    (200, [], DEV_DATA),
                ],
                ("GET", "/"): [(200, [], LOGIN_HTML)],
                ("POST", "/login.cgi"): [LOGIN_OK],
                ("GET", OntClient.DHCP_INFO_PATH): [(200, [], DHCP_DATA)],
            }
        )
        client._cookie = "Cookie=sid=expired:Language:english:id=1"
        devices, leases, dev_ok, dhcp_ok = client.fetch_client_snapshot()
        self.assertTrue(dev_ok)
        self.assertTrue(dhcp_ok)
        self.assertEqual(len(devices), 1)
        self.assertEqual(len(leases), 1)
        self.assertEqual(client.count("POST", "/login.cgi"), 1)
        self.assertIn("sid=", client._cookie or "")

    def test_failed_reauth_mid_poll_tries_login_only_once(self):
        client = ScriptedClient(
            {
                ("GET", OntClient.DEV_INFO_PATH): [(200, [], LOGIN_HTML)],
                ("GET", OntClient.DHCP_INFO_PATH): [(200, [], LOGIN_HTML)],
                ("GET", "/"): [(200, [], LOGIN_HTML)],
                ("POST", "/login.cgi"): [(200, [], b"error")],
            }
        )
        client._cookie = "Cookie=sid=expired:Language:english:id=1"
        with self.assertRaises(LoginRejected):
            client.fetch_client_snapshot()
        self.assertEqual(client.count("POST", "/login.cgi"), 1)
        self.assertEqual(client.count("GET", "/"), 1)

    def test_both_endpoints_unparseable_is_ont_error(self):
        client = ScriptedClient(
            {
                ("GET", "/"): [(200, [], LOGIN_HTML)],
                ("POST", "/login.cgi"): [LOGIN_OK],
                ("GET", OntClient.DEV_INFO_PATH): [(200, [], b"<html>oops")],
                ("GET", OntClient.DHCP_INFO_PATH): [(200, [], b"<html>oops")],
            }
        )
        with self.assertRaises(OntError) as ctx:
            client.fetch_client_snapshot()
        self.assertNotIsInstance(ctx.exception, LoginError)
        self.assertIn("Both client data endpoints failed", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
