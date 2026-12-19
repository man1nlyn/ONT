"""Parsers for the JS-like data returned by the Huawei ONT web UI.

The ONT data endpoints return JavaScript statements such as:

    new Array(new stAssociatedDevice("...", "...", ...), null);

or constructor calls:

    new USERDevice("...", "192.168.100.50", "AA:BB:CC:DD:EE:01", ...);

This module parses those calls without executing JavaScript.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass


class ParseError(ValueError):
    """Raised when a response cannot be parsed."""


_CTOR_CACHE: dict[str, re.Pattern[str]] = {}


def _js_unescape(value: str) -> str:
    """Decode common JavaScript string escapes (\\xNN, \\uNNNN, etc.)."""
    out: list[str] = []
    i = 0
    length = len(value)
    simple = {
        "n": "\n",
        "r": "\r",
        "t": "\t",
        "b": "\b",
        "f": "\f",
        "v": "\v",
        "0": "\0",
        "\\": "\\",
        "'": "'",
        '"': '"',
        "/": "/",
    }
    while i < length:
        ch = value[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        if i + 1 >= length:
            out.append("\\")
            break
        nxt = value[i + 1]
        if nxt == "x" and i + 3 < length and re.fullmatch(r"[0-9a-fA-F]{2}", value[i + 2 : i + 4]):
            out.append(chr(int(value[i + 2 : i + 4], 16)))
            i += 4
        elif nxt == "u" and i + 5 < length and re.fullmatch(r"[0-9a-fA-F]{4}", value[i + 2 : i + 6]):
            out.append(chr(int(value[i + 2 : i + 6], 16)))
            i += 6
        elif nxt in simple:
            out.append(simple[nxt])
            i += 2
        else:
            out.append(nxt)
            i += 2
    return "".join(out)


def _split_top_level_arguments(inner: str) -> list[str]:
    args: list[str] = []
    current: list[str] = []
    depth = 0
    quote: str | None = None
    escaped = False

    for ch in inner:
        if quote is not None:
            current.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue

        if ch in {"'", '"'}:
            quote = ch
            current.append(ch)
        elif ch in "([{":
            depth += 1
            current.append(ch)
        elif ch in ")]}":
            depth -= 1
            current.append(ch)
        elif ch == "," and depth == 0:
            args.append("".join(current).strip())
            current = []
        else:
            current.append(ch)

    tail = "".join(current).strip()
    if tail:
        args.append(tail)
    return args


def _decode_argument(arg: str) -> str | None:
    """Decode one constructor argument. Returns None for literal null/undefined."""
    text = arg.strip()
    if text in {"null", "undefined"}:
        return None
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        return _js_unescape(text[1:-1])
    # Numeric/boolean literal used by newer firmware variants.
    return text


def parse_new_objects(text: str, constructor_name: str) -> list[list[str | None]]:
    """Return arguments of every `new <constructor_name>(...)` call found in text.

    Handles nested parentheses inside string arguments and escaped quotes.
    `null` entries in arrays are ignored because they are not constructor calls.
    """
    pattern = _CTOR_CACHE.get(constructor_name)
    if pattern is None:
        pattern = re.compile(r"\bnew\s+" + re.escape(constructor_name) + r"\s*\(")
        _CTOR_CACHE[constructor_name] = pattern

    results: list[list[str | None]] = []
    for match in pattern.finditer(text):
        i = match.end()
        depth = 1
        quote: str | None = None
        escaped = False
        start = i
        length = len(text)
        while i < length and depth > 0:
            ch = text[i]
            if quote is not None:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == quote:
                    quote = None
            else:
                if ch in {"'", '"'}:
                    quote = ch
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
            i += 1
        if depth != 0:
            raise ParseError(f"Unterminated new {constructor_name}(...) call")
        inner = text[start : i - 1]
        args = [_decode_argument(a) for a in _split_top_level_arguments(inner)]
        results.append(args)
    return results


_MAC_RE = re.compile(r"^[0-9a-f]{2}(?::[0-9a-f]{2}){5}$")


def normalize_mac(value: str | None) -> str:
    """Normalize a MAC address to lowercase colon-separated form, or return ''."""
    if not value:
        return ""
    text = str(value).strip().replace("-", ":").lower()
    if _MAC_RE.fullmatch(text):
        return text
    return ""


def normalize_ip(value: str | None) -> str:
    """Return canonical IP text if value is a valid IP address, else ''."""
    if not value:
        return ""
    text = str(value).strip()
    if not text or text == "--":
        return ""
    try:
        # Handle IPv6 zone ids if present.
        addr = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return ""
    return str(addr)


def _clean(value: str | None) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if text in {"--", "null", "undefined"}:
        return ""
    return text


def _parse_int_or_none(value: str | None) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return None


@dataclass(frozen=True)
class UserDeviceRecord:
    """One entry from /html/bbsp/common/GetLanUserDevInfo.asp.

    Constructor signature:
      USERDevice(Domain, IpAddr, MacAddr, Port, IpType, DevType, DevStatus,
                 PortType, Time, HostName, IPv4Enabled, IPv6Enabled, DeviceType)
    """

    domain: str
    ip: str
    mac: str
    port: str
    ip_type: str
    dev_type: str
    status: str
    port_type: str
    time: str
    hostname: str
    ipv4_enabled: str
    ipv6_enabled: str
    device_type: str

    @property
    def is_wifi(self) -> bool:
        port_type = self.port_type.strip().upper()
        port = self.port.strip().upper()
        return port_type in {"WIFI", "WLAN", "802.11"} or port.startswith("SSID")

    @property
    def is_dhcp(self) -> bool:
        return self.ip_type.strip().upper() == "DHCP" and bool(self.ip)

    @property
    def is_online(self) -> bool:
        return self.status.strip().lower() == "online"


@dataclass(frozen=True)
class DhcpLeaseRecord:
    """One entry from /html/bbsp/common/GetLanUserDhcpInfo.asp.

    Constructor signature:
      DHCPInfo(domain, name, ip, mac, remaintime, devtype, interfacetype,
               AddressSource)
    Note: `devtype` here carries the client vendor/OS class, while
    `interfacetype` is the link type (e.g. 802.11 or Ethernet).
    """

    domain: str
    hostname: str
    ip: str
    mac: str
    lease_remaining_raw: str
    vendor_class: str
    interface_type: str
    address_source: str

    @property
    def lease_remaining_seconds(self) -> int | None:
        return _parse_int_or_none(self.lease_remaining_raw)

    @property
    def is_wifi(self) -> bool:
        itype = self.interface_type.strip().lower()
        return (
            itype.startswith("802.11")
            or itype in {"wifi", "wlan"}
            or "wlan" in itype
        )

    @property
    def is_dhcp(self) -> bool:
        return self.address_source.strip().upper() == "DHCP" and bool(self.ip)


@dataclass(frozen=True)
class AssociatedDeviceRecord:
    """One entry from /html/amp/wlaninfo/getassociateddeviceinfo.asp."""

    domain: str
    mac: str
    uptime: str
    rx_rate: str
    tx_rate: str
    rssi: str
    noise: str
    snr: str
    signal_quality: str
    working_mode: str
    wmm_status: str
    ps_mode: str


def parse_user_dev_info(text: str) -> list[UserDeviceRecord]:
    """Parse GetLanUserDevInfo.asp response into records.

    Raises ParseError if the response does not look like the ONT device-list
    payload at all (e.g. an unexpected HTML/maintenance page returned with
    HTTP 200), so an unparseable page is not mistaken for "zero clients".
    """
    if "USERDevice" not in text and "UserDevinfo" not in text:
        raise ParseError("Unexpected GetLanUserDevInfo response (USERDevice data not found)")
    records: list[UserDeviceRecord] = []
    for args in parse_new_objects(text, "USERDevice"):
        if len(args) < 13:
            continue
        values = ["" if a is None else str(a) for a in args[:13]]
        records.append(
            UserDeviceRecord(
                domain=values[0],
                ip=normalize_ip(values[1]),
                mac=normalize_mac(values[2]),
                port=_clean(values[3]),
                ip_type=_clean(values[4]),
                dev_type=_clean(values[5]),
                status=_clean(values[6]),
                port_type=_clean(values[7]),
                time=_clean(values[8]),
                hostname=_clean(values[9]),
                ipv4_enabled=_clean(values[10]),
                ipv6_enabled=_clean(values[11]),
                device_type=_clean(values[12]),
            )
        )
    return records


def parse_dhcp_info(text: str) -> list[DhcpLeaseRecord]:
    """Parse GetLanUserDhcpInfo.asp response into records.

    Raises ParseError if the response does not look like the ONT DHCP-list
    payload at all, so an unexpected page is not mistaken for "no leases".
    """
    if "DHCPInfo" not in text and "UserDhcpinfo" not in text:
        raise ParseError("Unexpected GetLanUserDhcpInfo response (DHCPInfo data not found)")
    records: list[DhcpLeaseRecord] = []
    for args in parse_new_objects(text, "DHCPInfo"):
        if len(args) < 8:
            continue
        values = ["" if a is None else str(a) for a in args[:8]]
        records.append(
            DhcpLeaseRecord(
                domain=values[0],
                hostname=_clean(values[1]),
                ip=normalize_ip(values[2]),
                mac=normalize_mac(values[3]),
                lease_remaining_raw=_clean(values[4]),
                vendor_class=_clean(values[5]),
                interface_type=_clean(values[6]),
                address_source=_clean(values[7]),
            )
        )
    return records


def parse_associated_devices(text: str) -> list[AssociatedDeviceRecord]:
    """Parse getassociateddeviceinfo.asp response into records."""
    records: list[AssociatedDeviceRecord] = []
    for args in parse_new_objects(text, "stAssociatedDevice"):
        if len(args) < 12:
            continue
        values = ["" if a is None else str(a) for a in args[:12]]
        records.append(
            AssociatedDeviceRecord(
                domain=values[0],
                mac=normalize_mac(values[1]),
                uptime=_clean(values[2]),
                rx_rate=_clean(values[3]),
                tx_rate=_clean(values[4]),
                rssi=_clean(values[5]),
                noise=_clean(values[6]),
                snr=_clean(values[7]),
                signal_quality=_clean(values[8]),
                working_mode=_clean(values[9]),
                wmm_status=_clean(values[10]),
                ps_mode=_clean(values[11]),
            )
        )
    return records
