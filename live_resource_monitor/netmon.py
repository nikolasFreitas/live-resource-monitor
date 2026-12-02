"""Network collector: route, adapter and protocol counters, Wi-Fi link and ICMP pings.

Windows only, standard library only (ctypes, socket, struct, ipaddress, threading).
Uses iphlpapi (GetBestRoute, GetIfEntry, GetTcpStatisticsEx, GetUdpStatisticsEx,
IcmpCreateFile, IcmpSendEcho, IcmpCloseHandle) and wlanapi. No subprocesses, no WMI,
no DNS lookups, no TCP or UDP connections and no handles on other processes. The only
traffic is ICMP echo to the default gateway, 1.1.1.1, 8.8.8.8 and an optional game server.
SSIDs, BSSIDs, MAC addresses and Wi-Fi profile names are never read or returned.
"""

import collections
import ctypes
import itertools
import os
import socket
import statistics
import struct
import threading
import time
from ctypes import wintypes

from live_resource_monitor.addresses import validate_game_server

_SYSTEM32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")

AF_INET = 2
AF_INET6 = 23
IF_TYPE_IEEE80211 = 71
CLOUDFLARE_IP = "1.1.1.1"
GOOGLE_IP = "8.8.8.8"
ROUTE_RECHECK_S = 5.0
WIFI_QUERY_S = 1.0
PING_TIMEOUT_MS = 1000
CLOSE_BUDGET_S = 2.0

_PAYLOAD = b"abcdefghijklmnopqrstuvwxyz012345"  # 32 bytes of echo data
_INVALID_HANDLE = (1 << (8 * ctypes.sizeof(ctypes.c_void_p))) - 1  # (HANDLE)-1
_RATE_KEYS = (
    "down_mbps",
    "up_mbps",
    "in_errors",
    "in_discards",
    "out_errors",
    "out_discards",
    "tcp_retrans_per_s",
    "udp_in_errors_per_s",
)

# ------------------------------------------------------------------ iphlpapi


_iphlpapi = ctypes.WinDLL(os.path.join(_SYSTEM32, "iphlpapi.dll"))


class _MibIpForwardRow(ctypes.Structure):
    _fields_ = [
        ("Dest", ctypes.c_ulong),
        ("Mask", ctypes.c_ulong),
        ("Policy", ctypes.c_ulong),
        ("NextHop", ctypes.c_ulong),
        ("IfIndex", ctypes.c_ulong),
        ("Type", ctypes.c_ulong),
        ("Proto", ctypes.c_ulong),
        ("Age", ctypes.c_ulong),
        ("NextHopAS", ctypes.c_ulong),
        ("Metric1", ctypes.c_ulong),
        ("Metric2", ctypes.c_ulong),
        ("Metric3", ctypes.c_ulong),
        ("Metric4", ctypes.c_ulong),
        ("Metric5", ctypes.c_ulong),
    ]


_GetBestRoute = _iphlpapi.GetBestRoute
_GetBestRoute.argtypes = [ctypes.c_ulong, ctypes.c_ulong, ctypes.POINTER(_MibIpForwardRow)]
_GetBestRoute.restype = ctypes.c_ulong  # DWORD, 0 = NO_ERROR


