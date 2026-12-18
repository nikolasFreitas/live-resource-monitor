"""Tests for live_resource_monitor/netmon.py. Run from the project root:

    python -m pytest tests -v

The live tests use this PC's real route. They send ICMP echo only to the default gateway,
1.1.1.1, 8.8.8.8 and 192.0.2.1 (a test-net address that is expected to read 100 % loss), and to
127.0.0.1, which never leaves the PC.
"""

import ipaddress
import os
import sys
import time
import unittest
from unittest import mock

if sys.platform != "win32":
    # netmon.py calls ctypes.WinDLL when it is imported, so nothing in this file can run off Windows.
    raise unittest.SkipTest("needs Windows: netmon.py loads the Windows network DLLs (iphlpapi, wlanapi) on import")

from live_resource_monitor import netmon  # noqa: E402 - the Windows check above must run first (netmon loads DLLs)

SAMPLE_KEYS = {
    "targets",
    "down_mbps",
    "up_mbps",
    "in_errors",
    "in_discards",
    "out_errors",
    "out_discards",
    "tcp_retrans_per_s",
    "udp_in_errors_per_s",
    "wifi",
}
TARGET_KEYS = {
    "ip",
    "rtt_ms",
    "sent",
    "lost",
    "n",
    "last_ms",
    "avg_ms",
    "median_ms",
    "max_ms",
    "p95_ms",
    "jitter_ms",
    "loss_pct",
    "spikes",
}
WIFI_KEYS = {"signal_pct", "rssi_dbm", "rx_mbps", "tx_mbps", "channel"}
INFO_KEYS = {"adapter", "gateway", "link_mbps", "targets"}
ADAPTER_KEYS = {
    "description",
    "if_type",
    "speed_bps",
    "in_octets",
    "out_octets",
    "in_errors",
    "in_discards",
    "out_errors",
    "out_discards",
}
PROTOCOL_KEYS = {"tcp_retrans", "udp_in_errors"}


class FakeClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _empty_stats() -> dict:
    return {
        "n": 0,
        "last_ms": None,
        "avg_ms": None,
        "median_ms": None,
        "max_ms": None,
        "p95_ms": None,
        "jitter_ms": None,
        "loss_pct": None,
        "spikes": 0,
    }


def _window_with(values, clock=None) -> netmon.PingWindow:
    window = netmon.PingWindow(30.0, clock=clock or FakeClock())
    for value in values:
        window.add(value)
    return window


class CounterDeltaTests(unittest.TestCase):
    def test_plain_difference(self):
        self.assertEqual(netmon.counter_delta(100, 150), 50)

    def test_no_change_is_zero(self):
        self.assertEqual(netmon.counter_delta(7, 7), 0)

    def test_single_wrap(self):
        self.assertEqual(netmon.counter_delta(2 ** 32 - 10, 5), 15)

    def test_largest_wrapped_step(self):
        self.assertEqual(netmon.counter_delta(5, 2 ** 32 - 1), 2 ** 32 - 6)


