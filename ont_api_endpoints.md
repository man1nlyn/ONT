# Huawei EG8141A5 ONT Web UI — API Endpoint Catalog

**Device / firmware:** Huawei EG8141A5, `APPVersion 1.1.1.1` — base URL `http://192.168.100.1`

**Collection date:** 2026-12-19  
**Method:** authenticated crawl of the complete menu tree and all linked pages/scripts, string extraction for endpoint references, then safe read-only HTTP verification. State-changing endpoints were documented from JavaScript but **not called**. No credentials, keys, serial numbers, MAC addresses or other device secrets are reproduced here.

## Summary

| Class | Count | Notes |
|---|---:|---|
| Canonical `.cgi` endpoints | 162 | Session, generic helpers, and per-feature configuration/action endpoints. All state-changing calls are POST. |
| Read-only `.asp` data endpoints | 62 | Return JS variables/constructors, JSON-like data, raw status or small text; all returned HTTP 200 in read-only probes. |
| UI pages (HTTP 200) | 105 | Menu/sub-pages, frame helpers, login/refresh pages; inventoried in the JSON file. |
| Menu entries / unique menu pages | 80 / 69 | From `/asp/getMenuArray.asp`. |
| Referenced but 404 on this firmware | 17 | Excluded from active counts; listed in the appendix. |

Machine-readable version: `ont_api_endpoints.json` (includes every observed query pattern, source page, and the full menu/UI/404 inventories).

## 1. Authentication, session and tokens

1. **Load login page:** `GET /` (or `/login.asp`). The page JavaScript computes/provides the login token via `GetRandCnt()`.
2. **Log in:** `POST /login.cgi` with header `Cookie: Cookie=body:Language:english:id=-1` and form body:
   - `UserName=<username>`
   - `PassWord=<base64(password)>`
   - `x.X_HW_Token=<token from GetRandCnt()>`
3. **Session cookie:** response sets `Cookie: Cookie=sid=<64 hex chars>:Language:english:id=1`. Send this `Cookie` header on every authenticated request. Sessions expire; if a data endpoint returns the login/waiting HTML instead of data, log in again.
4. **Per-page CSRF token:** authenticated pages contain `<input type="hidden" name="onttoken" id="hwonttoken" value="<32 hex chars>">`; the main page exposes `MainPageToken`. Provide it as `x.X_HW_Token=<onttoken>` in POST bodies for mutating CGIs and for `/getajax.cgi`.
5. **Logout:** `POST /logout.cgi?RequestFile=html/logout.html` (not called). `GET /refresh.asp` and `/html/ssmp/common/refreshTime.asp` act as session keepalive; `refreshTime.asp` returns `1` for a live session.

## 2. Generic CGI conventions

- **POST only for mutations.** The UI uses hidden POST forms (`webSubmitForm`) or `$.ajax({type:"POST"})`. Uploads use `multipart/form-data` (`cfgfileupload.cgi`, `Firmwareupload.cgi`, `websslcert.cgi`).
- **Object path aliases in the query string.** `x`, `y`, `z`, `w`, `o` (and `m`, `n`, `j`, `k`, `r` on WAN add; `GROUP_a_x`, `GROUP_a_y` for grouped WAN config) each identify a TR-069/`InternetGatewayDevice...` object path. Posted parameters are prefixed with the same alias: e.g. query `x=InternetGatewayDevice.X_HW_Security`, body `x.X_HW_FirewallLevel=...&x.X_HW_Token=...`.
- **`RequestFile`** tells the CGI which page to redirect/refresh after the action, or selects the context template for `/getajax.cgi`. It is also common on download endpoints to name the originating page.
- **Special query selectors:** `FileType` (`flowlog`, `wifilog`, `log`, `debuglog`, `fault`, `config`, `image`), `RUNSTATE_FLAG` (diagnostic state), `vagIndex` (VoIP voice index), `freq` (`2G`/`5G`, WPS), `WANNAME` (WAN helpers).
- **Responses:** page fragments or JSON-like text; AJAX setters commonly check for `{"result": 0}`. `/getajax.cgi` returns hex-escaped JSON text, e.g. `\x7b\x20"MACCheck2G"\x3a\x20"0"\x2c\x20"result"\x3a\x200\x20\x7d`.
- **Generic helpers:**

| Endpoint | Method | Purpose and verified behaviour |
|---|---|---|
| `/getajax.cgi` | POST | Read leaves of one or more objects. Query `x=<ObjectPath>&RequestFile=<page>`; body `Leaf1&Leaf2&...&x.X_HW_Token=<onttoken>`. Verified with `WifiGlobleParam`: returned `{ "MACCheck2G": "0", "MACCheck5G": "0", "result": 0 }` (hex-escaped). Without `RequestFile` returned `{ "result": 1 }`; with a bad token returned HTML login/waiting page. |
| `/complexajax.cgi` | POST | Generic multi-object AJAX/delete helper. Observed call: `?&Del_w=<TR-069 path>` with empty body + `x.X_HW_Token` (delete DHCP conditional pool `.2`). |
| `/smartguide.cgi` | POST | Configuration-wizard bootstrap/guide action, e.g. `?1=1&RequestFile=index.asp`. |
| `/cgi-bin/gdipupdt.cgi` | configured URL | Default DDNS provider update URL stored in DDNS settings; not invoked by the local UI during normal browsing. |

## 3. Canonical `.cgi` endpoints (162)

Unless noted, **Method = POST**, authentication = **session cookie**, and mutating calls require **`x.X_HW_Token=<onttoken>`** in the body. The *Observed query / object hints* column shows literal query patterns extracted from the UI JavaScript; where the UI builds the path dynamically, the typical alias pattern is noted.

### Session & generic (6)

