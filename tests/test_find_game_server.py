"""Tests for tools/find_game_server.py: synthetic packets, ranking, live Win32 helpers.

Nothing here captures traffic, opens a game process or binds port 8765. The live
tests only list processes and open a UDP socket on an ephemeral port.
"""

import contextlib
import io
import os
import socket
import struct
import subprocess
import sys
import types
import unittest
from unittest import mock

# tools/find_game_server.py imports on any platform: only its Windows queries and its raw capture need Windows.
WINDOWS = sys.platform == "win32"
HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS_DIR = os.path.join(os.path.dirname(HERE), "tools")
SCRIPT = os.path.join(TOOLS_DIR, "find_game_server.py")
sys.path.insert(0, TOOLS_DIR)

import find_game_server as fgs  # noqa: E402 - needs the sys.path.insert above (tools/ is not a package)

LOCAL = "192.168.1.10"
REMOTE = "203.0.113.7"
GAME_PORTS = {7777, 7778}


def make_ipv4(src, dst, proto, body, ihl_words=5, flags_frag=0, version=4):
    ihl = ihl_words * 4
    options = b"\x01" * max(0, ihl - 20)  # NOP option bytes
    header = struct.pack(
        "!BBHHHBBH4s4s",
        (version << 4) | ihl_words, 0, ihl + len(body), 0x1234, flags_frag,
        64, proto, 0, socket.inet_aton(src), socket.inet_aton(dst),
    )
    return header + options + body


def make_udp(sport, dport, data=b"x" * 8):
    return struct.pack("!HHHH", sport, dport, 8 + len(data), 0) + data


class ParseUdpTests(unittest.TestCase):
    def test_plain_udp_packet_is_parsed(self):
        packet = make_ipv4(LOCAL, REMOTE, 17, make_udp(7777, 5000))
        self.assertEqual(fgs.parse_udp(packet), (LOCAL, 7777, REMOTE, 5000, len(packet)))

    def test_ip_options_are_skipped(self):
        packet = make_ipv4(LOCAL, REMOTE, 17, make_udp(7777, 5000), ihl_words=6)
        self.assertEqual(fgs.parse_udp(packet), (LOCAL, 7777, REMOTE, 5000, len(packet)))

    def test_truncated_packets_are_ignored(self):
        packet = make_ipv4(LOCAL, REMOTE, 17, make_udp(7777, 5000))
        self.assertIsNone(fgs.parse_udp(b""))
        self.assertIsNone(fgs.parse_udp(packet[:10]))  # cut inside the IPv4 header
        self.assertIsNone(fgs.parse_udp(packet[:24]))  # cut inside the UDP header

    def test_tcp_is_ignored(self):
        packet = make_ipv4(LOCAL, REMOTE, 6, b"\x00" * 20)
        self.assertIsNone(fgs.parse_udp(packet))

    def test_non_ipv4_is_ignored(self):
        packet = make_ipv4(LOCAL, REMOTE, 17, make_udp(7777, 5000), version=6)
        self.assertIsNone(fgs.parse_udp(packet))

    def test_bad_ihl_is_ignored(self):
        packet = make_ipv4(LOCAL, REMOTE, 17, make_udp(7777, 5000), ihl_words=4)
        self.assertIsNone(fgs.parse_udp(packet))

    def test_later_fragment_is_ignored(self):
        packet = make_ipv4(LOCAL, REMOTE, 17, make_udp(7777, 5000), flags_frag=0x0010)
        self.assertIsNone(fgs.parse_udp(packet))

    def test_first_fragment_is_kept(self):
        packet = make_ipv4(LOCAL, REMOTE, 17, make_udp(7777, 5000), flags_frag=0x2000)
        self.assertEqual(fgs.parse_udp(packet), (LOCAL, 7777, REMOTE, 5000, len(packet)))