class _MibIfRow(ctypes.Structure):
    _fields_ = [
        ("wszName", ctypes.c_wchar * 256),
        ("dwIndex", ctypes.c_ulong),
        ("dwType", ctypes.c_ulong),
        ("dwMtu", ctypes.c_ulong),
        ("dwSpeed", ctypes.c_ulong),
        ("dwPhysAddrLen", ctypes.c_ulong),
        ("bPhysAddr", ctypes.c_ubyte * 8),  # MAC address: declared for layout only, never read
        ("dwAdminStatus", ctypes.c_ulong),
        ("dwOperStatus", ctypes.c_ulong),
        ("dwLastChange", ctypes.c_ulong),
        ("dwInOctets", ctypes.c_ulong),
        ("dwInUcastPkts", ctypes.c_ulong),
        ("dwInNUcastPkts", ctypes.c_ulong),
        ("dwInDiscards", ctypes.c_ulong),
        ("dwInErrors", ctypes.c_ulong),
        ("dwInUnknownProtos", ctypes.c_ulong),
        ("dwOutOctets", ctypes.c_ulong),
        ("dwOutUcastPkts", ctypes.c_ulong),
        ("dwOutNUcastPkts", ctypes.c_ulong),
        ("dwOutDiscards", ctypes.c_ulong),
        ("dwOutErrors", ctypes.c_ulong),
        ("dwOutQLen", ctypes.c_ulong),
        ("dwDescrLen", ctypes.c_ulong),
        ("bDescr", ctypes.c_char * 256),
    ]


_GetIfEntry = _iphlpapi.GetIfEntry
_GetIfEntry.argtypes = [ctypes.POINTER(_MibIfRow)]
_GetIfEntry.restype = ctypes.c_ulong


class _MibTcpStats(ctypes.Structure):
    _fields_ = [
        ("dwRtoAlgorithm", ctypes.c_ulong),
        ("dwRtoMin", ctypes.c_ulong),
        ("dwRtoMax", ctypes.c_ulong),
        ("dwMaxConn", ctypes.c_ulong),
        ("dwActiveOpens", ctypes.c_ulong),
        ("dwPassiveOpens", ctypes.c_ulong),
        ("dwAttemptFails", ctypes.c_ulong),
        ("dwEstabResets", ctypes.c_ulong),
        ("dwCurrEstab", ctypes.c_ulong),
        ("dwInSegs", ctypes.c_ulong),
        ("dwOutSegs", ctypes.c_ulong),
        ("dwRetransSegs", ctypes.c_ulong),
        ("dwInErrs", ctypes.c_ulong),
        ("dwOutRsts", ctypes.c_ulong),
        ("dwNumConns", ctypes.c_ulong),
    ]


class _MibUdpStats(ctypes.Structure):
    _fields_ = [
        ("dwInDatagrams", ctypes.c_ulong),
        ("dwNoPorts", ctypes.c_ulong),
        ("dwInErrors", ctypes.c_ulong),
        ("dwOutDatagrams", ctypes.c_ulong),
        ("dwNumAddrs", ctypes.c_ulong),
    ]


_GetTcpStatisticsEx = _iphlpapi.GetTcpStatisticsEx
_GetTcpStatisticsEx.argtypes = [ctypes.POINTER(_MibTcpStats), ctypes.c_ulong]
_GetTcpStatisticsEx.restype = ctypes.c_ulong

_GetUdpStatisticsEx = _iphlpapi.GetUdpStatisticsEx
_GetUdpStatisticsEx.argtypes = [ctypes.POINTER(_MibUdpStats), ctypes.c_ulong]
_GetUdpStatisticsEx.restype = ctypes.c_ulong

_IcmpCreateFile = _iphlpapi.IcmpCreateFile
_IcmpCreateFile.argtypes = []
_IcmpCreateFile.restype = ctypes.c_void_p  # HANDLE, INVALID_HANDLE_VALUE on failure

_IcmpSendEcho = _iphlpapi.IcmpSendEcho
_IcmpSendEcho.argtypes = [
    ctypes.c_void_p,  # IcmpHandle
    ctypes.c_ulong,  # DestinationAddress (IPAddr, network byte order in memory)
    ctypes.c_void_p,  # RequestData
    ctypes.c_ushort,  # RequestSize
    ctypes.c_void_p,  # RequestOptions (NULL)
    ctypes.c_void_p,  # ReplyBuffer
    ctypes.c_ulong,  # ReplySize
    ctypes.c_ulong,  # Timeout ms
]
_IcmpSendEcho.restype = ctypes.c_ulong  # number of replies

