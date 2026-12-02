"""Find the IP of the game's match server by reading IPv4/UDP packet headers.

Run from an administrator terminal while you are in a match:

    python tools\\find_game_server.py [--process NAME] [--seconds N]

The tool lists process names and the UDP ports the game owns (toolhelp snapshot
and GetExtendedUdpTable). It never opens a handle to the game process, never
injects into it and never reads its files. It reads only the IPv4 and UDP
headers of packets on the local address, keeps, decodes, prints or saves no
payload bytes, writes nothing to disk and sends no packets.
"""

import argparse
import ctypes
import ipaddress
import os
import socket
import struct
import sys
import time

DEFAULT_PROCESS = "WardogsClient-Win64-Shipping.exe"
MIN_SECONDS = 3
MAX_SECONDS = 120
DEFAULT_SECONDS = 10
MIN_PACKETS = 50
MAX_REMOTES = 5
PORT_REFRESH_SECONDS = 1.0
RECV_TIMEOUT_SECONDS = 0.2
DNS_PORT = 53
IPPROTO_UDP = 17
# Windows RCVALL_IPLEVEL (value 3). Python's socket module does not export this name,
# only RCVALL_OFF, RCVALL_ON, RCVALL_SOCKETLEVELONLY and RCVALL_MAX.
RCVALL_IPLEVEL = 3

EXIT_OK = 0
EXIT_NO_TRAFFIC = 1
EXIT_GAME_NOT_FOUND = 2
EXIT_NOT_ELEVATED = 3
EXIT_OS_ERROR = 4
EXIT_CANCELLED = 130  # Ctrl+C outside the capture window (not in the brief)

TH32CS_SNAPPROCESS = 0x00000002
ERROR_NO_MORE_FILES = 18
ERROR_INSUFFICIENT_BUFFER = 122
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
AF_INET = 2
UDP_TABLE_OWNER_PID = 1
UDP_ROW_BYTES = 12  # localAddr, localPort, owningPid: three DWORDs

FIREWALL_NOTE = (
    "Note: Windows Firewall can hide inbound packets from this kind of capture, "
    "so an inbound count of 0 does not mean the server is silent."
)

HELP_DESCRIPTION = (
    "Finds the IP of the game's match server by reading IPv4/UDP packet headers.\n"
    "Run this from an administrator terminal while you are in a match.\n"
    "It does not touch the game process: it only lists process names and the UDP\n"
    "ports the game has open. Payload bytes are never kept, printed or saved, and\n"
    "nothing is written to disk. Some anti-cheat systems dislike packet-capture\n"
    "tools, so using it is your choice."
)

HELP_EPILOG = (
    "Exit codes: 0 match server found; 1 no qualifying traffic; 2 game process not "
    "running; 3 not administrator (nothing captured); 4 operating-system error."
)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32),
        ("cntUsage", ctypes.c_uint32),
        ("th32ProcessID", ctypes.c_uint32),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", ctypes.c_uint32),
        ("cntThreads", ctypes.c_uint32),
        ("th32ParentProcessID", ctypes.c_uint32),
        ("pcPriClassBase", ctypes.c_int32),
        ("dwFlags", ctypes.c_uint32),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


if sys.platform == "win32":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    _kernel32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    _kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    _kernel32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    _kernel32.Process32FirstW.restype = ctypes.c_int
    _kernel32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    _kernel32.Process32NextW.restype = ctypes.c_int
    _kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    _kernel32.CloseHandle.restype = ctypes.c_int

    _iphlpapi.GetExtendedUdpTable.argtypes = [
        ctypes.c_void_p,                   # pUdpTable (NULL asks for the size)
        ctypes.POINTER(ctypes.c_uint32),   # pdwSize
        ctypes.c_int,                      # bOrder
        ctypes.c_uint32,                   # ulAf
        ctypes.c_int,                      # TableClass
        ctypes.c_uint32,                   # Reserved
    ]
    _iphlpapi.GetExtendedUdpTable.restype = ctypes.c_uint32

    _shell32.IsUserAnAdmin.argtypes = []
    _shell32.IsUserAnAdmin.restype = ctypes.c_int


# ---------------------------------------------------------------- Windows queries

def is_elevated():
    """True when this process runs with administrator rights. Never elevates."""
    return bool(_shell32.IsUserAnAdmin())


def _exe_name(name):
    name = name.strip().lower()
    return name if name.endswith(".exe") else name + ".exe"


def _display_name(name):
    name = name.strip()
    return name if name.lower().endswith(".exe") else name + ".exe"


def find_pids(name):
    """PIDs whose executable name equals `name` (case-insensitive, .exe optional).

    Uses a toolhelp snapshot only; no process handle is opened.
    """
    wanted = _exe_name(name)
    snapshot = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot is None or snapshot == INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error())
    pids = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ctypes.set_last_error(0)
        ok = _kernel32.Process32FirstW(snapshot, ctypes.pointer(entry))
        while ok:
            if entry.szExeFile.lower() == wanted:
                pids.append(entry.th32ProcessID)
            ok = _kernel32.Process32NextW(snapshot, ctypes.pointer(entry))
        err = ctypes.get_last_error()
        if err not in (0, ERROR_NO_MORE_FILES):
            raise ctypes.WinError(err)
    finally:
        _kernel32.CloseHandle(snapshot)
    return pids