class PingWindowStatsTests(unittest.TestCase):
    def test_empty_window(self):
        self.assertEqual(_window_with([]).stats(), _empty_stats())

    def test_all_lost(self):
        stats = _window_with([None, None, None]).stats()
        self.assertEqual(stats["n"], 3)
        self.assertIsNone(stats["last_ms"])
        self.assertIsNone(stats["avg_ms"])
        self.assertIsNone(stats["median_ms"])
        self.assertIsNone(stats["max_ms"])
        self.assertIsNone(stats["p95_ms"])
        self.assertIsNone(stats["jitter_ms"])
        self.assertEqual(stats["loss_pct"], 100.0)
        self.assertEqual(stats["spikes"], 0)

    def test_one_value(self):
        stats = _window_with([12]).stats()
        self.assertEqual(stats["n"], 1)
        self.assertEqual(stats["last_ms"], 12.0)
        self.assertEqual(stats["avg_ms"], 12.0)
        self.assertEqual(stats["median_ms"], 12.0)
        self.assertEqual(stats["max_ms"], 12.0)
        self.assertEqual(stats["p95_ms"], 12.0)
        self.assertIsNone(stats["jitter_ms"])
        self.assertEqual(stats["loss_pct"], 0.0)
        self.assertEqual(stats["spikes"], 0)

    def test_mixed_window(self):
        stats = _window_with([10, 20, None, 30, 40]).stats()
        self.assertEqual(stats["n"], 5)
        self.assertEqual(stats["last_ms"], 40.0)
        self.assertEqual(stats["avg_ms"], 25.0)
        self.assertEqual(stats["median_ms"], 25.0)
        self.assertEqual(stats["max_ms"], 40.0)
        self.assertEqual(stats["p95_ms"], 40.0)
        self.assertEqual(stats["jitter_ms"], 10.0)
        self.assertEqual(stats["loss_pct"], 20.0)
        self.assertEqual(stats["spikes"], 0)

    def test_last_is_none_when_newest_was_lost(self):
        self.assertIsNone(_window_with([10, None]).stats()["last_ms"])

    def test_p95_nearest_rank(self):
        self.assertEqual(_window_with(range(1, 21)).stats()["p95_ms"], 19.0)
        self.assertEqual(_window_with(range(1, 11)).stats()["p95_ms"], 10.0)
        self.assertEqual(_window_with(range(1, 101)).stats()["p95_ms"], 95.0)

    def test_jitter_uses_consecutive_successful_pings(self):
        self.assertEqual(_window_with([10, None, 20]).stats()["jitter_ms"], 10.0)
        self.assertEqual(_window_with([10, 20, 15]).stats()["jitter_ms"], 7.5)

    def test_spike_threshold_uses_twice_median(self):
        self.assertEqual(_window_with([10, 10, 10, 10, 35]).stats()["spikes"], 0)
        self.assertEqual(_window_with([10, 10, 10, 10, 36]).stats()["spikes"], 1)

    def test_spike_threshold_uses_median_plus_25(self):
        self.assertEqual(_window_with([1, 1, 1, 1, 26]).stats()["spikes"], 0)
        self.assertEqual(_window_with([1, 1, 1, 1, 27]).stats()["spikes"], 1)

    def test_eviction_is_by_age_over_window(self):
        clock = FakeClock(0.0)
        window = netmon.PingWindow(30.0, clock=clock)
        window.add(10.0)
        clock.now = 30.0
        self.assertEqual(window.stats()["n"], 1)
        clock.now = 30.5
        self.assertEqual(window.stats()["n"], 0)

    def test_stats_cover_only_the_last_window(self):
        clock = FakeClock(0.0)
        window = netmon.PingWindow(30.0, clock=clock)
        window.add(10.0)
        clock.now = 20.0
        window.add(20.0)
        clock.now = 35.0
        stats = window.stats()
        self.assertEqual(stats["n"], 1)
        self.assertEqual(stats["avg_ms"], 20.0)


class PingWindowDrainTests(unittest.TestCase):
    def test_drain_returns_worst_and_resets(self):
        window = _window_with([10, 50, None, 20])
        self.assertEqual(window.drain(), {"rtt_ms": 50.0, "sent": 4, "lost": 1})
        self.assertEqual(window.drain(), {"rtt_ms": None, "sent": 0, "lost": 0})

    def test_drain_when_all_lost(self):
        window = _window_with([None, None])
        self.assertEqual(window.drain(), {"rtt_ms": None, "sent": 2, "lost": 2})

    def test_drain_keeps_a_spike_between_samples(self):
        window = _window_with([12, 300, 15])
        self.assertEqual(window.drain()["rtt_ms"], 300.0)

    def test_drain_is_not_limited_by_the_window(self):
        clock = FakeClock(0.0)
        window = netmon.PingWindow(30.0, clock=clock)
        window.add(99.0)
        clock.now = 1000.0
        self.assertEqual(window.drain(), {"rtt_ms": 99.0, "sent": 1, "lost": 0})
        self.assertEqual(window.stats(), _empty_stats())


class FakeCollectorTestCase(unittest.TestCase):
    """NetworkCollector with the route, counters and clock replaced. No pings are started."""

    def setUp(self):
        self.clock = FakeClock(100.0)
        self.route = {"gateway": "192.168.1.1", "if_index": 7}
        self.iface = _iface()
        self.proto = {"tcp_retrans": 10, "udp_in_errors": 3}
        patchers = (
            mock.patch.object(netmon.time, "monotonic", self.clock),
            mock.patch.object(netmon, "find_route", side_effect=lambda: dict(self.route)),
            mock.patch.object(
                netmon,
                "read_adapter_counters",
                side_effect=lambda index: None if self.iface is None else dict(self.iface),
            ),
            mock.patch.object(netmon, "read_protocol_counters", side_effect=lambda: dict(self.proto)),
        )
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)


def _iface(if_type=6, in_octets=1000, out_octets=500, description="Test adapter"):
    return {
        "description": description,
        "if_type": if_type,
        "speed_bps": 1_000_000_000,
        "in_octets": in_octets,
        "out_octets": out_octets,
        "in_errors": 0,
        "in_discards": 0,
        "out_errors": 0,
        "out_discards": 0,
    }