_IcmpCloseHandle = _iphlpapi.IcmpCloseHandle
_IcmpCloseHandle.argtypes = [ctypes.c_void_p]
_IcmpCloseHandle.restype = wintypes.BOOL


class _IpOptionInformation(ctypes.Structure):
    _fields_ = [
        ("Ttl", ctypes.c_ubyte),
        ("Tos", ctypes.c_ubyte),
        ("Flags", ctypes.c_ubyte),
        ("OptionsSize", ctypes.c_ubyte),
        ("OptionsData", ctypes.c_void_p),
    ]


class _IcmpEchoReply(ctypes.Structure):
    _fields_ = [
        ("Address", ctypes.c_ulong),
        ("Status", ctypes.c_ulong),
        ("RoundTripTime", ctypes.c_ulong),
        ("DataSize", ctypes.c_ushort),
        ("Reserved", ctypes.c_ushort),
        ("Data", ctypes.c_void_p),
        ("Options", _IpOptionInformation),
    ]


# Reply buffer: the struct, then the echoed data, then at least 8 spare bytes.
_REPLY_SIZE = ctypes.sizeof(_IcmpEchoReply) + len(_PAYLOAD) + 8

# ------------------------------------------------------------------ wlanapi

_wlanapi = ctypes.WinDLL(os.path.join(_SYSTEM32, "wlanapi.dll"))
_WLAN_API_VERSION = 2
_WLAN_CONNECTED = 1  # wlan_interface_state_connected
_WLAN_OPCODE_CURRENT_CONNECTION = 7
_WLAN_OPCODE_CHANNEL = 8
_WLAN_OPCODE_RSSI = 0x10000102
_WLAN_LIST_HEADER = 8  # dwNumberOfItems + dwIndex
_MAX_WLAN_INTERFACES = 64


class _Guid(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _WlanInterfaceInfo(ctypes.Structure):
    _fields_ = [
        ("guid", _Guid),
        ("description", ctypes.c_wchar * 256),
        ("state", ctypes.c_int),
    ]


class _WlanConnectionAttributes(ctypes.Structure):
    # Fields that hold the profile name, SSID and BSSID are declared only so that the
    # numbers after them land at the right offsets. They are never read.
    _fields_ = [
        ("isState", ctypes.c_int),
        ("connectionMode", ctypes.c_int),
        ("_profile_name", ctypes.c_wchar * 256),
        ("_ssid", ctypes.c_ubyte * 36),  # DOT11_SSID: ULONG length + UCHAR[32]
        ("bssType", ctypes.c_int),
        ("_bssid", ctypes.c_ubyte * 6),
        ("phyType", ctypes.c_int),
        ("phyIndex", ctypes.c_ulong),
        ("signalQuality", ctypes.c_ulong),
        ("rxRateKbps", ctypes.c_ulong),
        ("txRateKbps", ctypes.c_ulong),
    ]


_WlanOpenHandle = _wlanapi.WlanOpenHandle
_WlanOpenHandle.argtypes = [
    ctypes.c_ulong,
    ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_ulong),
    ctypes.POINTER(ctypes.c_void_p),
]
_WlanOpenHandle.restype = ctypes.c_ulong

_WlanCloseHandle = _wlanapi.WlanCloseHandle
_WlanCloseHandle.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_WlanCloseHandle.restype = ctypes.c_ulong

_WlanEnumInterfaces = _wlanapi.WlanEnumInterfaces
_WlanEnumInterfaces.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_WlanEnumInterfaces.restype = ctypes.c_ulong

_WlanQueryInterface = _wlanapi.WlanQueryInterface
_WlanQueryInterface.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(_Guid),
    ctypes.c_int,  # WLAN_INTF_OPCODE
    ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_ulong),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_ulong),
]
_WlanQueryInterface.restype = ctypes.c_ulong

_WlanFreeMemory = _wlanapi.WlanFreeMemory
_WlanFreeMemory.argtypes = [ctypes.c_void_p]
_WlanFreeMemory.restype = None