def _get_udp_table(buffer_ptr, size):
    return _iphlpapi.GetExtendedUdpTable(
        buffer_ptr, ctypes.pointer(size), 0, AF_INET, UDP_TABLE_OWNER_PID, 0
    )


def _udp_table_bytes():
    """Raw MIB_UDPTABLE_OWNER_PID bytes. Retries while the table grows."""
    size = ctypes.c_uint32(0)
    rc = _get_udp_table(None, size)
    if rc == 0:
        return b""
    for _ in range(5):
        if rc != ERROR_INSUFFICIENT_BUFFER:
            break
        buf = ctypes.create_string_buffer(max(size.value, 4))
        rc = _get_udp_table(ctypes.cast(buf, ctypes.c_void_p), size)
        if rc == 0:
            return buf.raw[: size.value]
    raise ctypes.WinError(rc)


def udp_ports(pids):
    """Local IPv4 UDP ports owned by any of `pids`.

    Rows are (localAddr, localPort, owningPid) DWORDs; the port is in network
    byte order in the low 16 bits.
    """
    wanted = set(pids)
    if not wanted:
        return set()
    raw = _udp_table_bytes()
    if len(raw) < 4:
        return set()
    (count,) = struct.unpack_from("<I", raw, 0)
    count = min(count, (len(raw) - 4) // UDP_ROW_BYTES)
    ports = set()
    for i in range(count):
        _local_addr, local_port, owning_pid = struct.unpack_from(
            "<III", raw, 4 + i * UDP_ROW_BYTES
        )
        if owning_pid in wanted:
            ports.add(socket.ntohs(local_port & 0xFFFF))
    return ports


def local_ipv4():
    """Source address the OS uses for the default route. A UDP connect sends nothing."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("1.1.1.1", 9))
        ip = sock.getsockname()[0]
    finally:
        sock.close()
    if ip == "0.0.0.0":
        raise OSError("no IPv4 address on the default route")
    return ip


# ---------------------------------------------------------------- packet logic

def parse_udp(packet):
    """(src_ip, src_port, dst_ip, dst_port, total_len) for an IPv4/UDP packet, else None.

    Reads only header bytes. Honours the IHL field. Returns None for non-IPv4,
    non-UDP, truncated packets and fragments after the first (non-zero offset).
    """
    if len(packet) < 20 or packet[0] >> 4 != 4:
        return None
    ihl = (packet[0] & 0x0F) * 4
    if ihl < 20 or len(packet) < ihl + 8:
        return None
    if packet[9] != IPPROTO_UDP:
        return None
    (flags_and_offset,) = struct.unpack_from("!H", packet, 6)
    if flags_and_offset & 0x1FFF:
        return None
    (total_len,) = struct.unpack_from("!H", packet, 2)
    src_ip = socket.inet_ntoa(packet[12:16])
    dst_ip = socket.inet_ntoa(packet[16:20])
    src_port, dst_port = struct.unpack_from("!HH", packet, ihl)
    return src_ip, src_port, dst_ip, dst_port, total_len


def _excluded_remote(ip):
    addr = ipaddress.IPv4Address(ip)
    return addr.is_multicast or addr.is_loopback or ip == "255.255.255.255"


def classify(parsed, local_ip, ports):
    """(remote_ip, remote_port, "out" | "in") for game UDP traffic with a remote host, else None."""
    if parsed is None:
        return None
    src_ip, src_port, dst_ip, dst_port, _total_len = parsed
    if src_ip == local_ip and src_port in ports:
        remote_ip, remote_port, direction = dst_ip, dst_port, "out"
    elif dst_ip == local_ip and dst_port in ports:
        remote_ip, remote_port, direction = src_ip, src_port, "in"
    else:
        return None
    if remote_ip == local_ip or remote_port == DNS_PORT or _excluded_remote(remote_ip):
        return None
    return remote_ip, remote_port, direction


def add_packet(counts, remote_ip, remote_port, direction, nbytes):
    entry = counts.setdefault((remote_ip, remote_port), {"out": 0, "in": 0, "bytes": 0})
    entry[direction] += 1
    entry["bytes"] += nbytes


def rank(counts):
    """Rows (ip, port, out, in, bytes), most total packets first, then most bytes."""
    rows = [
        (ip, port, entry["out"], entry["in"], entry["bytes"])
        for (ip, port), entry in counts.items()
    ]
    rows.sort(key=lambda r: (-(r[2] + r[3]), -r[4], r[0], r[1]))
    return rows


# ---------------------------------------------------------------- capture

def _receive_loop(sock, local_ip, process_name, seconds, counts):
    sock.settimeout(RECV_TIMEOUT_SECONDS)
    deadline = time.monotonic() + seconds
    ports = set()
    next_port_read = 0.0
    while True:
        now = time.monotonic()
        if now >= deadline:
            return
        if now >= next_port_read:
            ports = udp_ports(find_pids(process_name))
            next_port_read = now + PORT_REFRESH_SECONDS
        try:
            packet = sock.recv(65535)
        except socket.timeout:
            continue
        parsed = parse_udp(packet)
        del packet  # only the parsed header fields are kept
        hit = classify(parsed, local_ip, ports)
        if hit is not None:
            remote_ip, remote_port, direction = hit
            add_packet(counts, remote_ip, remote_port, direction, parsed[4])


def capture(local_ip, process_name, seconds, counts):
    """Raw IPv4 capture on local_ip (SIO_RCVALL, IP level). Turns capture off in a finally."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_IP)
    try:
        sock.bind((local_ip, 0))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_HDRINCL, 1)
        sock.ioctl(socket.SIO_RCVALL, RCVALL_IPLEVEL)
        try:
            _receive_loop(sock, local_ip, process_name, seconds, counts)
        finally:
            try:
                sock.ioctl(socket.SIO_RCVALL, socket.RCVALL_OFF)
            except OSError:
                pass
    finally:
        sock.close()