class ClassifyTests(unittest.TestCase):
    def test_outbound_from_game_port(self):
        parsed = (LOCAL, 7777, REMOTE, 5000, 60)
        self.assertEqual(fgs.classify(parsed, LOCAL, GAME_PORTS), (REMOTE, 5000, "out"))

    def test_inbound_to_game_port(self):
        parsed = (REMOTE, 5000, LOCAL, 7778, 60)
        self.assertEqual(fgs.classify(parsed, LOCAL, GAME_PORTS), (REMOTE, 5000, "in"))

    def test_other_ports_are_ignored(self):
        self.assertIsNone(fgs.classify((LOCAL, 4444, REMOTE, 5000, 60), LOCAL, GAME_PORTS))
        self.assertIsNone(fgs.classify((REMOTE, 5000, LOCAL, 4444, 60), LOCAL, GAME_PORTS))

    def test_other_local_addresses_are_ignored(self):
        self.assertIsNone(fgs.classify(("10.0.0.5", 7777, REMOTE, 5000, 60), LOCAL, GAME_PORTS))
        self.assertIsNone(fgs.classify((REMOTE, 5000, "10.0.0.5", 7777, 60), LOCAL, GAME_PORTS))

    def test_dns_port_is_excluded_both_ways(self):
        self.assertIsNone(fgs.classify((LOCAL, 7777, "8.8.8.8", 53, 60), LOCAL, GAME_PORTS))
        self.assertIsNone(fgs.classify(("8.8.8.8", 53, LOCAL, 7777, 60), LOCAL, GAME_PORTS))

    def test_multicast_broadcast_loopback_are_excluded(self):
        for remote in ("239.255.255.250", "255.255.255.255", "127.0.0.1"):
            self.assertIsNone(fgs.classify((LOCAL, 7777, remote, 1900, 60), LOCAL, GAME_PORTS), remote)
            self.assertIsNone(fgs.classify((remote, 1900, LOCAL, 7777, 60), LOCAL, GAME_PORTS), remote)

    def test_traffic_to_self_is_excluded(self):
        self.assertIsNone(fgs.classify((LOCAL, 7777, LOCAL, 7778, 60), LOCAL, GAME_PORTS))

    def test_unparsed_packet_is_ignored(self):
        self.assertIsNone(fgs.classify(None, LOCAL, GAME_PORTS))


class RankTests(unittest.TestCase):
    def test_add_packet_accumulates(self):
        counts = {}
        fgs.add_packet(counts, REMOTE, 5000, "out", 100)
        fgs.add_packet(counts, REMOTE, 5000, "in", 50)
        self.assertEqual(counts[(REMOTE, 5000)], {"out": 1, "in": 1, "bytes": 150})

    def test_rank_orders_by_total_packets_then_bytes(self):
        counts = {
            ("1.1.1.1", 5000): {"out": 3, "in": 1, "bytes": 400},
            ("2.2.2.2", 6000): {"out": 10, "in": 0, "bytes": 100},
            ("3.3.3.3", 7000): {"out": 2, "in": 2, "bytes": 900},
        }
        self.assertEqual(
            fgs.rank(counts),
            [
                ("2.2.2.2", 6000, 10, 0, 100),
                ("3.3.3.3", 7000, 2, 2, 900),
                ("1.1.1.1", 5000, 3, 1, 400),
            ],
        )

    def test_rank_of_nothing_is_empty(self):
        self.assertEqual(fgs.rank({}), [])