# ------------------------------------------------------------ pure helpers


def counter_delta(prev: int, cur: int) -> int:
    """Difference of a 32-bit counter, allowing one wrap."""
    return (cur - prev) % 2 ** 32


def _loss(lost: int, n: int) -> float | None:
    if n == 0:
        return None
    return round(lost * 100.0 / n, 1)


def _window_stats(values: list) -> dict:
    """Stats for a list of RTTs (float, or None for a lost ping), oldest first."""
    n = len(values)
    ok = [v for v in values if v is not None]
    lost = n - len(ok)
    last = values[-1] if values else None
    if not ok:
        return {
            "n": n,
            "last_ms": last,
            "avg_ms": None,
            "median_ms": None,
            "max_ms": None,
            "p95_ms": None,
            "jitter_ms": None,
            "loss_pct": _loss(lost, n),
            "spikes": 0,
        }
    k = len(ok)
    ordered = sorted(ok)
    med = statistics.median(ok)
    rank = (95 * k + 99) // 100  # ceil(0.95 * k) in integer arithmetic
    diffs = [abs(b - a) for a, b in itertools.pairwise(ok)]
    threshold = max(2 * med, med + 25)
    return {
        "n": n,
        "last_ms": last,
        "avg_ms": round(sum(ok) / k, 1),
        "median_ms": round(med, 1),
        "max_ms": round(ordered[-1], 1),
        "p95_ms": ordered[rank - 1],
        "jitter_ms": round(sum(diffs) / len(diffs), 1) if diffs else None,
        "loss_pct": _loss(lost, n),
        "spikes": sum(1 for v in ok if v > threshold),
    }


class PingWindow:
    """Rolling RTT window for one target. Thread-safe. Timestamps come from `clock`."""

    def __init__(self, window_s: float = 30.0, clock=time.monotonic) -> None:
        self._window_s = float(window_s)
        self._clock = clock
        self._lock = threading.Lock()
        self._samples = collections.deque()  # (timestamp, rtt_ms or None), oldest first
        self._sent = 0
        self._lost = 0
        self._worst = None

    def add(self, rtt_ms: float | None) -> None:
        value = None if rtt_ms is None else float(rtt_ms)
        with self._lock:
            now = self._clock()
            self._samples.append((now, value))
            self._evict(now)
            self._sent += 1
            if value is None:
                self._lost += 1
            elif self._worst is None or value > self._worst:
                self._worst = value

    def drain(self) -> dict:
        """Results since the previous drain(): worst successful RTT, sent and lost counts."""
        with self._lock:
            result = {"rtt_ms": self._worst, "sent": self._sent, "lost": self._lost}
            self._sent = 0
            self._lost = 0
            self._worst = None
            return result

    def stats(self) -> dict:
        with self._lock:
            self._evict(self._clock())
            values = [rtt for _, rtt in self._samples]
        return _window_stats(values)

    def _evict(self, now: float) -> None:
        cutoff = now - self._window_s
        while self._samples and self._samples[0][0] < cutoff:  # older than window_s
            self._samples.popleft()


def _per_second(before, after, elapsed: float, digits: int):
    if before is None or after is None or elapsed <= 0:
        return None
    return round(counter_delta(before, after) / elapsed, digits)