# ---------------------------------------------------------------- output

def not_elevated_text():
    folder = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return "\n".join([
        "Not running as administrator, so nothing was captured.",
        "Without administrator rights Windows does not show the remote addresses of UDP",
        "traffic, and this tool does not try to raise its own rights.",
        "",
        "How to run it:",
        "  1. Start menu: search for 'Terminal', right-click it, choose 'Run as administrator',",
        "     and accept the Windows prompt yourself.",
        "  2. cd \"" + folder + "\"",
        "  3. Start a match in the game, then run:",
        "       python tools\\find_game_server.py",
    ])


def report(counts):
    rows = rank(counts)
    if not rows:
        print("No game UDP traffic with a remote host was seen.")
        print("Run this during a match, while the game is connected to its server.")
        return EXIT_NO_TRAFFIC
    top = rows[:MAX_REMOTES]
    print("Remotes (most packets first):")
    print("  {:<24} {:>7} {:>7} {:>10}".format("remote IP:port", "out", "in", "KB"))
    for ip, port, out, inbound, nbytes in top:
        print("  {:<24} {:>7} {:>7} {:>10.1f}".format(
            ip + ":" + str(port), out, inbound, nbytes / 1024.0))
    best_ip, _port, out, inbound, _nbytes = rows[0]
    if out + inbound < MIN_PACKETS:
        print("The busiest remote has only {} packets (need {}).".format(out + inbound, MIN_PACKETS))
        print("Run this during a match, while the game is connected to its server.")
        return EXIT_NO_TRAFFIC
    print("Likely match server: " + best_ip)
    print("Paste this IP into the Match server box in the monitor.")
    print(FIREWALL_NOTE)
    return EXIT_OK


# ---------------------------------------------------------------- command line

def _seconds(text):
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a whole number from %d to %d" % (MIN_SECONDS, MAX_SECONDS)) from None
    if not MIN_SECONDS <= value <= MAX_SECONDS:
        raise argparse.ArgumentTypeError("must be from %d to %d" % (MIN_SECONDS, MAX_SECONDS))
    return value


def build_parser():
    parser = argparse.ArgumentParser(
        description=HELP_DESCRIPTION,
        epilog=HELP_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--process", default=DEFAULT_PROCESS,
        help="game executable name, .exe optional (default: %s)" % DEFAULT_PROCESS,
    )
    parser.add_argument(
        "--seconds", type=_seconds, default=DEFAULT_SECONDS,
        help="how long to capture, %d to %d seconds (default: %d)" % (MIN_SECONDS, MAX_SECONDS, DEFAULT_SECONDS),
    )
    return parser


def _run(args):
    if sys.platform != "win32":
        print("Error: this tool only runs on Windows.")
        return EXIT_OS_ERROR
    if not is_elevated():
        print(not_elevated_text())
        return EXIT_NOT_ELEVATED
    if not find_pids(args.process):
        print("Game process %s is not running. Start the game, join a match, then run this again."
              % _display_name(args.process))
        return EXIT_GAME_NOT_FOUND
    local_ip = local_ipv4()
    print("Capturing IPv4/UDP headers on %s for %d seconds. Payloads are not kept. Ctrl+C stops early."
          % (local_ip, args.seconds))
    counts = {}
    try:
        capture(local_ip, args.process, args.seconds, counts)
    except KeyboardInterrupt:
        print("Stopped early; showing what was captured.")
    return report(counts)


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return _run(args)
    except KeyboardInterrupt:
        print("Cancelled.")
        return EXIT_CANCELLED
    except OSError as exc:
        message = exc.strerror or str(exc)
        print("Error: " + " ".join(str(message).split()))
        return EXIT_OS_ERROR


if __name__ == "__main__":
    sys.exit(main())