class CollectorStateTests(FakeCollectorTestCase):
    def test_targets_exist_before_any_ping(self):
        collector = netmon.NetworkCollector(game_server="192.0.2.1")
        try:
            targets = collector.sample()["targets"]
        finally:
            collector.close()
        self.assertEqual(targets["router"]["ip"], "192.168.1.1")
        self.assertEqual(targets["cloudflare"]["ip"], "1.1.1.1")
        self.assertEqual(targets["google"]["ip"], "8.8.8.8")
        self.assertEqual(targets["game"]["ip"], "192.0.2.1")
        for name in ("router", "cloudflare", "google", "game"):
            with self.subTest(target=name):
                self.assertEqual(set(targets[name]), TARGET_KEYS)
                self.assertEqual(targets[name]["n"], 0)

    def test_route_recheck_every_five_seconds_and_change_resets_rates(self):
        collector = netmon.NetworkCollector()
        try:
            self.clock.now = 101.0
            self.iface["in_octets"] = 2000
            first = collector.sample()
            self.assertAlmostEqual(first["down_mbps"], 0.008, places=3)
            self.assertEqual(first["targets"]["router"]["ip"], "192.168.1.1")

            self.route = {"gateway": "192.168.1.254", "if_index": 9}
            self.clock.now = 102.0  # less than 5 s since the last route check
            self.iface["in_octets"] = 3000
            not_yet = collector.sample()
            self.assertEqual(not_yet["targets"]["router"]["ip"], "192.168.1.1")
            self.assertAlmostEqual(not_yet["down_mbps"], 0.008, places=3)

            self.clock.now = 107.0  # route re-checked, and it changed
            self.iface["in_octets"] = 4000
            changed = collector.sample()
            self.assertEqual(changed["targets"]["router"]["ip"], "192.168.1.254")
            self.assertEqual(changed["targets"]["router"]["n"], 0)
            self.assertIsNone(changed["down_mbps"])
            self.assertIsNone(changed["up_mbps"])
            self.assertIsNone(changed["in_errors"])
            self.assertIsNone(changed["tcp_retrans_per_s"])
            self.assertIsNone(changed["udp_in_errors_per_s"])

            self.clock.now = 108.0
            self.iface["in_octets"] = 5000
            after = collector.sample()
            self.assertAlmostEqual(after["down_mbps"], 0.008, places=3)
            self.assertEqual(after["tcp_retrans_per_s"], 0.0)
        finally:
            collector.close()

    def test_unreadable_counters_give_none_not_zero(self):
        self.iface = None
        collector = netmon.NetworkCollector()
        try:
            self.clock.now = 101.0
            result = collector.sample()
        finally:
            collector.close()
        self.assertIsNone(result["down_mbps"])
        self.assertIsNone(result["in_errors"])
        self.assertIsNone(result["wifi"])
        self.assertEqual(set(result), SAMPLE_KEYS)

    def test_wifi_only_for_802_11_and_queried_at_most_once_per_second(self):
        self.iface = _iface(if_type=71, description="Test Wi-Fi")
        values = {"signal_pct": 80, "rssi_dbm": -60, "rx_mbps": 866.7, "tx_mbps": 780.0, "channel": 36}
        with mock.patch.object(netmon._WlanClient, "read", return_value=dict(values)) as read:
            collector = netmon.NetworkCollector()
            try:
                self.clock.now = 101.0
                first = collector.sample()
                self.clock.now = 101.5
                collector.sample()
                self.clock.now = 102.5
                third = collector.sample()
            finally:
                collector.close()
        self.assertEqual(first["wifi"], values)
        self.assertEqual(third["wifi"], values)
        self.assertEqual(read.call_count, 2)
        self.assertEqual(read.call_args[0][0], "Test Wi-Fi")

    def test_wifi_is_none_for_other_adapter_types(self):
        self.iface = _iface(if_type=6)
        with mock.patch.object(netmon._WlanClient, "read") as read:
            collector = netmon.NetworkCollector()
            try:
                self.clock.now = 101.0
                self.assertIsNone(collector.sample()["wifi"])
            finally:
                collector.close()
        read.assert_not_called()

    def test_set_game_server_validates_and_gives_fresh_window(self):
        collector = netmon.NetworkCollector()
        try:
            collector.set_game_server("10.0.0.5")
            self.assertEqual(collector.info()["targets"]["game"], "10.0.0.5")
            with self.assertRaises(ValueError):
                collector.set_game_server("example.com")
            self.assertEqual(collector.info()["targets"]["game"], "10.0.0.5")
            collector.set_game_server(None)
            self.assertIsNone(collector.info()["targets"]["game"])
            self.assertIsNone(collector.sample()["targets"]["game"])
        finally:
            collector.close()

    def test_info_reports_adapter_route_and_targets(self):
        collector = netmon.NetworkCollector()
        try:
            info = collector.info()
        finally:
            collector.close()
        self.assertEqual(set(info), INFO_KEYS)
        self.assertEqual(info["adapter"], "Test adapter")
        self.assertEqual(info["gateway"], "192.168.1.1")
        self.assertEqual(info["link_mbps"], 1000.0)
        self.assertEqual(
            info["targets"],
            {"router": "192.168.1.1", "cloudflare": "1.1.1.1", "google": "8.8.8.8", "game": None},
        )

    def test_close_before_start_is_safe_and_twice(self):
        collector = netmon.NetworkCollector()
        collector.close()
        collector.close()


