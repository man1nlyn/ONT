import unittest

from ontbot.parsers import (
    ParseError,
    normalize_ip,
    normalize_mac,
    parse_associated_devices,
    parse_dhcp_info,
    parse_new_objects,
    parse_user_dev_info,
)


class ParserTests(unittest.TestCase):
    def test_parse_user_dev_info_with_js_escapes(self):
        text = (
            "\ufefffunction USERDevice(Domain,IpAddr,MacAddr,Port,IpType,DevType,"
            "DevStatus,PortType,Time,HostName,IPv4Enabled,IPv6Enabled,DeviceType) {}\n"
            'var UserDevinfo = new Array('
            'new USERDevice("InternetGatewayDevice.LANDevice\\x2e1\\x2eX_HW_UserDev\\x2e1",'
            '"192.168.100.50","AA\\x3aBB\\x3aCC\\x3aDD\\x3aEE\\x3a01","SSID1","DHCP",'
            '"android-dhcp-15","Online","WIFI","0:39","Pixel 8 (living room)","1","1","0"),'
            'new USERDevice("InternetGatewayDevice.LANDevice.1.X_HW_UserDev.2",'
            '"192.168.100.51","aa:bb:cc:dd:ee:02","LAN1","DHCP","","Offline","ETH",'
            '"1:02","--","1","0","0"),'
            "null);"
        )
        records = parse_user_dev_info(text)
        self.assertEqual(len(records), 2)

        first = records[0]
        self.assertEqual(first.domain, "InternetGatewayDevice.LANDevice.1.X_HW_UserDev.1")
        self.assertEqual(first.ip, "192.168.100.50")
        self.assertEqual(first.mac, "aa:bb:cc:dd:ee:01")
        self.assertEqual(first.port, "SSID1")
        self.assertEqual(first.ip_type, "DHCP")
        self.assertEqual(first.dev_type, "android-dhcp-15")
        self.assertEqual(first.status, "Online")
        self.assertEqual(first.port_type, "WIFI")
        self.assertEqual(first.hostname, "Pixel 8 (living room)")
        self.assertTrue(first.is_wifi)
        self.assertTrue(first.is_dhcp)
        self.assertTrue(first.is_online)

        second = records[1]
        self.assertEqual(second.mac, "aa:bb:cc:dd:ee:02")
        self.assertEqual(second.hostname, "")
        self.assertFalse(second.is_wifi)
        self.assertFalse(second.is_online)

    def test_parse_dhcp_info(self):
        text = (
            "function DHCPInfo(domain,name,ip,mac,remaintime,devtype,interfacetype,AddressSource) {}\n"
            'var a = new Array('
            'new DHCPInfo("InternetGatewayDevice.LANDevice.1.Hosts.Host.1","Pixel 8",'
            '"192.168.100.50","aa:bb:cc:dd:ee:01","55495","android-dhcp-15","802.11","DHCP"),'
            'new DHCPInfo("InternetGatewayDevice.LANDevice.1.Hosts.Host.2","--",'
            '"192.168.100.51","aa:bb:cc:dd:ee:02","1234","MSFT 5.0","Ethernet","DHCP"),'
            'new DHCPInfo("InternetGatewayDevice.LANDevice.1.Hosts.Host.3","tablet",'
            '"192.168.100.52","aa:bb:cc:dd:ee:03","0","","802.11","Static"),'
            "null);"
        )
        leases = parse_dhcp_info(text)
        self.assertEqual(len(leases), 3)

        wifi = leases[0]
        self.assertEqual(wifi.hostname, "Pixel 8")
        self.assertEqual(wifi.ip, "192.168.100.50")
        self.assertEqual(wifi.mac, "aa:bb:cc:dd:ee:01")
        self.assertEqual(wifi.lease_remaining_seconds, 55495)
        self.assertEqual(wifi.vendor_class, "android-dhcp-15")
        self.assertEqual(wifi.interface_type, "802.11")
        self.assertTrue(wifi.is_wifi)
        self.assertTrue(wifi.is_dhcp)

        eth = leases[1]
        self.assertEqual(eth.hostname, "")
        self.assertFalse(eth.is_wifi)
        self.assertTrue(eth.is_dhcp)

        static = leases[2]
        self.assertFalse(static.is_dhcp)

    def test_string_with_parentheses_quotes_and_escapes(self):
        text = (
            'new Thing("Bob\\"s (phone)","line\\nbreak","\\x41\\x42","colon\\x3a"), null;'
        )
        objects = parse_new_objects(text, "Thing")
        self.assertEqual(len(objects), 1)
        self.assertEqual(objects[0], ['Bob"s (phone)', "line\nbreak", "AB", "colon:"])

    def test_empty_but_valid_payloads_return_empty_lists(self):
        devices_text = (
            "function USERDevice(Domain,IpAddr,MacAddr,Port,IpType,DevType,"
            "DevStatus,PortType,Time,HostName,IPv4Enabled,IPv6Enabled,DeviceType) {}\n"
            "var UserDevinfo = new Array(null);"
        )
        dhcp_text = (
            "function DHCPInfo(domain,name,ip,mac,remaintime,devtype,interfacetype,AddressSource) {}\n"
            "var UserDhcpinfo = new Array(null);"
        )
        self.assertEqual(parse_user_dev_info(devices_text), [])
        self.assertEqual(parse_dhcp_info(dhcp_text), [])

    def test_unexpected_page_raises_parse_error(self):
        with self.assertRaises(ParseError):
            parse_user_dev_info("<html><body>maintenance</body></html>")
        with self.assertRaises(ParseError):
            parse_user_dev_info('{"error": "session expired"}')
        with self.assertRaises(ParseError):
            parse_dhcp_info("<html><body>maintenance</body></html>")

    def test_unterminated_call_raises(self):
        with self.assertRaises(ParseError):
            parse_new_objects('new Thing("abc", "def"', "Thing")

    def test_parse_associated_devices(self):
        text = (
            'new Array(new stAssociatedDevice("InternetGatewayDevice.LANDevice\\x2e1\\x2e'
            'WLANConfiguration\\x2e1\\x2eAssociatedDevice\\x2e1","F8\\x3aCE\\x3a07\\x3a07'
            '\\x3a4D\\x3a2C","72940","72","72","\\x2d43","\\x2d90","47","51","11n",'
            '"4294967295","0"),null);'
        )
        devices = parse_associated_devices(text)
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0].mac, "f8:ce:07:07:4d:2c")
        self.assertEqual(devices[0].rssi, "-43")
        self.assertEqual(devices[0].working_mode, "11n")

    def test_normalizers(self):
        self.assertEqual(normalize_mac("AA-BB-CC-DD-EE-FF"), "aa:bb:cc:dd:ee:ff")
        self.assertEqual(normalize_mac("not-a-mac"), "")
        self.assertEqual(normalize_mac(None), "")
        self.assertEqual(normalize_ip("192.168.100.50"), "192.168.100.50")
        self.assertEqual(normalize_ip("--"), "")
        self.assertEqual(normalize_ip("2001:db8::1"), "2001:db8::1")
        self.assertEqual(normalize_ip("999.1.1.1"), "")


if __name__ == "__main__":
    unittest.main()