| Endpoint | Purpose | Observed query / object hints |
|---|---|---|
| `/cgi-bin/gdipupdt.cgi` *(configured URL, not called by UI)* | Default DDNS provider update URL stored in DDNS configuration (e.g. no-ip/other provider); frontend sets it as an address field and does not call it during normal UI browsing. | Not called by UI JS; appears as value of SaltAddress/DDNS update URL |
| `/complexajax.cgi` | Generic multi-object / AJAX delete operation used when a complex object (e.g. a DHCP conditional pool) must be removed. | `Del_w=<TR-069 path>`, `RequestFile` optional; POST body + `x.X_HW_Token` |
| `/getajax.cgi` | Generic read-only object/leaf query used by HwAjaxGetPara(). Returns hex-escaped JSON of requested leaves plus `result`. | query: `x=<ObjectPath>&RequestFile=<page>`; body: `Leaf1&Leaf2&...&x.X_HW_Token=<onttoken>`; verified: missing `RequestFile` -> `{ "result": 1 }`, valid request -> `{ "leaf": "value", ..., "result": 0 }` |
| `/login.cgi` | Authenticate and create a web session (UserName + base64 PassWord + login token). | `UserName`, `PassWord` (base64), `x.X_HW_Token=<GetRandCnt()>`; cookie `Cookie=body:Language:english:id=-1` |
| `/logout.cgi` | Destroy the current web session and redirect to the login page. | `RequestFile=html/logout.html` |
| `/smartguide.cgi` | Configuration-wizard bootstrap/guide action (initial setup or WAN guide flow). | `1=1&RequestFile=index.asp` or `RequestFile=CustomApp/adminguideframe.asp` |

### WLAN / WiFi / ONT / Optical (12)

| Endpoint | Purpose | Observed query / object hints |
|---|---|---|
| `/html/amp/network/set.cgi` | Generic AMP network configuration submit shared by WLAN, WLAN schedule and WiFi coverage pages. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/amp/ontauth/set.cgi` | Configure ONT authentication / registration password or XGPON auth parameters. | `x=InternetGatewayDevice.DeviceInfo`, optional `y=InternetGatewayDevice.X_HW_XgponDeviceInfo` |
| `/html/amp/opticinfo/set.cgi` | Configure optical/CATV parameters. | `x=InternetGatewayDevice.X_CATVConfiguration` |
| `/html/amp/wificovercfg/complex.cgi` | Complex WiFi coverage management operation (multi-object add/update/delete). | `x=<AP>.WifiCover` |
| `/html/amp/wificovercfg/set.cgi` | Modify WiFi coverage management settings. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/amp/wifische/set.cgi` | Configure automatic WiFi shutdown schedule. | `x=InternetGatewayDevice.LANDevice.1.X_HW_WLANShutDownCtrl` |
| `/html/amp/wlanadv/set.cgi` | Modify WLAN advanced radio/SSID settings. | `x=...WLANConfiguration.1.X_HW_AdvanceConf`, `x=...WLANConfiguration.5.X_HW_AdvanceConf`, `x=InternetGatewayDevice.X_HW_DEBUG.AMP.WifiGlobleParam...` (observed variants) |
| `/html/amp/wlanbasic/WpsPBC.cgi` | Trigger WPS PBC pairing on the selected radio band. | `freq=2G` or `freq=5G` |
| `/html/amp/wlanbasic/add.cgi` | Add a WLAN SSID/instance. | `y=InternetGatewayDevice.LANDevice.1.WLANConfiguration` (+ `x.X_HW_Token`) |
| `/html/amp/wlanbasic/del.cgi` | Delete a WLAN SSID/instance. | `RequestFile=html/amp/wlanbasic/WlanBasic.asp`; instance path in POST body |
| `/html/amp/wlanbasic/set.cgi` | Modify WLAN basic settings (SSID, encryption, radio, WPS, WEP keys, coverage-linked SSIDs). | `x=InternetGatewayDevice.LANDevice.1`, `x=...WiFi.Radio.1/2`, `y=`, `z=`, `w=InternetGatewayDevice.X_HW_DEBUG.AMP.WifiCoverSetWlanBasic`; extra aliases `k`, `k1`.. |
| `/html/amp/wlaninfo/staeventlog.cgi` | Export/download WLAN station event log. | `FileType=wifilog&RequestFile=html/amp/wlaninfo/wlaninfo.asp` |

### WAN / LAN / Routing (47)

