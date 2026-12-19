"""Read-only HTTP client for the Huawei ONT web UI API.

Only HTTP GET requests are used for monitoring. Login necessarily performs a
POST to /login.cgi, matching the UI login flow. No configuration-changing
endpoint is ever called by this module.
"""

from __future__ import annotations

import base64
import http.client
import re
import ssl
import urllib.parse
from dataclasses import dataclass

from .parsers import ParseError, parse_dhcp_info, parse_user_dev_info


class OntError(RuntimeError):
    """Base error for ONT communication failures."""


class LoginError(OntError):
    """Raised when login fails or the session cookie is missing."""


class LoginRejected(LoginError):
    """The ONT refused the supplied credentials (no session cookie issued)."""


class LoginPageError(LoginError):
    """The login page or login flow did not look like the expected Huawei UI."""


class OntClient:
    """Small stateful client for the ONT's authenticated web endpoints."""

    DEV_INFO_PATH = "/html/bbsp/common/GetLanUserDevInfo.asp"
    DHCP_INFO_PATH = "/html/bbsp/common/GetLanUserDhcpInfo.asp"

    _LOGIN_TOKEN_RE = re.compile(
        r"GetRandCnt\s*\(\s*\)\s*\{\s*return\s+['\"]([0-9a-fA-F]+)['\"]"
    )

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        port: int = 80,
        scheme: str = "http",
        language: str = "english",
        timeout_seconds: int = 20,
        ssl_verify: bool = True,
    ) -> None:
        self.host = host
        self.port = port
        self.scheme = scheme.lower()
        self.username = username
        self.password = password
        self.language = language or "english"
        self.timeout_seconds = timeout_seconds
        self.ssl_verify = ssl_verify
        self._conn: http.client.HTTPConnection | None = None
        self._cookie: str | None = None
        # Set when a login attempt fails during the current poll so the second
        # data endpoint does not trigger another failed login (which could
        # count toward the ONT's admin login lockout).
        self._login_failure: LoginError | None = None

    # ------------------------------------------------------------------ HTTP
    def _connect(self) -> None:
        if self._conn is not None:
            return
        if self.scheme == "https":
            context = ssl.create_default_context()
            if not self.ssl_verify:
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
            self._conn = http.client.HTTPSConnection(
                self.host, self.port, timeout=self.timeout_seconds, context=context
            )
        else:
            self._conn = http.client.HTTPConnection(
                self.host, self.port, timeout=self.timeout_seconds
            )

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def _origin(self) -> str:
        return f"{self.scheme}://{self.host}:{self.port}"

    def _raw_request(
        self,
        method: str,
        path: str,
        body: bytes | str | None = None,
        headers: dict[str, str] | None = None,
        cookie: str | None = None,
        include_session_cookie: bool = True,
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        request_headers: dict[str, str] = {
            "User-Agent": "ONTBot/1.0 (read-only monitor)",
            "Accept": "*/*",
            "Referer": f"{self._origin()}/",
        }
        if headers:
            request_headers.update(headers)
        if include_session_cookie and cookie is None:
            cookie = self._cookie
        if cookie:
            request_headers["Cookie"] = cookie
        if isinstance(body, str):
            body = body.encode("utf-8")

        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                self._connect()
                assert self._conn is not None
                self._conn.request(method, path, body=body, headers=request_headers)
                response = self._conn.getresponse()
                data = response.read()
                response_headers = response.getheaders()
                return response.status, response_headers, data
            except Exception as exc:  # connection reset, timeout, etc.
                last_exc = exc
                self.close()
                if attempt == 1:
                    break
        raise OntError(f"ONT request failed ({type(last_exc).__name__})") from last_exc

    # ----------------------------------------------------------------- login
    def login(self) -> None:
        """Log in and store the session cookie required by data endpoints.

        Any failure is remembered in ``_login_failure`` for the rest of the
        current poll so the second data endpoint does not make another login
        attempt with the same rejected credentials.
        """
        try:
            status, _, data = self._raw_request(
                "GET", "/", include_session_cookie=False, cookie=None
            )
            text = data.decode("utf-8", errors="ignore")
            if status != 200:
                raise LoginPageError(f"Login page returned HTTP {status}")
            match = self._LOGIN_TOKEN_RE.search(text)
            if not match:
                raise LoginPageError(
                    "Could not find GetRandCnt() login token on login page "
                    "(unexpected page, redirect or firmware?)"
                )
            login_token = match.group(1)

            body_cookie = f"Cookie=body:Language:{self.language}:id=-1"
            password_b64 = base64.b64encode(self.password.encode("utf-8")).decode("ascii")
            body = urllib.parse.urlencode(
                {
                    "UserName": self.username,
                    "PassWord": password_b64,
                    "x.X_HW_Token": login_token,
                }
            )
            status, headers, data = self._raw_request(
                "POST",
                "/login.cgi",
                body=body,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Origin": self._origin(),
                    "Cookie": body_cookie,
                },
                cookie=body_cookie,
                include_session_cookie=False,
            )
            if status != 200:
                raise LoginError(f"Login request returned HTTP {status}")

            session_cookie: str | None = None
            for name, value in headers:
                if name.lower() == "set-cookie":
                    first = value.split(";", 1)[0].strip()
                    if first.startswith("Cookie=") and "sid=" in first:
                        session_cookie = first
                        break
            if not session_cookie:
                raise LoginRejected(
                    "Login was refused: no session cookie "
                    "(check ONT_USERNAME/ONT_PASSWORD, or the admin account may be locked)"
                )
        except LoginError as exc:
            self._login_failure = exc
            raise
        self._cookie = session_cookie
        self._login_failure = None

    def ensure_login(self) -> None:
        if not self._cookie:
            self.login()

    # ------------------------------------------------------------------ data
    @staticmethod
    def _looks_like_login_html(text: str) -> bool:
        stripped = text.lstrip("\ufeff \t\r\n")
        if not stripped.startswith("<"):
            return False
        head = stripped[:6000].lower()
        return (
            "getrandcnt" in head
            or "login.cgi" in head
            or "<title>waiting" in head
            or "login.asp" in head
            or ("<html" in head and "<title>" in head and "password" in head)
        )

    def get_data(self, path: str) -> str:
        """GET a read-only data endpoint, re-authenticating once if needed."""
        status, _, data = self._raw_request("GET", path)
        text = data.decode("utf-8", errors="replace").lstrip("\ufeff")
        if status != 200 or self._looks_like_login_html(text):
            # Session likely expired; re-authenticate and retry exactly once.
            # If a login already failed earlier in this poll, do not send
            # another login attempt for the second endpoint.
            if self._login_failure is not None:
                raise self._login_failure
            self.login()
            status, _, data = self._raw_request("GET", path)
            text = data.decode("utf-8", errors="replace").lstrip("\ufeff")
            if status != 200:
                raise OntError(f"Data endpoint {path} returned HTTP {status}")
            if self._looks_like_login_html(text):
                raise LoginError(
                    f"Data endpoint {path} returned login page even after re-authentication"
                )
        return text

    def fetch_client_snapshot(self) -> tuple[list, list, bool, bool]:
        """Fetch and parse both client data endpoints.

        Returns (devices, leases, device_info_ok, dhcp_info_ok). Individual
        endpoint failures are tolerated; callers can fall back to the other
        endpoint. Raises OntError only if both endpoints fail.
        """
        devices: list = []
        leases: list = []
        device_ok = False
        dhcp_ok = False
        errors: list[str] = []
        self._login_failure = None

        # Authenticate once up front. A failed login makes both data endpoints
        # fail, so raise the specific error immediately instead of trying to
        # log in again for each endpoint.
        self.ensure_login()

        try:
            devices = parse_user_dev_info(self.get_data(self.DEV_INFO_PATH))
            device_ok = True
        except (OntError, ParseError, OSError) as exc:
            errors.append(f"device info: {exc}")

        try:
            leases = parse_dhcp_info(self.get_data(self.DHCP_INFO_PATH))
            dhcp_ok = True
        except (OntError, ParseError, OSError) as exc:
            errors.append(f"DHCP info: {exc}")

        if self._login_failure is not None:
            # Preserve LoginError classification for backoff/alerting even if
            # the failure happened while re-authenticating mid-poll.
            raise self._login_failure
        if not device_ok and not dhcp_ok:
            raise OntError("Both client data endpoints failed: " + "; ".join(errors))
        return devices, leases, device_ok, dhcp_ok