def _rates(iface_prev, iface, proto_prev, proto, now: float) -> dict:
    """Counter-derived values for one sample. Any missing baseline gives None."""
    out = {key: None for key in _RATE_KEYS}
    if iface_prev is not None and iface is not None:
        before = iface_prev[1]
        elapsed = now - iface_prev[0]
        out["in_errors"] = counter_delta(before["in_errors"], iface["in_errors"])
        out["in_discards"] = counter_delta(before["in_discards"], iface["in_discards"])
        out["out_errors"] = counter_delta(before["out_errors"], iface["out_errors"])
        out["out_discards"] = counter_delta(before["out_discards"], iface["out_discards"])
        if elapsed > 0:
            out["down_mbps"] = round(
                counter_delta(before["in_octets"], iface["in_octets"]) * 8 / elapsed / 1e6, 3
            )
            out["up_mbps"] = round(
                counter_delta(before["out_octets"], iface["out_octets"]) * 8 / elapsed / 1e6, 3
            )
    if proto_prev is not None:
        elapsed = now - proto_prev[0]
        before = proto_prev[1]
        out["tcp_retrans_per_s"] = _per_second(before["tcp_retrans"], proto["tcp_retrans"], elapsed, 2)
        out["udp_in_errors_per_s"] = _per_second(before["udp_in_errors"], proto["udp_in_errors"], elapsed, 2)
    return out


def _empty_wifi() -> dict:
    return {"signal_pct": None, "rssi_dbm": None, "rx_mbps": None, "tx_mbps": None, "channel": None}


# ------------------------------------------------------------------ readers


def find_route() -> dict:
    """Best route to 1.1.1.1 from the routing table. Sends nothing.

    Returns {"gateway": str|None, "if_index": int|None}. A NextHop of 0.0.0.0 (on-link) gives
    a gateway of None.
    """
    row = _MibIpForwardRow()
    destination = struct.unpack("<I", socket.inet_aton(CLOUDFLARE_IP))[0]
    if _GetBestRoute(destination, 0, ctypes.byref(row)) != 0:
        return {"gateway": None, "if_index": None}
    if_index = int(row.IfIndex) or None
    gateway = None
    if row.NextHop != 0:
        gateway = socket.inet_ntoa(struct.pack("<I", row.NextHop))
    return {"gateway": gateway, "if_index": if_index}


def read_adapter_counters(if_index: int) -> dict | None:
    """Counters and description of one interface, or None. The MAC address is never read."""
    if not isinstance(if_index, int) or isinstance(if_index, bool) or not 0 < if_index <= 0xFFFFFFFF:
        return None
    row = _MibIfRow()
    row.dwIndex = if_index
    if _GetIfEntry(ctypes.byref(row)) != 0:
        return None
    return {
        "description": row.bDescr.decode("mbcs", errors="replace").strip(),  # bytes up to the first NUL
        "if_type": int(row.dwType),
        "speed_bps": int(row.dwSpeed),
        "in_octets": int(row.dwInOctets),
        "out_octets": int(row.dwOutOctets),
        "in_errors": int(row.dwInErrors),
        "in_discards": int(row.dwInDiscards),
        "out_errors": int(row.dwOutErrors),
        "out_discards": int(row.dwOutDiscards),
    }


def _read_tcp_retrans(family: int) -> int | None:
    stats = _MibTcpStats()
    if _GetTcpStatisticsEx(ctypes.byref(stats), family) != 0:
        return None
    return int(stats.dwRetransSegs)


def _read_udp_in_errors(family: int) -> int | None:
    stats = _MibUdpStats()
    if _GetUdpStatisticsEx(ctypes.byref(stats), family) != 0:
        return None
    return int(stats.dwInErrors)


def _sum_families(reader) -> int | None:
    """Sum over AF_INET and AF_INET6. If either family cannot be read, the sum is None."""
    total = 0
    for family in (AF_INET, AF_INET6):
        value = reader(family)
        if value is None:
            return None
        total += value
    return total


def read_protocol_counters() -> dict:
    """System-wide TCP retransmitted segments and UDP receive errors, IPv4 plus IPv6."""
    return {
        "tcp_retrans": _sum_families(_read_tcp_retrans),
        "udp_in_errors": _sum_families(_read_udp_in_errors),
    }


# ------------------------------------------------------------------ ICMP