| Endpoint | Purpose | Observed query / object hints |
|---|---|---|
| `/html/bbsp/common/del.cgi` | Generic delete helper used by WAN list pages. | `RequestFile`; object/instance path in POST body |
| `/html/bbsp/common/globeset.cgi` | Global set used to apply a WAN connection-control change globally (e.g. connect/disconnect all/selected WAN). | `x=<WAN domain>&RequestFile=html/bbsp/waninfo/waninfowaitglobe.html`; body `x.X_HW_ConnectionControl` |
| `/html/bbsp/common/set.cgi` | Common object set used by ONT/WAN state pages, e.g. connect/disconnect a WAN connection. | `x=<WAN domain>&RequestFile=...`; body `x.X_HW_ConnectionControl=<action>` |
| `/html/bbsp/dhcp/add.cgi` | Add a secondary LAN IP interface / DHCP slave address. | `z=InternetGatewayDevice.LANDevice.1.LANHostConfigManagement.IPInterface&RequestFile=html/not_find_file.asp` |
| `/html/bbsp/dhcp/set.cgi` | Modify LAN DHCP / IP interface configuration (including secondary/slave address). | `x=InternetGatewayDevice.LANDevice.1.LANHostConfigManagement.IPInterface.1`, `z=...IPInterface.2` |
| `/html/bbsp/dhcpservercfg/add.cgi` | Add a conditional DHCP serving pool. | `x=InternetGatewayDevice.LANDevice.1.LANHostConfigManagement.DHCPConditionalServingPool` |
| `/html/bbsp/dhcpservercfg/del.cgi` | Delete a conditional DHCP serving pool. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/dhcpservercfg/set.cgi` | Modify DHCP server / conditional pool configuration. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/dhcpstatic/add.cgi` | Add a static DHCP reservation. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/dhcpstatic/del.cgi` | Delete a static DHCP reservation. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/dhcpstatic/set.cgi` | Modify a static DHCP reservation / DHCP static config. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/dhcpstaticaddr/add.cgi` | Add a DHCPv6 static address allocation. | `x=InternetGatewayDevice.LANDevice.1.X_HW_DHCPv6.Server.StaticAllocation` |
| `/html/bbsp/dhcpstaticaddr/del.cgi` | Delete a DHCPv6 static address allocation. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/dhcpstaticaddr/set.cgi` | Modify DHCPv6 static allocations / server settings. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/dnsconfiguration/add.cgi` | Add a static DNS host entry. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/dnsconfiguration/del.cgi` | Delete a static DNS host entry. | `x=InternetGatewayDevice.X_HW_DNS.HOSTS&RequestFile=html/bbsp/dnsconfiguration/dnsconfigcommon.asp` |
| `/html/bbsp/dnsconfiguration/set.cgi` | Modify static DNS / DNS configuration. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/dynamicroute/add.cgi` | Add a dynamic route / RIP interface setting. | `x=InternetGatewayDevice.X_HW_RIP.InterfaceSetting&RequestFile=html/bbsp/dynamicroute/dynamicroute.asp` |
| `/html/bbsp/dynamicroute/del.cgi` | Delete a dynamic route / RIP interface setting. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/dynamicroute/set.cgi` | Modify RIP / dynamic routing configuration. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/ipv6defaultroute/add.cgi` | Add an IPv6 default route entry. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/ipv6defaultroute/del.cgi` | Delete an IPv6 default route entry. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/ipv6defaultroute/set.cgi` | Modify IPv6 default route configuration. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/ipv6staticroute/add.cgi` | Add an IPv6 static route. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/ipv6staticroute/del.cgi` | Delete an IPv6 static route. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/ipv6staticroute/set.cgi` | Modify an IPv6 static route. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/lanaddress/add.cgi` | Add LAN IPv6 address / ULA prefix configuration. | `o=InternetGatewayDevice.LANDevice.1.LANHostConfigManagement.X_HW_IPv6Interface.1.ULAIPv6Prefix.prefix` |
| `/html/bbsp/lanaddress/set.cgi` | Configure LAN DHCPv6 server / IPv6 interface addresses. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/layer3/set.cgi` | Configure LAN Layer 2/3 port and Layer3 interface settings. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/network/set.cgi` | Submit network/DHCP server settings from the DHCP server configuration page. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/route/set.cgi` | Configure the default IPv4 route / Layer3 forwarding. | `x=InternetGatewayDevice.Layer3Forwarding&RequestFile=html/bbsp/route/route.asp` |
| `/html/bbsp/serviceroute/add.cgi` | Add a policy/service route rule. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/serviceroute/del.cgi` | Delete a policy/service route rule. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/serviceroute/set.cgi` | Modify a policy/service route rule. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/staticroute/add.cgi` | Add an IPv4 static route. | `x=InternetGatewayDevice.Layer3Forwarding.Forwarding` |
| `/html/bbsp/staticroute/del.cgi` | Delete an IPv4 static route. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/staticroute/set.cgi` | Modify an IPv4 static route. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/vlanctc/set.cgi` | Configure LAN VLAN binding. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/wan/add.cgi` | Add WAN-related object (observed usage: add policy-route entry from WAN page). | `x=InternetGatewayDevice.Layer3Forwarding.X_HW_policy_route&RequestFile=html/not_find_file.asp` |
| `/html/bbsp/wan/addcfg.cgi` | Add a WAN connection using grouped multi-object parameters (WANConnectionDevice plus IP/PPP connection and optional IPv6/DS-Lite/6RD objects). | `GROUP_a_x=<WANConnectionDevice path>&GROUP_a_y=GROUP_a_x.WANIPConnection\|WANPPPConnection`, optional `j/k/m/n/r=...`, `RequestFile=html/bbsp/wan/confirmwancfginfo.html`, optional `cfgguide=1` |
| `/html/bbsp/wan/complex.cgi` | Complex WAN connection operation spanning multiple WAN objects. | `x/y/z/...` object paths and `RequestFile=html/bbsp/wan/wan.asp` |
| `/html/bbsp/wan/del.cgi` | Delete a WAN connection / WAN policy-route object. | `RequestFile=html/bbsp/wan/wan.asp`, or `x=InternetGatewayDevice.Layer3Forwarding.X_HW_policy_route&RequestFile=html/not_find_file.asp` |
| `/html/bbsp/wan/set.cgi` | Modify a WAN connection (grouped properties, NAT, VLAN, IPv6, DNS, binding, etc.). | `x=<WAN path>`, `GROUP_a_y=<...>`; `RequestFile=html/bbsp/wan/confirmwancfginfo.html` or `html/bbsp/wan/wan.asp` |
| `/html/bbsp/wanacl/add.cgi` | Add a WAN access control rule. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/wanacl/del.cgi` | Delete a WAN access control rule. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/wanacl/set.cgi` | Modify WAN access control configuration. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/waninfo/staticroute.cgi` | WAN information helper action for static route lookup / WAN selection. | `WANNAME=wan` |

### Security / Firewall / Parental Control (22)

| Endpoint | Purpose | Observed query / object hints |
|---|---|---|
| `/html/bbsp/Dos/set.cgi` | Configure DoS protection filter settings. | `x=InternetGatewayDevice.X_HW_Security.Dosfilter` |
| `/html/bbsp/acl/set.cgi` | Configure device access control (ACL) services and rules. | `x=InternetGatewayDevice.X_HW_Security.AclServices&RequestFile=html/bbsp/acl/aclsmart.asp` |
| `/html/bbsp/firewalllevel/set.cgi` | Set IPv4 firewall security level. | `x=InternetGatewayDevice.X_HW_Security`; body `x.X_HW_FirewallLevel=<level>` |
| `/html/bbsp/firewalllog/add.cgi` | Add a firewall log rule. | `x=InternetGatewayDevice.X_HW_Security.FirewallLog.Rules` |
| `/html/bbsp/firewalllog/del.cgi` | Delete a firewall log rule / clear firewall log entries. | `RequestFile=html/bbsp/firewalllog/firewalllogview.asp` |
| `/html/bbsp/firewalllog/downloadfile.cgi` | Export/download the firewall flow log file. | `FileType=flowlog&RequestFile=html/bbsp/firewalllog/firewalllogview.asp`; body `logtype=opt`, `x.X_HW_Token` |
| `/html/bbsp/firewalllog/set.cgi` | Configure firewall logging settings. | `x=InternetGatewayDevice.X_HW_Security.FirewallLog` |
| `/html/bbsp/ipincoming/add.cgi` | Add an IPv4 incoming address filter rule. | `x=InternetGatewayDevice.X_HW_Security.IpFilterIn` |
| `/html/bbsp/ipincoming/set.cgi` | Modify IPv4 address filtering configuration. | `x=InternetGatewayDevice.X_HW_Security` / `...IpFilterIn` |
| `/html/bbsp/macfilter/add.cgi` | Add a MAC address filter rule. | `x=InternetGatewayDevice.X_HW_Security.MacFilter` |
| `/html/bbsp/macfilter/del.cgi` | Delete a MAC address filter rule. | `RequestFile=html/bbsp/macfilter/macfilter.asp` |
| `/html/bbsp/macfilter/set.cgi` | Modify MAC filter / security settings. | `x=InternetGatewayDevice.X_HW_Security` / `...MacFilter` |
| `/html/bbsp/parentalctrl/add.cgi` | Add a parental control template/rule (URL, time, name, MAC binding). | `x=InternetGatewayDevice.X_HW_Security.ParentalCtrl.Templates.<n>` |
| `/html/bbsp/parentalctrl/complex.cgi` | Complex parental control operation (multi-object template/URL/time/MAC update). | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/parentalctrl/del.cgi` | Delete a parental control template/rule/MAC binding. | `RequestFile=html/bbsp/parentalctrl/parentalctrlmac.asp` (and related pages) |
| `/html/bbsp/parentalctrl/set.cgi` | Modify parental control settings/template/status. | `x=InternetGatewayDevice.X_HW_Security`, `x=...ParentalCtrl.Templates.<n>` |
| `/html/bbsp/userdevinfo/addajax.cgi` | AJAX add of MAC/WLAN MAC filter rule from the connected-device page. | `x=InternetGatewayDevice.X_HW_Security.MacFilter` or `...WLANMacFilter`; `RequestFile=/html/bbsp/userdevinfo/userdevinfosmart.asp` |
| `/html/bbsp/userdevinfo/delajax.cgi` | AJAX delete of MAC/WLAN MAC filter rule from the connected-device page. | `x=InternetGatewayDevice.X_HW_Security.MacFilter` or `...WLANMacFilter`; `RequestFile=/html/bbsp/userdevinfo/userdevinfosmart.asp` |
| `/html/bbsp/userdevinfo/setajax.cgi` | AJAX update of security/filter settings from the connected-device page. | `x=InternetGatewayDevice.X_HW_Security` / dynamic child path |
| `/html/bbsp/wlanmacfilter/add.cgi` | Add a Wi-Fi (WLAN) MAC filter rule. | `x=InternetGatewayDevice.X_HW_Security.WLANMacFilter` |
| `/html/bbsp/wlanmacfilter/del.cgi` | Delete a Wi-Fi MAC filter rule. | `RequestFile=html/bbsp/wlanmacfilter/wlanmacfilter.asp` |
| `/html/bbsp/wlanmacfilter/set.cgi` | Modify Wi-Fi MAC filter / security settings. | `x=InternetGatewayDevice.X_HW_Security` / `...WLANMacFilter` |