@unittest.skipUnless(WINDOWS, "needs Windows: it lists processes and UDP ports through Toolhelp and iphlpapi")
class LiveWin32Tests(unittest.TestCase):
    def test_find_pids_finds_this_process_by_exe_name(self):
        name = os.path.basename(sys.executable)
        self.assertIn(os.getpid(), fgs.find_pids(name))

    def test_find_pids_accepts_name_without_exe_suffix_any_case(self):
        stem = os.path.splitext(os.path.basename(sys.executable))[0]
        self.assertIn(os.getpid(), fgs.find_pids(stem))
        self.assertIn(os.getpid(), fgs.find_pids(stem.upper()))

    def test_find_pids_unknown_name_is_empty(self):
        self.assertEqual(fgs.find_pids("no-such-process-for-tests.exe"), [])

    def test_udp_ports_include_an_open_socket(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(("0.0.0.0", 0))
            port = sock.getsockname()[1]
            self.assertIn(port, fgs.udp_ports([os.getpid()]))
        finally:
            sock.close()

    def test_udp_ports_of_no_pids_is_empty(self):
        self.assertEqual(fgs.udp_ports([]), set())

    def test_local_ipv4_is_a_dotted_address(self):
        ip = fgs.local_ipv4()
        self.assertEqual(len(ip.split(".")), 4)
        self.assertNotEqual(ip, "0.0.0.0")

    def test_is_elevated_returns_bool(self):
        self.assertIsInstance(fgs.is_elevated(), bool)


class ScriptRunTests(unittest.TestCase):
    def _run(self, *args):
        return subprocess.run(
            [sys.executable, SCRIPT, *args],
            capture_output=True, text=True, timeout=60,
        )

    @unittest.skipUnless(WINDOWS, "needs Windows: it asks Windows whether this terminal is an administrator")
    def test_not_elevated_exits_3_with_instructions(self):
        if fgs.is_elevated():
            self.skipTest("this test process is elevated; the not-elevated path cannot run")
        result = self._run()
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("administrator", result.stdout.lower())
        self.assertIn("find_game_server.py", result.stdout)

    def test_help_states_the_rules(self):
        result = self._run("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = result.stdout.lower()
        for phrase in ("administrator", "in a match", "does not touch the game process", "anti-cheat"):
            self.assertIn(phrase, text)

    def test_seconds_out_of_range_is_rejected_before_capture(self):
        for value in ("2", "121", "abc"):
            result = self._run("--seconds", value)
            # argparse usage error; the capture path is never reached
            self.assertEqual(result.returncode, 2, value)
            self.assertNotIn("Traceback", result.stderr)


class FakeRawSocket:
    """Stands in for the raw socket: records calls, returns canned packets, then raises Ctrl+C."""

    def __init__(self, packets, fail_ioctl=False):
        self.calls = []
        self.closed = False
        self._packets = list(packets)
        self._fail_ioctl = fail_ioctl

    def bind(self, address):
        self.calls.append(("bind", address))

    def setsockopt(self, level, option, value):
        self.calls.append(("setsockopt", level, option, value))

    def ioctl(self, control, option):
        self.calls.append(("ioctl", control, option))
        if self._fail_ioctl:
            raise OSError(10022, "invalid argument")

    def settimeout(self, seconds):
        self.calls.append(("settimeout", seconds))

    def recv(self, size):
        if not self._packets:
            raise KeyboardInterrupt
        return self._packets.pop(0)

    def close(self):
        self.closed = True


@unittest.skipUnless(WINDOWS, "needs Windows: capture() uses the Windows raw-socket control SIO_RCVALL")
class CaptureTests(unittest.TestCase):
    """capture() with a fake raw socket: option sequence, classification and cleanup."""

    def test_capture_sets_up_reads_and_turns_capture_off_on_ctrl_c(self):
        inbound = make_ipv4(REMOTE, LOCAL, 17, make_udp(5000, 7777))
        outbound = make_ipv4(LOCAL, REMOTE, 17, make_udp(7778, 5000))
        other = make_ipv4(LOCAL, REMOTE, 17, make_udp(4444, 5000))  # not a game port
        fake = FakeRawSocket([inbound, outbound, other])
        counts = {}
        with mock.patch.object(fgs.socket, "socket", return_value=fake), \
                mock.patch.object(fgs, "find_pids", return_value=[1234]), \
                mock.patch.object(fgs, "udp_ports", return_value=GAME_PORTS):
            with self.assertRaises(KeyboardInterrupt):
                fgs.capture(LOCAL, "game.exe", 60, counts)
        self.assertEqual(fake.calls[0], ("bind", (LOCAL, 0)))
        self.assertIn(("setsockopt", socket.IPPROTO_IP, socket.IP_HDRINCL, 1), fake.calls)
        self.assertIn(("ioctl", socket.SIO_RCVALL, 3), fake.calls)
        self.assertEqual(fake.calls[-1], ("ioctl", socket.SIO_RCVALL, socket.RCVALL_OFF))
        self.assertTrue(fake.closed)
        self.assertEqual(counts[(REMOTE, 5000)]["in"], 1)
        self.assertEqual(counts[(REMOTE, 5000)]["out"], 1)
        self.assertEqual(counts[(REMOTE, 5000)]["bytes"], len(inbound) + len(outbound))
        self.assertEqual(len(counts), 1)

    def test_failed_ioctl_still_closes_the_socket(self):
        fake = FakeRawSocket([], fail_ioctl=True)
        with mock.patch.object(fgs.socket, "socket", return_value=fake):
            with self.assertRaises(OSError):
                fgs.capture(LOCAL, "game.exe", 60, {})
        self.assertEqual(fake.calls, [("bind", (LOCAL, 0)),
                                      ("setsockopt", socket.IPPROTO_IP, socket.IP_HDRINCL, 1),
                                      ("ioctl", socket.SIO_RCVALL, 3)])
        self.assertTrue(fake.closed)


class MainFlowTests(unittest.TestCase):
    """Exit codes and output of main() with the Windows queries and capture replaced by fakes.

    No raw socket is created and no process is inspected beyond the mocked calls.
    """

    def _main(self, pids, fake_capture=None):
        with contextlib.ExitStack() as stack:
            # main() checks the platform first. The four Windows queries and the capture are faked here, so the
            # check is told it is on Windows and the flow after it is what these tests cover.
            stack.enter_context(mock.patch.object(fgs, "sys", types.SimpleNamespace(platform="win32")))
            stack.enter_context(mock.patch.object(fgs, "is_elevated", return_value=True))
            stack.enter_context(mock.patch.object(fgs, "find_pids", return_value=pids))
            stack.enter_context(mock.patch.object(fgs, "local_ipv4", return_value=LOCAL))
            stack.enter_context(mock.patch.object(fgs, "capture", side_effect=fake_capture or (lambda *a: None)))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = fgs.main(["--seconds", "3"])
        return code, out.getvalue()

    @staticmethod
    def _fake_game_traffic(packets, interrupt=False):
        def fake(local_ip, process, seconds, counts):
            for _ in range(packets):
                fgs.add_packet(counts, REMOTE, 5000, "out", 120)
            if interrupt:
                raise KeyboardInterrupt
        return fake

    def test_game_not_running_exits_2(self):
        code, out = self._main(pids=[])
        self.assertEqual(code, 2)
        self.assertIn("not running", out)

    def test_os_error_exits_4_with_one_line(self):
        def boom(*_args):
            raise OSError(10013, "An attempt was made to access a socket in a forbidden way")

        code, out = self._main(pids=[1234], fake_capture=boom)
        self.assertEqual(code, 4)
        self.assertNotIn("Traceback", out)
        self.assertTrue(out.strip().splitlines()[-1].startswith("Error: "), out)

    def test_server_found_exits_0_and_prints_ip(self):
        code, out = self._main(pids=[1234], fake_capture=self._fake_game_traffic(60))
        self.assertEqual(code, 0)
        self.assertIn("Likely match server: " + REMOTE, out)
        self.assertIn("Paste this IP into the Match server box in the monitor.", out)
        self.assertIn("Windows Firewall can hide inbound packets", out)

    def test_busiest_remote_under_fifty_packets_exits_1(self):
        code, out = self._main(pids=[1234], fake_capture=self._fake_game_traffic(49))
        self.assertEqual(code, 1)
        self.assertNotIn("Likely match server", out)

    def test_no_traffic_exits_1(self):
        code, out = self._main(pids=[1234], fake_capture=self._fake_game_traffic(0))
        self.assertEqual(code, 1)
        self.assertIn("No game UDP traffic", out)

    def test_ctrl_c_during_capture_still_reports(self):
        code, out = self._main(pids=[1234], fake_capture=self._fake_game_traffic(50, interrupt=True))
        self.assertEqual(code, 0)
        self.assertIn("Stopped early", out)
        self.assertIn("Likely match server: " + REMOTE, out)

    def test_at_most_five_remotes_are_printed(self):
        def many(local_ip, process, seconds, counts):
            for i in range(8):
                fgs.add_packet(counts, "203.0.113.%d" % (10 + i), 5000, "out", 100)

        code, out = self._main(pids=[1234], fake_capture=many)
        rows = [line for line in out.splitlines() if line.startswith("  203.0.113.")]
        self.assertEqual(len(rows), 5)
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