class IcmpEcho:
    """One ICMP handle (IcmpCreateFile). Use one instance per thread."""

    def __init__(self) -> None:
        handle = _IcmpCreateFile()
        if not handle or handle == _INVALID_HANDLE:
            raise OSError("IcmpCreateFile failed")
        self._handle = handle
        self._payload = ctypes.create_string_buffer(_PAYLOAD, len(_PAYLOAD))
        self._reply = ctypes.create_string_buffer(_REPLY_SIZE)

    def ping(self, ip: str, timeout_ms: int = PING_TIMEOUT_MS) -> float | None:
        """Round-trip time in ms, or None when the ping was lost or failed."""
        if self._handle is None:
            return None
        address = struct.unpack("<I", socket.inet_aton(ip))[0]
        replies = _IcmpSendEcho(
            self._handle,
            address,
            ctypes.addressof(self._payload),
            len(_PAYLOAD),
            None,
            ctypes.addressof(self._reply),
            _REPLY_SIZE,
            timeout_ms,
        )
        if replies < 1:
            return None
        reply = _IcmpEchoReply.from_buffer(self._reply)
        if reply.Status != 0:
            return None
        return float(reply.RoundTripTime)

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle:
            _IcmpCloseHandle(handle)


def _close_quietly(icmp):
    if icmp is not None:
        try:
            icmp.close()
        except Exception:
            pass
    return None


class _Pinger:
    """One daemon thread that pings `ip` every `interval_s` seconds and feeds `window`."""

    def __init__(self, ip: str, window: PingWindow, interval_s: float) -> None:
        self.ip = ip
        self.window = window
        self._interval_s = interval_s
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._run, name="netmon-ping", daemon=True)
        self._started = False

    def start(self) -> None:
        if not self._started and not self._stop_event.is_set():
            self._started = True
            self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def join(self, timeout: float) -> None:
        if self._started:
            self._thread.join(max(0.0, timeout))

    def alive(self) -> bool:
        return self._started and self._thread.is_alive()

    def _run(self) -> None:
        icmp = None
        while not self._stop_event.is_set():
            started = time.monotonic()
            try:
                if icmp is None:
                    icmp = IcmpEcho()
                self.window.add(icmp.ping(self.ip, PING_TIMEOUT_MS))
            except Exception:
                # Nothing was recorded for this round, so no loss is invented. Retry next round.
                icmp = _close_quietly(icmp)
            remaining = self._interval_s - (time.monotonic() - started)
            if remaining > 0:
                self._stop_event.wait(remaining)
        _close_quietly(icmp)


# ------------------------------------------------------------------ Wi-Fi