### Forwarding / NAT / Application Services (19)

| Endpoint | Purpose | Observed query / object hints |
|---|---|---|
| `/html/bbsp/alg/set.cgi` | Configure ALG (Application Layer Gateway) settings. | `x=InternetGatewayDevice.X_HW_ALG` |
| `/html/bbsp/ddns/add.cgi` | Add a DDNS profile. | `x=<DDNS object path>` |
| `/html/bbsp/ddns/del.cgi` | Delete a DDNS profile. | `RequestFile=html/bbsp/ddns/ddns.asp` |
| `/html/bbsp/ddns/set.cgi` | Modify DDNS configuration/profile. | `x=<DDNS object path>` |
| `/html/bbsp/dmz/add.cgi` | Add a DMZ host entry. | `x=<WAN domain>.X_HW_DMZ&RequestFile=html/bbsp/dmz/dmz.asp` |
| `/html/bbsp/dmz/del.cgi` | Delete a DMZ host entry. | `RequestFile`; instance path in body |
| `/html/bbsp/dmz/set.cgi` | Modify a DMZ host entry. | `x=<WAN domain>.X_HW_DMZ&RequestFile=html/bbsp/dmz/dmz.asp` |
| `/html/bbsp/igmp/set.cgi` | Configure IGMP / IPTV multicast settings. | `x=InternetGatewayDevice.Services.X_HW_IPTV` |
| `/html/bbsp/portmapping/add.cgi` | Add a port-mapping rule (legacy port-mapping page / older WAN object model). | `x=<Interface>.PortMapping&RequestFile=html/bbsp/portmapping/portmappingold.asp` |
| `/html/bbsp/portmapping/addcfgajax.cgi` | AJAX add of a port-mapping rule with grouped external/internal port lists (new port-mapping page). | `<prefix>=<Interface>.PortMapping` + port-list sub-objects; `RequestFile=html/bbsp/portmapping/portmappingnew.asp` or `portmapping.asp` |
| `/html/bbsp/portmapping/complexajax.cgi` | AJAX modify of a complex port-mapping rule including its port lists. | `<prefix>=<existing PortMapping domain>` + port-list sub-objects; `RequestFile=.../portmappingnew.asp` or `portmapping.asp` |
| `/html/bbsp/portmapping/del.cgi` | Delete a port-mapping rule. | `RequestFile`; instance path in body |
| `/html/bbsp/portmapping/set.cgi` | Modify a port-mapping rule (legacy port-mapping page). | `x=<PortMapping domain>&RequestFile=html/bbsp/portmapping/portmappingold.asp` |
| `/html/bbsp/porttrigger/addajax.cgi` | AJAX add of a port-trigger rule. | `x=<port-trigger object path>` |
| `/html/bbsp/porttrigger/del.cgi` | Delete a port-trigger rule. | `RequestFile=html/bbsp/porttrigger/porttrigger.asp` |
| `/html/bbsp/porttrigger/setajax.cgi` | AJAX modify of a port-trigger rule / configuration. | `x=<port-trigger object path>` |
| `/html/bbsp/upnp/add.cgi` | Add an UPnP port-mapping entry. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/upnp/del.cgi` | Delete an UPnP port-mapping entry. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/upnp/set.cgi` | Configure the UPnP function. | `x=InternetGatewayDevice.X_HW_MainUPnP` |