# GitHub sets RUNNER_ENVIRONMENT to github-hosted on its own runners and to self-hosted on others.
GITHUB_HOSTED = os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"


class LiveNetmonTests(unittest.TestCase):
    def test_find_route_returns_gateway_and_interface(self):
        route = netmon.find_route()
        self.assertEqual(set(route), {"gateway", "if_index"})
        self.assertIsInstance(route["if_index"], int)
        self.assertIsNotNone(route["gateway"])
        ipaddress.IPv4Address(route["gateway"])

    @unittest.skipIf(GITHUB_HOSTED, "needs ICMP to the router: GitHub-hosted runners block ICMP, so no ping gets a reply")
    def test_router_answers_icmp(self):
        gateway = netmon.find_route()["gateway"]
        icmp = netmon.IcmpEcho()
        try:
            replies = [icmp.ping(gateway) for _ in range(3)]
        finally:
            icmp.close()
            icmp.close()  # second close is a no-op
        self.assertTrue(any(reply is not None for reply in replies), replies)

    def test_loopback_answers_icmp(self):
        icmp = netmon.IcmpEcho()
        try:
            replies = [icmp.ping("127.0.0.1") for _ in range(3)]
        finally:
            icmp.close()
            icmp.close()  # second close is a no-op
        self.assertTrue(any(reply is not None for reply in replies), replies)

    def test_adapter_counters_have_documented_keys(self):
        index = netmon.find_route()["if_index"]
        counters = netmon.read_adapter_counters(index)
        self.assertIsNotNone(counters)
        self.assertEqual(set(counters), ADAPTER_KEYS)
        self.assertIsInstance(counters["description"], str)
        for key in ADAPTER_KEYS - {"description"}:
            self.assertIsInstance(counters[key], int, key)

    def test_adapter_counters_reject_bad_index(self):
        self.assertIsNone(netmon.read_adapter_counters(0))
        self.assertIsNone(netmon.read_adapter_counters(True))
        self.assertIsNone(netmon.read_adapter_counters(0x7FFFFFFF))

    def test_protocol_counters_have_documented_keys(self):
        counters = netmon.read_protocol_counters()
        self.assertEqual(set(counters), PROTOCOL_KEYS)
        self.assertIsInstance(counters["tcp_retrans"], int)
        self.assertIsInstance(counters["udp_in_errors"], int)

    def test_sample_after_five_seconds_has_documented_keys(self):
        collector = netmon.NetworkCollector(game_server="192.0.2.1")
        try:
            collector.start()
            time.sleep(5.0)
            began = time.perf_counter()
            result = collector.sample()
            elapsed_ms = (time.perf_counter() - began) * 1000.0
            info = collector.info()
        finally:
            collector.close()
        self.assertEqual(set(result), SAMPLE_KEYS)
        self.assertEqual(set(result["targets"]), {"router", "cloudflare", "google", "game"})
        for name, target in result["targets"].items():
            with self.subTest(target=name):
                self.assertEqual(set(target), TARGET_KEYS)
                self.assertGreaterEqual(target["n"], 1)
        self.assertEqual(result["targets"]["game"]["loss_pct"], 100.0)
        self.assertIsNone(result["targets"]["game"]["avg_ms"])
        self.assertIsInstance(result["down_mbps"], float)
        self.assertIsInstance(result["up_mbps"], float)
        if result["wifi"] is not None:
            self.assertEqual(set(result["wifi"]), WIFI_KEYS)
        self.assertEqual(set(info), INFO_KEYS)
        self.assertLess(elapsed_ms, 20.0)

    def test_close_returns_within_two_seconds_and_is_safe_twice(self):
        collector = netmon.NetworkCollector(game_server="192.0.2.1")
        collector.start()
        time.sleep(0.5)
        began = time.perf_counter()
        collector.close()
        elapsed = time.perf_counter() - began
        collector.close()
        self.assertLess(elapsed, 2.0)


if __name__ == "__main__":
    unittest.main()