class _WlanClient:
    """Lazily opened WLAN client. Used at most once per second by NetworkCollector."""

    def __init__(self) -> None:
        self._handle = None

    def read(self, adapter_description: str | None) -> dict:
        try:
            if self._handle is None and not self._open():
                return _empty_wifi()
            item = self._find_interface(adapter_description or "")
            if item is None:
                return _empty_wifi()
            conn = self._query(item, _WLAN_OPCODE_CURRENT_CONNECTION, _WlanConnectionAttributes)
            if conn is None or conn.isState != _WLAN_CONNECTED:
                return _empty_wifi()
            channel = self._query(item, _WLAN_OPCODE_CHANNEL, ctypes.c_ulong)
            rssi = self._query(item, _WLAN_OPCODE_RSSI, ctypes.c_long)
            return {
                "signal_pct": int(conn.signalQuality),
                "rssi_dbm": None if rssi is None else int(rssi.value),
                "rx_mbps": round(conn.rxRateKbps / 1000.0, 1),
                "tx_mbps": round(conn.txRateKbps / 1000.0, 1),
                "channel": None if channel is None else int(channel.value),
            }
        except Exception:
            self.close()
            return _empty_wifi()

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle:
            _WlanCloseHandle(handle, None)

    def _open(self) -> bool:
        handle = ctypes.c_void_p()
        negotiated = ctypes.c_ulong(0)
        if _WlanOpenHandle(_WLAN_API_VERSION, None, ctypes.byref(negotiated), ctypes.byref(handle)) != 0:
            return False
        if not handle.value:
            return False
        self._handle = handle.value
        return True

    def _find_interface(self, description: str):
        head = ctypes.c_void_p()
        if _WlanEnumInterfaces(self._handle, None, ctypes.byref(head)) != 0 or not head.value:
            return None
        try:
            count = min(ctypes.c_ulong.from_address(head.value).value, _MAX_WLAN_INTERFACES)
            size = ctypes.sizeof(_WlanInterfaceInfo)
            raw = ctypes.string_at(head.value + _WLAN_LIST_HEADER, count * size)
            items = [
                _WlanInterfaceInfo.from_buffer_copy(raw[i * size:(i + 1) * size]) for i in range(count)
            ]
        finally:
            _WlanFreeMemory(head.value)
        wanted = description.strip().lower()
        if wanted:
            for item in items:
                if item.description.strip().lower() == wanted:
                    return item
        for item in items:
            if item.state == _WLAN_CONNECTED:
                return item
        return None

    def _query(self, item, opcode: int, ctype):
        size = ctypes.c_ulong(0)
        data = ctypes.c_void_p()
        kind = ctypes.c_ulong(0)
        status = _WlanQueryInterface(
            self._handle,
            ctypes.byref(item.guid),
            opcode,
            None,
            ctypes.byref(size),
            ctypes.byref(data),
            ctypes.byref(kind),
        )
        if status != 0 or not data.value:
            return None
        try:
            if size.value < ctypes.sizeof(ctype):
                return None
            return ctype.from_buffer_copy(ctypes.string_at(data.value, ctypes.sizeof(ctype)))
        finally:
            _WlanFreeMemory(data.value)


# ------------------------------------------------------------------ collector


def _target(pinger: _Pinger | None) -> dict | None:
    if pinger is None:
        return None
    drained = pinger.window.drain()
    return {"ip": pinger.ip, **drained, **pinger.window.stats()}


def _iface_baseline(now: float, if_index: int | None):
    if if_index is None:
        return None
    data = read_adapter_counters(if_index)
    return None if data is None else (now, data)