### QoS (12)

| Endpoint | Purpose | Observed query / object hints |
|---|---|---|
| `/html/bbsp/application/set.cgi` | Configure application definitions/mappings used by QoS classification. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/dscptopbit/addajax.cgi` | AJAX add of a DSCP-to-Pbit mapping entry. | `x=InternetGatewayDevice.QueueManagement.X_HW_DscpToPbitMappingTable&RequestFile=html/bbsp/dscptopbit/dscptopbit.asp` |
| `/html/bbsp/dscptopbit/setajax.cgi` | AJAX modify of DSCP-to-Pbit mapping configuration. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/qos/add.cgi` | Add a QoS rule (application/classification/priority-queue mapping). | `x=InternetGatewayDevice.X_HW_UplinkQos.App`, `x=...Classification`, `o=...PriorityQueue` |
| `/html/bbsp/qos/addcfg.cgi` | Add a QoS configuration using grouped/batch parameters. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/qos/complex.cgi` | Complex QoS operation spanning classification, queue and related objects. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/qos/del.cgi` | Delete a QoS rule/classification/queue. | `RequestFile=html/bbsp/qos/qosadvanced.asp` |
| `/html/bbsp/qos/set.cgi` | Modify QoS basic or advanced settings. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/qossmart/add.cgi` | Add an intelligent-channel (smart QoS) rule. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/qossmart/del.cgi` | Delete an intelligent-channel rule. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/qossmart/set.cgi` | Configure QueueManagement / intelligent-channel settings. | `x=InternetGatewayDevice.QueueManagement` |
| `/html/bbsp/qossmartstatistics/set.cgi` | Configure/reset intelligent-channel statistics settings. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |

### VoIP (9)

| Endpoint | Purpose | Observed query / object hints |
|---|---|---|
| `/html/voip/changeprotocol/set.cgi` | Switch VoIP signaling protocol (SIP / H.248) or related signaling profile. | `x=<AllSignal domain>&RequestFile=html/voip/changeprotocol/voipchangeprotocol.asp` |
| `/html/voip/statistic/set.cgi` | Configure/reset VoIP statistics collection. | `x=InternetGatewayDevice.Services.VoiceService.1.PhyInterface.<n>.X_HW_Stats` |
| `/html/voip/status/set.cgi` | VoIP service maintenance action (e.g. reset/re-register voice service). | `x=InternetGatewayDevice.Services.VoiceService.1&RequestFile=html/voip/status/voipmaintain.asp` |
| `/html/voip/voipinterface/SetVoiceVagIndex.cgi` | Select the active voice interface / VAG index for VoIP interface pages. | `vagIndex=<n>` |
| `/html/voip/voipinterface/complex.cgi` | Complex VoIP interface configuration across profile/SIP/digit-map objects. | `x=<profile domain>`, `y=<profile>.SIP`, `z=<profile>.SIP.X_HW_SIPDigitmap.1`, `RequestFile=html/voip/voipinterface/voipinterface.asp` |
| `/html/voip/voipinterface/del.cgi` | Delete a VoIP interface/profile/line. | `RequestFile=html/voip/voipinterface/voipinterface.asp` |
| `/html/voip/voipinterface/set.cgi` | Modify a VoIP interface / SIP profile. | `x/y/z=<voice profile paths>`, `Add_b=/c=` on TelMex variant; `RequestFile=html/voip/voipinterface/voipinterface.asp` |
| `/html/voip/voipuser/SetVoiceVagIndex.cgi` | Select the active voice user/VAG index for VoIP user pages. | `vagIndex=<n>` |
| `/html/voip/voipuser/set.cgi` | Modify VoIP user / SIP account / line configuration. | `x=<voip user path>`, `RequestFile=html/voip/voipuser/voipuser.asp` |

### System Management (35)

| Endpoint | Purpose | Observed query / object hints |
|---|---|---|
| `/html/bbsp/maintenance/complex.cgi` | Run network diagnostics (IPv4 ping, DNS lookup, traceroute, port/extend-port test) and set/stop run state. | `x=InternetGatewayDevice.IPPingDiagnostics`, `...DNS.Diagnostics.NSLookupDiagnostics`, `...TraceRouteDiagnostics`, `...ExtendPortTransCheck`, `RUNSTATE_FLAG=<flag>` |
| `/html/bbsp/maintenance/maintenancend.cgi` | Download the maintenance diagnostic log. | `FileType=log&RequestFile=html/bbsp/maintenance/diagnosecommon.asp` |
| `/html/bbsp/remotepktmirror/startmirpkgaction.cgi` | Start remote packet-mirror capture. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/bbsp/remotepktmirror/stopmirpkgaction.cgi` | Stop remote packet-mirror capture. | `RequestFile=html/bbsp/remotepktmirror/remotepktmirror.asp` |
| `/html/ssmp/accoutcfg/complex.cgi` | Complex web account/Web-SSL configuration operation. | `x=InternetGatewayDevice.UserInterface.X_HW_WebSslInfo` |
| `/html/ssmp/accoutcfg/restoredefaultcfg.cgi` | Restore default account/ONT management configuration. | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/ssmp/accoutcfg/set.cgi` | Modify account/password and web SSL settings. | `x=...X_HW_WebUserInfo` or `x=InternetGatewayDevice.UserInterface.X_HW_WebSslInfo&RequestFile=html/ssmp/accoutcfg/accountadmin.asp` |
| `/html/ssmp/accoutcfg/setajax.cgi` | AJAX modify of a web user account/privilege. | `x=InternetGatewayDevice.UserInterface.X_HW_WebUserInfo.<n>` |
| `/html/ssmp/accoutcfg/websslcert.cgi` | Upload/configure the web SSL certificate. | `RequestFile=html/ssmp/accoutcfg/accountadmin.asp` |
| `/html/ssmp/cfgfile/cfgfiledown.cgi` | Download/backup the router configuration file. | `RequestFile=html/ssmp/cfgfile/cfgfile.asp`; body `x.X_HW_Token` |
| `/html/ssmp/cfgfile/cfgfileupload.cgi` | Upload/restore a configuration file (multipart/form-data). | `RequestFile=html/ssmp/reset/reset.asp&FileType=config&RequestToken=<token>`; form field name `fr_uploadSetting` |
| `/html/ssmp/cfgfile/set.cgi` | Configuration file management action (e.g. restore/import related set). | dynamic object alias (`x=`/`y=`/`z=`/`w=`/`o=`) + `RequestFile=<source page>` |
| `/html/ssmp/collect/colleInfodown.cgi` | Download collected fault-diagnostic package. | `FileType=fault&RequestFile=html/ssmp/collect/collectInfo.asp`; `x.X_HW_Token`, `logtype=opt` |
| `/html/ssmp/collect/collectFaultInfo.cgi` | Start fault-information collection. | `RequestFile=html/ssmp/collect/collectInfo.asp`; body `FaultCmdParams`, `FaultType`, `x.X_HW_Token` |
| `/html/ssmp/debuglog/debuglogdown.cgi` | Download the debug log. | `FileType=debuglog&RequestFile=html/ssmp/debuglog/debuglogview.asp`; body `logtype=opt`, `x.X_HW_Token` |
| `/html/ssmp/dlna/complex.cgi` | Complex DLNA/media-sharing configuration operation. | `x=<DLNA/DMS object path>` |
| `/html/ssmp/dlna/del.cgi` | Delete a DLNA/media-sharing entry/rule. | `RequestFile=html/ssmp/dlna/dlna.asp` |
| `/html/ssmp/dlna/set.cgi` | Configure Media Sharing / DMS service settings. | `x=InternetGatewayDevice.Services.X_HW_DmsService&RequestFile=html/ssmp/dlna/dlna.asp` |
| `/html/ssmp/fireware/Firmwareupload.cgi` | Upload a firmware image for upgrade (multipart/form-data). | `RequestFile=html/ssmp/reset/reset.asp&FileType=image` |
| `/html/ssmp/fireware/set.cgi` | Configure automatic firmware update settings or trigger upgrade action. | `x=InternetGatewayDevice.X_HW_AutoUpdate` |
| `/html/ssmp/maintain/HWDiagnoseOpt.cgi` | Initialize / request options for one-click smart diagnosis. | `RequestFile=html/ssmp/maintain/smartdiagnose.asp`; body `x.X_HW_Token` |
| `/html/ssmp/maintain/SetTestState.cgi` | Start the VoIP test component of smart diagnosis. | `x=InternetGatewayDevice.X_HW_DEBUG.VSPA.TotalTest&RequestFile=html/ssmp/maintain/smartdiagnose.asp`; body `x.TestState=Requested` |
| `/html/ssmp/maintain/complex.cgi` | Set one-click diagnosis run state (start/stop phases). | `RUNSTATE_FLAG=<flag>`; body `RUNSTATE_FLAG.value=<value>&x.X_HW_Token` |
| `/html/ssmp/maintain/complexajax.cgi` | Run the AJAX equipment/port diagnostic test within smart diagnosis. | `x=InternetGatewayDevice.X_HW_DEBUG.BBSP.ExtendPortTransCheck&RUNSTATE_FLAG=<flag>&RequestFile=/html/ssmp/maintain/smartdiagnose.asp`; body `RUNSTATE_FLAG.value=...&x.X_HW_Token` |
| `/html/ssmp/samba/addcfg.cgi` | Add a Samba share / storage service configuration (grouped parameters). | `x=<Samba share path>` |
| `/html/ssmp/samba/ajaxset.cgi` | AJAX modify of Samba/storage settings. | `x=<Samba storage path>` |
| `/html/ssmp/samba/complex.cgi` | Complex Samba/storage configuration operation. | `x=<Samba object path>` |
| `/html/ssmp/samba/del.cgi` | Delete a Samba share / user / rule. | `RequestFile=html/ssmp/samba/sambasmart.asp` |
| `/html/ssmp/samba/set.cgi` | Configure Samba/StorageService network server settings. | `x=InternetGatewayDevice.Services.StorageService.1.NetworkServer&RequestFile=html/ssmp/samba/sambasmart.asp` |
| `/html/ssmp/sntp/set.cgi` | Configure time zone / NTP client settings. | `x=InternetGatewayDevice.Time&RequestFile=html/ssmp/sntp/sntp.asp`, `y=InternetGatewayDevice.Time&RequestFile=...` |
| `/html/ssmp/tr069/certification.cgi` | TR-069 certificate/authentication operation. | `RequestFile=html/ssmp/reset/reset.asp` |
| `/html/ssmp/tr069/complex.cgi` | Complex TR-069 ManagementServer configuration operation. | `x=InternetGatewayDevice.ManagementServer` |
| `/html/ssmp/tr069/set.cgi` | Modify TR-069/ACS ManagementServer settings. | `x=InternetGatewayDevice.ManagementServer&RequestFile=html/ssmp/tr069/tr069.asp` |
| `/html/ssmp/userlog/logviewdown.cgi` | Download/export the user log. | `FileType=log&RequestFile=html/ssmp/userlog/logview.asp`; body `x.X_HW_Token` |
| `/html/ssmp/userlog/set.cgi` | Configure user log/syslog settings or clear log action. | `x=InternetGatewayDevice.DeviceInfo.X_HW_Syslog`, `RequestFile=html/ssmp/userlog/logview.asp` |

## 4. Read-only `.asp` data endpoints (62)

All endpoints below returned **HTTP 200** to authenticated `GET` requests during read-only probing; many are loaded as `<script src="...">` and therefore return JavaScript variable/constructor assignments rather than HTML. Some AJAX callers use `POST`, and GET also worked. `refreshTime.asp` is the session heartbeat and works as a validity check.

### Bootstrap / UI state (5)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/Cusjs/frame.asp` | Dynamic JS frame bootstrapping (SSID index, WLAN click/state variables). | 945 |
| `/Cusjs/mainpagesrc.asp` | Homepage runtime JS: menu array, feature flags, user type, WAN/SSID quick-info variables. | 16312 |
| `/asp/getMenuArray.asp` | Returns the full navigation menu tree (80 entries / 69 menu pages) as a JS array. | 10156 |
| `/html/bbsp/common/managemode.asp` | Management mode / capability flags and mode-related data. | 4815 |
| `/html/bbsp/common/userinfo.asp` | Current user type/role flags (`sysUserType`, `curUserType`). | 123 |

### Session (1)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/ssmp/common/refreshTime.asp` | Session heartbeat/keepalive; returns `1` while the session is valid (login redirect otherwise). | 3 |

### System Status (1)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/ssmp/common/GetDeviceState.asp` | Device/status token response (`HW_WEB_GetDeviceStatus,0,0xffffffff,2,0` observed). | 49 |

### ONT / Optical (2)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/amp/ontauth/ontOnlineStatus.asp` | ONT authentication online status (returns `1` when online in observed response). | 4 |
| `/html/amp/ontauth/xgponauth_func.asp` | XGPON/ONT authentication data structures and helper functions. | 2317 |

### WLAN (7)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/amp/common/WlanChannel.asp` | WLAN channel data/placeholder used by WLAN configuration pages (2-byte response observed). | 2 |
| `/html/amp/common/wlan_extended.asp` | Extended WLAN configuration structures/data (SSID, radio, encryption fields). | 8824 |
| `/html/amp/common/wlan_list.asp` | WLAN SSID list and topology/configuration data. | 25046 |
| `/html/amp/wlanbasic/WlanWpsPin.asp` | WLAN WPS PIN data/placeholder (2-byte response observed). | 2 |
| `/html/amp/wlaninfo/getassociateddeviceinfo.asp` | List of Wi-Fi clients associated with the ONT. | 1342 |
| `/html/amp/wlaninfo/getneighbourAPinfo.asp` | Neighbouring AP scan information. | 704 |
| `/html/amp/wlaninfo/getradar.asp` | WLAN radar/DFS status data (empty/blank observed). | 5 |