class NetworkCollector:
    """Pings the router, 1.1.1.1, 8.8.8.8 and an optional game server, and reads link counters.

    Call start() to run the ping threads and close() to stop them. sample() never blocks on
    the network: it only reads the ping windows and local counters.
    """

    def __init__(
        self,
        game_server: str | None = None,
        ping_interval_s: float = 0.25,
        window_s: float = 30.0,
    ) -> None:
        if not (ping_interval_s > 0 and window_s > 0):
            raise ValueError("ping_interval_s and window_s must be positive")
        game_ip = None if game_server is None else validate_game_server(game_server)
        self._lock = threading.Lock()
        self._interval_s = float(ping_interval_s)
        self._window_s = float(window_s)
        self._started = False
        self._closed = False
        self._retired = []  # replaced pingers whose threads may still be running
        self._wlan = _WlanClient()
        self._wifi_cache = None
        self._wifi_at = None

        route = find_route()
        self._gateway = route["gateway"]
        self._if_index = route["if_index"]
        self._route_checked_at = time.monotonic()
        self._router = self._make_pinger(self._gateway)
        self._cloudflare = self._make_pinger(CLOUDFLARE_IP)
        self._google = self._make_pinger(GOOGLE_IP)
        self._game_ip = game_ip
        self._game = self._make_pinger(game_ip)

        now = time.monotonic()
        self._iface_base = _iface_baseline(now, self._if_index)
        self._proto_base = (now, read_protocol_counters())

    # -- public ----------------------------------------------------------

    def start(self) -> None:
        with self._lock:
            if self._started or self._closed:
                return
            self._started = True
            for pinger in self._current():
                pinger.start()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            pingers = self._current() + self._retired
            self._retired = []
            wlan, self._wlan = self._wlan, None
        for pinger in pingers:
            pinger.stop()
        deadline = time.monotonic() + CLOSE_BUDGET_S
        for pinger in pingers:
            pinger.join(deadline - time.monotonic())
        if wlan is not None:
            wlan.close()

    def info(self) -> dict:
        with self._lock:
            gateway, if_index, game_ip = self._gateway, self._if_index, self._game_ip
        iface = None if if_index is None else read_adapter_counters(if_index)
        speed = iface["speed_bps"] if iface is not None else 0
        return {
            "adapter": (iface["description"] or None) if iface is not None else None,
            "gateway": gateway,
            "link_mbps": speed / 1e6 if speed > 0 else None,
            "targets": {
                "router": gateway,
                "cloudflare": CLOUDFLARE_IP,
                "google": GOOGLE_IP,
                "game": game_ip,
            },
        }

    def set_game_server(self, ip: str | None) -> None:
        """Set or clear (None) the game server. Invalid input raises ValueError and changes nothing."""
        new_ip = None if ip is None else validate_game_server(ip)
        with self._lock:
            if new_ip == self._game_ip:
                return
            old = self._game
            self._game_ip = new_ip
            self._game = self._make_pinger(new_ip)
            if old is not None:
                self._retire(old)
            self._start_if_running(self._game)

    def sample(self) -> dict:
        with self._lock:
            rerouted = self._refresh_route()
            now = time.monotonic()
            iface = None if self._if_index is None else read_adapter_counters(self._if_index)
            proto = read_protocol_counters()
            iface_prev = None if rerouted else self._iface_base
            proto_prev = None if rerouted else self._proto_base
            self._iface_base = None if iface is None else (now, iface)
            self._proto_base = (now, proto)
            rates = _rates(iface_prev, iface, proto_prev, proto, now)
            wifi = self._wifi(now, iface)
            targets = {
                "router": _target(self._router),
                "cloudflare": _target(self._cloudflare),
                "google": _target(self._google),
                "game": _target(self._game),
            }
        return {"targets": targets, **rates, "wifi": wifi}

    # -- internals (call with self._lock held) ---------------------------

    def _make_pinger(self, ip: str | None) -> _Pinger | None:
        if ip is None:
            return None
        return _Pinger(ip, PingWindow(self._window_s), self._interval_s)

    def _current(self) -> list:
        return [p for p in (self._router, self._cloudflare, self._google, self._game) if p is not None]

    def _start_if_running(self, pinger: _Pinger | None) -> None:
        if pinger is not None and self._started and not self._closed:
            pinger.start()

    def _retire(self, pinger: _Pinger) -> None:
        pinger.stop()
        self._retired = [p for p in self._retired if p.alive()]
        if pinger.alive():
            self._retired.append(pinger)

    def _refresh_route(self) -> bool:
        """Re-check the route at most every ROUTE_RECHECK_S. True when the route changed."""
        if self._closed:
            return False
        now = time.monotonic()
        if now - self._route_checked_at < ROUTE_RECHECK_S:
            return False
        self._route_checked_at = now
        route = find_route()
        if route["gateway"] == self._gateway and route["if_index"] == self._if_index:
            return False
        self._gateway = route["gateway"]
        self._if_index = route["if_index"]
        old = self._router
        self._router = self._make_pinger(self._gateway)
        if old is not None:
            self._retire(old)
        self._start_if_running(self._router)
        self._wifi_at = None
        return True

    def _wifi(self, now: float, iface: dict | None) -> dict | None:
        if iface is None or iface["if_type"] != IF_TYPE_IEEE80211 or self._closed or self._wlan is None:
            return None
        if self._wifi_at is None or now - self._wifi_at >= WIFI_QUERY_S:
            self._wifi_cache = self._wlan.read(iface["description"])
            self._wifi_at = now
        return dict(self._wifi_cache) if self._wifi_cache is not None else _empty_wifi()