### WAN (11)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/bbsp/common/getwanlist.asp` | WAN connection list/status data (IP and PPP WAN arrays, connection state). | 2806 |
| `/html/bbsp/common/ontstate.asp` | ONT/WAN connection state and WAN connect/disconnect control metadata. | 2784 |
| `/html/bbsp/common/wan_check.asp` | Large generated JS library with WAN validation rules and WAN/page data. | 32659 |
| `/html/bbsp/common/wan_control.asp` | Large generated JS library with WAN editing/control logic and WAN model data. | 62982 |
| `/html/bbsp/common/wan_list.asp` | WAN connection and policy-route list data with constructors. | 30333 |
| `/html/bbsp/common/wan_list_info.asp` | WAN/service feature flags, configuration modes and WAN information lists. | 25392 |
| `/html/bbsp/common/wan_pageparse.asp` | WAN-page language/feature flag data. | 5759 |
| `/html/bbsp/common/wanaccesslist.asp` | WAN access-control list data. | 525 |
| `/html/bbsp/common/wanaddressacquire.asp` | WAN IP address acquisition/status entries. | 3939 |
| `/html/bbsp/common/wandns.asp` | WAN DNS server information. | 830 |
| `/html/bbsp/common/wanipv6state.asp` | WAN IPv6 address/prefix/state information. | 2771 |

### LAN / Clients (7)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/bbsp/common/GetLanUserDevInfo.asp` | LAN user-device inventory: IP, MAC, port, interface, hostname and lease details. | 3724 |
| `/html/bbsp/common/GetLanUserDhcpInfo.asp` | LAN DHCP client/lease information. | 2923 |
| `/html/bbsp/common/dhcpinfo.asp` | DHCP configuration and lease helper/model data. | 864 |
| `/html/bbsp/common/dnshostslist.asp` | Static DNS host entries list. | 444 |
| `/html/bbsp/common/lanmodelist.asp` | LAN Layer-3 mode/interface enablement list. | 722 |
| `/html/bbsp/common/lanuserinfo.asp` | Loader library with Ajax helpers for LAN device and DHCP info. | 1778 |
| `/html/bbsp/common/topoinfo.asp` | Topology data: Ethernet port count, SSID count, service/topology flags. | 3378 |

### Routing (1)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/bbsp/common/ipv6staticroute.asp` | IPv6 static route list. | 982 |

### Security / Filters (2)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/bbsp/userdevinfo/getmacfilterinfo.asp` | MAC filter entries used by the connected-device page. | 218 |
| `/html/bbsp/userdevinfo/getwlanmacfilterinfo.asp` | WLAN MAC filter entries used by the connected-device page. | 1564 |

### Forwarding / NAT (1)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/bbsp/common/portfwdprohibit.asp` | Forbidden/restricted port ranges used by port mapping and port trigger. | 3690 |

### Parental Control (2)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/bbsp/common/parentalctrlinfo.asp` | Parental-control model data: templates, MAC/hostname bindings, time/URL rules, statistics. | 6386 |
| `/html/bbsp/parentalctrl/GetParentalctrlStatResult.asp` | Parental-control blocking statistics result. | 804 |

### QoS (2)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/bbsp/common/qosinfoe8c.asp` | QoS baseline configuration and rule model data. | 6635 |
| `/html/bbsp/qossmartstatistics/GetQosStatisticsResult.asp` | Intelligent-channel / smart QoS statistics result. | 1552 |

### VoIP (3)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/ssmp/common/GetVoipTestResult.asp` | VoIP test result list. | 99 |
| `/html/ssmp/common/GetVoipTestState.asp` | VoIP test state (`None` observed). | 12 |
| `/html/voip/status/getVoipLine.asp` | VoIP line registration/port status list. | 561 |

### Diagnostics (11)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/amp/common/getSmartDiagnoseResult.asp` | Smart Diagnosis summary result function/data (WiFi security, optical power, PON mode/status, etc.). | 880 |
| `/html/bbsp/common/EquipTestResult.asp` | Equipment self-test result data (standard maintenance page). | 3566 |
| `/html/bbsp/common/EquipTestResultsmart.asp` | Equipment self-test result data (smart diagnosis page). | 3566 |
| `/html/bbsp/maintenance/GetPingDnsResult.asp` | Ping-by-domain diagnostic result data. | 133 |
| `/html/bbsp/maintenance/GetPingResult.asp` | Ping diagnostic result data. | 30 |
| `/html/bbsp/maintenance/GetRouteResult.asp` | Traceroute diagnostic result data. | 34 |
| `/html/bbsp/maintenance/getEquipTestResult.asp` | Standard equipment self-test / diagnostic result data. | 3394 |
| `/html/bbsp/maintenance/getEquipTestResultsmart.asp` | Smart-diagnosis equipment self-test result data. | 3394 |
| `/html/ssmp/common/getCollectProgress.asp` | Fault-collection progress percentage (0-100). | 1 |
| `/html/ssmp/common/getCollectStatus.asp` | Fault-collection running status (e.g. `0` idle / active). | 1 |
| `/html/ssmp/maintain/getSdDevTestStatus.asp` | SD/storage or STB-related diagnostic test status (`none` observed). | 4 |

### System / Time (1)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/bbsp/common/time.asp` | Time-formatting helpers, time zone/NTP and current-time data. | 11955 |

### System / Upgrade (1)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/get_swm_status.asp` | Software/module status flag (observed response `"0;"`). | 9 |

### Account / Security (1)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/ssmp/common/CheckNormalPwd.asp` | Check whether the current password is a normal/default password (empty body observed). | 0 |

### Security / Diagnostics (1)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/ssmp/common/GetRandToken.asp` | Issue a fresh random token for smart-diagnosis/security actions. | 35 |

### File / Export helper (1)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/ssmp/common/StartFileLoad.asp` | Notify the ONT that a file export/download is starting, before calling a download CGI. | 2 |

### Storage / DLNA / Samba (1)

| Endpoint | Purpose | Observed bytes |
|---|---|---:|
| `/html/ssmp/common/getCurrentUsbDir.asp` | Current USB directory for DLNA/Samba file-path chooser. | 3 |

## 5. Unavailable / legacy references (HTTP 404 on this firmware)

These paths are referenced by UI JavaScript but returned `404 The requested URL was not found on this server.` (both GET and POST where tested), so they are not active on this firmware. They are excluded from the counts above.

| Path | Likely context / note |
|---|---|
| `/CustomApp/guidebssinfo.asp` | Guide frame variant (feature/build-gated) |
| `/CustomApp/userguideframe.asp` | Guide frame variant (feature/build-gated) |
| `/CustomApp/userguideframe_singtel.asp` | Singtel guide frame variant (not present) |
| `/asp/CustomApp/mainpage.asp` | Crawl-concatenation artifact / legacy path |
| `/asp/GetLocalTime.asp` | Legacy SNTP AJAX time endpoint referenced by sntp.asp |
| `/asp/StartFileLoad.asp` | Legacy export-start helper; current path is /html/ssmp/common/StartFileLoad.asp |
| `/html/amp/ontauth/password.asp` | ONT-auth subpage variant (current page is passwordcommon.asp) |
| `/html/amp/opticinfo/getOpticInfo.asp` | Referenced as RequestFile for optic set; not served on this build |
| `/html/amp/wlanbasic/refreshTime.asp` | Legacy WLAN page heartbeat |
| `/html/bbsp/maintenance/GetNslookupOpResult.asp` | NSLookup operator diagnostic result (feature-gated) |
| `/html/bbsp/maintenance/GetNslookupResult.asp` | NSLookup diagnostic result (feature-gated) |
| `/html/bbsp/maintenance/getStbDiagnoseResult.asp` | STB diagnostic result (feature-gated) |
| `/html/ssmp/cfgguide/guideindex_singtel.asp` | Singtel guide variant |
| `/html/ssmp/cfgguide/userguidecfgdone.asp` | Guide completion page variant |
| `/html/ssmp/reset/reset.asp` | Reset/wait page used as RequestFile target, absent in this build |
| `/html/ssmp/softnotice/sonetnotice.asp` | Alternate OSS notice page |
| `/html/voip/authfail/voipdisplayauthfail.asp` | VoIP auth-failure subpage variant |

## 6. UI page inventory

`/asp/getMenuArray.asp` exposes **80 menu entries** covering **69 unique pages**. In addition, the crawl reached sub-pages/frames (VoIP SIP/H.248 variants, parental-control tabs, WLAN coverage info, etc.). All observed HTTP 200 pages — with titles where present, size, and whether they carry `onttoken` — are listed under `ui_pages` in `ont_api_endpoints.json`. Unique menu URLs are listed under `menu` with their display names.

