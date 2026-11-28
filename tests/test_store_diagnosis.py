"""Tests for live_resource_monitor/store.py and live_resource_monitor/diagnosis.py. Run from the project root:

    python -m unittest discover -s tests -v

Pure fakes only: a settable clock for the store, and hand-built samples for diagnosis.
"""

import copy
import math
import unittest

from live_resource_monitor.diagnosis import diagnose
from live_resource_monitor.store import TtlStore

LEVELS = {"bad", "warn", "ok", "info"}
AREAS = {"overall", "data", "link", "wifi", "internet", "server", "bandwidth",
         "pc_gpu", "pc_cpu", "pc_memory"}
_DEF = object()


class FakeClock:
    def __init__(self, now=0.0):
        self.now = float(now)

    def __call__(self):
        return self.now


# ------------------------------------------------------------ sample builders


def make_target(n=30, loss=0.0, p95=15.0, median=10.0, jitter=2.0, spikes=0):
    """A healthy ping target by default (router ok; remote excess 5 ms, so ok)."""
    return {
        "ip": "192.0.2.10", "rtt_ms": None, "sent": n, "lost": 0, "n": n,
        "last_ms": median, "avg_ms": median, "median_ms": median, "max_ms": p95,
        "p95_ms": p95, "jitter_ms": jitter, "loss_pct": loss, "spikes": spikes,
    }


def make_wifi(signal=80):
    return {"signal_pct": signal, "rssi_dbm": -55, "rx_mbps": 300.0, "tx_mbps": 200.0,
            "channel": 36}


def make_net(*, router=_DEF, cloudflare=_DEF, google=_DEF, game=_DEF, wifi=None, down=10.0,
             up=1.0, in_errors=0, in_discards=0, out_errors=0, out_discards=0, tcp=0.0):
    def pick(value):
        return make_target() if value is _DEF else value

    return {
        "targets": {"router": pick(router), "cloudflare": pick(cloudflare),
                    "google": pick(google), "game": pick(game)},
        "down_mbps": down, "up_mbps": up,
        "in_errors": in_errors, "in_discards": in_discards,
        "out_errors": out_errors, "out_discards": out_discards,
        "tcp_retrans_per_s": tcp, "udp_in_errors_per_s": 0.0, "wifi": wifi,
    }


def make_cpu(total=40.0, dpc=0.5, ram=50.0):
    return {"total": total, "cores": [total, total], "dpc_pct": dpc, "irq_pct": 0.1,
            "freq_mhz": 3600, "ram_used_gb": 8.0, "ram_total_gb": 16.0, "ram_pct": ram}


def make_gpu(util=50, used=4000, total=8000, temp=60, throttle=()):
    return {
        "util_pct": util, "mem_util_pct": 10, "vram_used_mb": used, "vram_total_mb": total,
        "temp_c": temp, "power_w": 150.0, "power_limit_w": 200.0, "clock_mhz": 1900,
        "mem_clock_mhz": 7000, "pstate": 2, "throttle_raw": 0,
        "throttle": None if throttle is None else list(throttle),
    }


def make_sample(t=0, *, cpu=_DEF, gpu=_DEF, net=_DEF):
    return {
        "t": t,
        "cpu": make_cpu() if cpu is _DEF else cpu,
        "gpu": make_gpu() if gpu is _DEF else gpu,
        "net": make_net() if net is _DEF else net,
    }


def healthy(count=30):
    return [make_sample(1000 * i) for i in range(count)]


def kinds(findings):
    return [(f["level"], f["area"]) for f in findings]


def titles(findings):
    return [f["title"] for f in findings]


def assert_well_formed(test, findings):
    for finding in findings:
        test.assertEqual(set(finding), {"level", "area", "title", "detail", "action"})
        test.assertIn(finding["level"], LEVELS)
        test.assertIn(finding["area"], AREAS)
        test.assertTrue(finding["title"])
        test.assertLessEqual(len(finding["title"]), 70, finding["title"])
        test.assertTrue(finding["detail"])
        test.assertIsInstance(finding["action"], str)


class TtlStoreTests(unittest.TestCase):
    def test_rejects_non_positive_settings(self):
        for ttl in (0, -1.0, float("nan")):
            with self.subTest(ttl_s=ttl), self.assertRaises(ValueError):
                TtlStore(ttl_s=ttl)
        for size in (0, -1, 2.5, True):
            with self.subTest(max_items=size), self.assertRaises(ValueError):
                TtlStore(max_items=size)

    def test_item_is_live_at_exactly_ttl_and_gone_just_after(self):
        clock = FakeClock(0.0)
        store = TtlStore(ttl_s=10.0, clock=clock)
        store.append("a")
        clock.now = 10.0
        self.assertEqual(store.items(), ["a"])
        self.assertEqual(len(store), 1)
        clock.now = math.nextafter(10.0, math.inf)
        self.assertEqual(store.items(), [])
        self.assertEqual(len(store), 0)

    def test_expired_items_are_removed_on_append(self):
        clock = FakeClock(0.0)
        store = TtlStore(ttl_s=10.0, clock=clock)
        store.append("old")
        clock.now = 20.0
        store.append("new")
        self.assertEqual(len(store._items), 1)  # memory freed on append, not only on read
        self.assertEqual(store.items(), ["new"])

    def test_expired_items_are_removed_on_read(self):
        clock = FakeClock(0.0)
        store = TtlStore(ttl_s=10.0, clock=clock)
        store.append("a")
        clock.now = 11.0
        self.assertEqual(store.recent(100.0), [])
        self.assertEqual(len(store._items), 0)

    def test_max_items_drops_the_oldest(self):
        clock = FakeClock(0.0)
        store = TtlStore(ttl_s=1000.0, max_items=3, clock=clock)
        for i in range(5):
            clock.now = float(i)
            store.append(i)
        self.assertEqual(store.items(), [2, 3, 4])
        self.assertEqual(len(store), 3)

    def test_recent_is_inclusive_at_the_window_edge_and_oldest_first(self):
        clock = FakeClock(0.0)
        store = TtlStore(ttl_s=100.0, clock=clock)
        for t in (0, 5, 10, 15, 20):
            clock.now = float(t)
            store.append(f"t{t}")
        self.assertEqual(store.recent(5.0), ["t15", "t20"])
        self.assertEqual(store.recent(10.0), ["t10", "t15", "t20"])
        self.assertEqual(store.recent(0.0), ["t20"])
        self.assertEqual(store.recent(19.9), ["t5", "t10", "t15", "t20"])
        self.assertEqual(store.recent(100.0), ["t0", "t5", "t10", "t15", "t20"])
        self.assertEqual(store.recent(-1.0), [])

    def test_recent_ignores_expired_items(self):
        clock = FakeClock(0.0)
        store = TtlStore(ttl_s=10.0, clock=clock)
        for t in (0, 5, 10, 15, 20):
            clock.now = float(t)
            store.append(f"t{t}")
        # at t=20: t0 and t5 are older than 10 s and gone; t10 is exactly 10 s old and live
        self.assertEqual(store.recent(100.0), ["t10", "t15", "t20"])
        self.assertEqual(len(store), 3)

    def test_results_are_new_lists_and_items_are_opaque(self):
        clock = FakeClock(0.0)
        store = TtlStore(clock=clock)
        marker = object()
        payload = {"k": [1]}
        store.append(None)
        store.append(marker)
        store.append(payload)
        store.items().clear()
        store.recent(1e9).append("x")
        self.assertEqual(len(store), 3)
        got = store.items()
        self.assertIsNone(got[0])
        self.assertIs(got[1], marker)
        self.assertIs(got[2], payload)

    def test_empty_store_and_default_clock(self):
        self.assertEqual(TtlStore(clock=FakeClock()).items(), [])
        self.assertEqual(TtlStore(clock=FakeClock()).recent(5.0), [])
        store = TtlStore()
        store.append(1)
        self.assertEqual(store.items(), [1])


class DiagnosisTests(unittest.TestCase):
    def run_diag(self, rows):
        findings = diagnose(rows)
        assert_well_formed(self, findings)
        return findings

    # -- data and overall ------------------------------------------------

    def test_empty_input_is_only_collecting_data(self):
        findings = self.run_diag([])
        self.assertEqual(kinds(findings), [("info", "data")])
        self.assertEqual(findings[0]["title"], "Collecting data")
        self.assertEqual(findings[0]["action"], "")

    def test_healthy_network_gives_only_the_ok_finding(self):
        findings = self.run_diag(healthy())
        self.assertEqual(kinds(findings), [("ok", "overall")])
        self.assertEqual(findings[0]["title"], "No problem found in the last 30 s")
        self.assertIn("in-game frame times", findings[0]["detail"])
        self.assertNotIn("not judged", findings[0]["detail"])

    def test_ok_detail_says_when_the_match_server_was_not_judged(self):
        rows = healthy()
        rows[-1]["net"] = make_net(game=None)
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("ok", "overall"), ("info", "server")])
        self.assertIn("match server ping (not judged: not set)", findings[0]["detail"])

        rows = healthy()
        rows[-1]["net"] = make_net(game=make_target(n=10))
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("ok", "overall")])
        self.assertIn("too few pings", findings[0]["detail"])

    def test_collecting_data_when_no_ping_target_is_judged(self):
        rows = healthy()
        rows[-1]["net"] = make_net(router=make_target(n=5), cloudflare=make_target(n=5),
                                   google=make_target(n=5))
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("info", "data")])
        self.assertEqual(findings[0]["title"], "Collecting data")

    def test_no_ok_when_a_pc_rule_warns(self):
        rows = [make_sample(i * 1000, cpu=make_cpu(total=90.0)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("warn", "pc_cpu")])

    # -- N1 ----------------------------------------------------------------

    def test_N1_latest_network_missing(self):
        rows = healthy(3)
        rows[-1]["net"] = None
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("info", "data")])
        self.assertEqual(findings[0]["title"], "Network data unavailable")

    def test_N1_still_reports_pc_findings(self):
        rows = [make_sample(i * 1000, cpu=make_cpu(total=90.0)) for i in range(30)]
        rows[-1]["net"] = None
        self.assertEqual(kinds(self.run_diag(rows)), [("warn", "pc_cpu"), ("info", "data")])

    # -- N2 to N5: router ----------------------------------------------------

    def test_N2_no_router_target(self):
        rows = healthy()
        rows[-1]["net"] = make_net(router=None)
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("bad", "link")])
        self.assertEqual(findings[0]["title"], "No route to the router, possibly disconnected")

    def test_N2_is_not_fired_by_an_unjudged_router(self):
        rows = healthy()
        rows[-1]["net"] = make_net(router=make_target(n=5))
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    def test_N3_router_and_internet_both_troubled(self):
        rows = healthy()
        rows[-1]["net"] = make_net(router=make_target(p95=25.0),
                                   cloudflare=make_target(loss=6.0), google=make_target(loss=6.0))
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("warn", "link")])
        self.assertEqual(findings[0]["title"], "Delay likely starts between this PC and the router")

    def test_N3_uses_the_router_level_and_link_area(self):
        rows = healthy()
        rows[-1]["net"] = make_net(router=make_target(loss=6.0),
                                   cloudflare=make_target(loss=6.0), google=make_target(loss=6.0),
                                   wifi=make_wifi(80))
        self.assertEqual(kinds(self.run_diag(rows)), [("bad", "wifi")])

    def test_N4_router_uneven_but_internet_fine(self):
        rows = healthy()
        rows[-1]["net"] = make_net(router=make_target(p95=25.0))
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("ok", "overall"), ("info", "link")])
        self.assertEqual(findings[1]["title"],
                         "Router answers unevenly, but traffic through it is fine")

    def test_N4_area_is_wifi_when_on_wifi(self):
        rows = healthy()
        rows[-1]["net"] = make_net(router=make_target(p95=25.0), wifi=make_wifi(80))
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall"), ("info", "wifi")])

    def test_N5_router_uneven_internet_unknown(self):
        rows = healthy()
        rows[-1]["net"] = make_net(router=make_target(p95=25.0), cloudflare=None, google=None)
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("warn", "link")])
        self.assertEqual(findings[0]["title"], "Router ping is uneven; internet not judged yet")

    def test_N5_router_bad_and_internet_unknown(self):
        rows = healthy()
        rows[-1]["net"] = make_net(router=make_target(loss=6.0), cloudflare=None, google=None)
        self.assertEqual(kinds(self.run_diag(rows)), [("bad", "link")])

    # -- N6, N7, N8, N9, N10, N11: internet and server -------------------------

    def test_N6_internet_trouble_past_a_fine_router(self):
        rows = healthy()
        rows[-1]["net"] = make_net(cloudflare=make_target(loss=6.0), google=None)
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("bad", "internet")])
        self.assertEqual(findings[0]["title"], "Trouble likely past the router: ISP or internet")

    def test_N6_fires_when_the_router_is_not_judged(self):
        rows = healthy()
        rows[-1]["net"] = make_net(router=make_target(n=5),
                                   cloudflare=make_target(loss=2.0), google=make_target(loss=2.0))
        self.assertEqual(kinds(self.run_diag(rows)), [("warn", "internet")])

    def test_N7_one_test_server_irregular_other_fine(self):
        rows = healthy()
        rows[-1]["net"] = make_net(cloudflare=make_target(loss=6.0))
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("ok", "overall"), ("info", "internet")])
        self.assertEqual(findings[1]["title"],
                         "One test server is irregular, probably not your connection")

    def test_N7_works_the_other_way_round(self):
        rows = healthy()
        rows[-1]["net"] = make_net(google=make_target(loss=2.0))
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall"), ("info", "internet")])

    def test_N7_needs_the_other_anchor_judged_ok(self):
        rows = healthy()
        rows[-1]["net"] = make_net(cloudflare=make_target(loss=6.0), google=None)
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("bad", "internet")])
        self.assertNotIn("One test server is irregular, probably not your connection",
                         titles(findings))

    def test_N8_match_server_not_set(self):
        rows = healthy()
        rows[-1]["net"] = make_net(game=None)
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall"), ("info", "server")])

    def test_N9_match_server_does_not_answer_ping(self):
        game = make_target(n=8, loss=100.0, p95=None, median=None, jitter=None, spikes=0)
        rows = healthy()
        rows[-1]["net"] = make_net(game=game)
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("ok", "overall"), ("info", "server")])
        self.assertEqual(findings[1]["title"], "Match server does not answer ping")

    def test_N9_needs_at_least_eight_pings(self):
        game = make_target(n=7, loss=100.0, p95=None, median=None, jitter=None, spikes=0)
        rows = healthy()
        rows[-1]["net"] = make_net(game=game)
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    def test_N9_suppresses_the_other_server_findings(self):
        game = make_target(n=30, loss=100.0, p95=None, median=None, jitter=None, spikes=0)
        rows = healthy()
        rows[-1]["net"] = make_net(game=game)
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall"), ("info", "server")])

    def test_N10_delay_on_the_way_to_the_match_server(self):
        rows = healthy()
        rows[-1]["net"] = make_net(game=make_target(loss=2.0))
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("warn", "server")])
        self.assertEqual(findings[0]["title"],
                         "Delay likely on the way to the match server or at it")

    def test_N10_bad_match_server(self):
        rows = healthy()
        rows[-1]["net"] = make_net(game=make_target(loss=6.0))
        self.assertEqual(kinds(self.run_diag(rows)), [("bad", "server")])

    def test_N10_with_router_uneven_but_covered_by_N4(self):
        rows = healthy()
        rows[-1]["net"] = make_net(router=make_target(p95=25.0), game=make_target(loss=2.0))
        self.assertEqual(kinds(self.run_diag(rows)), [("warn", "server"), ("info", "link")])

    def test_N10_not_when_the_internet_is_troubled(self):
        rows = healthy()
        rows[-1]["net"] = make_net(cloudflare=make_target(loss=6.0), google=make_target(loss=6.0),
                                   game=make_target(loss=2.0))
        self.assertEqual(kinds(self.run_diag(rows)), [("bad", "internet")])

    def test_N11_high_base_ping(self):
        rows = healthy()
        rows[-1]["net"] = make_net(game=make_target(p95=95.0, median=80.0))
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("warn", "server")])
        self.assertEqual(findings[0]["title"], "High base ping to the match server")

    def test_N11_boundary_just_below_80_ms(self):
        rows = healthy()
        rows[-1]["net"] = make_net(game=make_target(p95=90.0, median=79.9))
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    # -- N12 to N15 -----------------------------------------------------------

    def test_N12_heavy_download_is_info_when_ping_is_fine(self):
        rows = [make_sample(i * 1000, net=make_net(down=30.0)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall"), ("info", "bandwidth")])

    def test_N12_thresholds_are_inclusive_for_download_and_upload(self):
        cases = [({"down": 25.0}, True), ({"down": 24.9}, False),
                 ({"up": 5.0, "down": 10.0}, True), ({"up": 4.9, "down": 10.0}, False)]
        for kwargs, expect_finding in cases:
            with self.subTest(kwargs=kwargs):
                rows = [make_sample(i * 1000, net=make_net(**kwargs)) for i in range(30)]
                got = kinds(self.run_diag(rows))
                if expect_finding:
                    self.assertIn(("info", "bandwidth"), got)
                else:
                    self.assertNotIn(("info", "bandwidth"), got)

    def test_N12_mean_uses_only_samples_that_have_the_value(self):
        rows = [make_sample(i * 1000, net=make_net(down=40.0 if i < 15 else None))
                for i in range(30)]
        self.assertIn(("info", "bandwidth"), kinds(self.run_diag(rows)))
        rows = [make_sample(i * 1000, net=make_net(down=0.0 if i < 15 else None))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])
        rows = [make_sample(i * 1000, net=make_net(down=40.0 if i < 15 else None)
                            if (i % 2 == 0 or i == 29) else None) for i in range(30)]
        self.assertIn(("info", "bandwidth"), kinds(self.run_diag(rows)))

    def test_N12_warn_when_internet_is_troubled(self):
        rows = [make_sample(i * 1000, net=make_net(cloudflare=make_target(loss=2.0),
                                                   google=make_target(loss=2.0), down=30.0))
                for i in range(30)]
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("warn", "internet"), ("warn", "bandwidth")])

    def test_N12_bad_when_internet_is_bad(self):
        rows = [make_sample(i * 1000, net=make_net(cloudflare=make_target(loss=6.0),
                                                   google=make_target(loss=6.0), down=30.0))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("bad", "internet"), ("bad", "bandwidth")])

    def test_N12_counts_router_trouble_when_internet_is_unknown(self):
        rows = [make_sample(i * 1000, net=make_net(router=make_target(p95=25.0), cloudflare=None,
                                                   google=None, down=30.0)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("warn", "link"), ("warn", "bandwidth")])
        rows = [make_sample(i * 1000, net=make_net(router=make_target(loss=6.0), cloudflare=None,
                                                   google=None, down=30.0)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("bad", "link"), ("bad", "bandwidth")])

    def test_N12_does_not_count_N4_router_trouble(self):
        rows = [make_sample(i * 1000, net=make_net(router=make_target(p95=25.0), down=30.0))
                for i in range(30)]
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings),
                         [("ok", "overall"), ("info", "link"), ("info", "bandwidth")])
        self.assertEqual(findings[2]["title"], "Heavy traffic on the link; ping not affected so far")

    def test_N13_wifi_signal_thresholds(self):
        cases = [(29, [("bad", "wifi")]), (30, [("warn", "wifi")]), (49, [("warn", "wifi")]),
                 (50, [("ok", "overall")]), (None, [("ok", "overall")])]
        for signal, expected in cases:
            with self.subTest(signal=signal):
                rows = healthy()
                rows[-1]["net"] = make_net(wifi=make_wifi(signal))
                self.assertEqual(kinds(self.run_diag(rows)), expected)

    def test_N14_adapter_errors_sum_to_twenty(self):
        rows = [make_sample(i * 1000, net=make_net(in_errors=1)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("warn", "link")])

        rows = [make_sample(i * 1000, net=make_net(in_errors=1 if i < 20 else 0))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("warn", "link")])

        rows = [make_sample(i * 1000, net=make_net(in_errors=1 if i < 19 else 0))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    def test_N14_all_four_counters_are_summed(self):
        rows = healthy()
        rows[0]["net"] = make_net(in_errors=5, in_discards=5, out_errors=5, out_discards=5)
        self.assertEqual(kinds(self.run_diag(rows)), [("warn", "link")])

    def test_N14_missing_terms_are_skipped_not_zeroed_into_a_false_alarm(self):
        rows = [make_sample(i * 1000, net=make_net(in_errors=1 if i < 19 else None,
                                                   in_discards=None, out_errors=None,
                                                   out_discards=None)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])
        rows[25]["net"] = make_net(in_errors=None, in_discards=None, out_errors=None,
                                   out_discards=1)
        self.assertEqual(kinds(self.run_diag(rows)), [("warn", "link")])

    def test_N15_tcp_retransmits_mean_twenty(self):
        rows = [make_sample(i * 1000, net=make_net(tcp=20.0)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall"), ("info", "link")])
        rows = [make_sample(i * 1000, net=make_net(tcp=19.9)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    # -- P1 to P7 -------------------------------------------------------------

    def test_P1_video_memory_mean_thresholds(self):
        def rows_with(used, total, count=4):
            return [make_sample(i * 1000, gpu=make_gpu(used=used, total=total)) for i in range(count)]

        self.assertEqual(kinds(self.run_diag(rows_with(9300, 10000))), [("warn", "pc_gpu")])
        self.assertEqual(kinds(self.run_diag(rows_with(9299, 10000))),
                         [("ok", "overall"), ("info", "pc_gpu")])
        self.assertEqual(kinds(self.run_diag(rows_with(8500, 10000))),
                         [("ok", "overall"), ("info", "pc_gpu")])
        self.assertEqual(kinds(self.run_diag(rows_with(8499, 10000))), [("ok", "overall")])

    def test_P1_needs_four_samples_with_both_values(self):
        rows = [make_sample(i * 1000, gpu=make_gpu(used=9999, total=10000)) for i in range(3)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])
        rows = [make_sample(i * 1000, gpu=make_gpu(used=9999, total=0)) for i in range(4)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    def test_P2_hardware_slowdown_at_twenty_percent(self):
        rows = [make_sample(i * 1000, gpu=make_gpu(throttle=["hw_slowdown"] if i < 6 else []))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("bad", "pc_gpu")])
        rows = [make_sample(i * 1000, gpu=make_gpu(throttle=["hw_slowdown"] if i < 5 else []))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    def test_P2_each_hardware_reason_is_bad(self):
        for reason in ("hw_thermal", "hw_slowdown", "power_brake"):
            with self.subTest(reason=reason):
                rows = [make_sample(i * 1000, gpu=make_gpu(throttle=[reason] if i < 6 else []))
                        for i in range(30)]
                self.assertEqual(kinds(self.run_diag(rows)), [("bad", "pc_gpu")])

    def test_P2_software_thermal_at_twenty_percent_is_warn(self):
        rows = [make_sample(i * 1000, gpu=make_gpu(throttle=["sw_thermal"] if i < 6 else []))
                for i in range(30)]
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("warn", "pc_gpu")])
        self.assertEqual(findings[0]["title"], "GPU reports a software thermal limit while busy")
        rows = [make_sample(i * 1000, gpu=make_gpu(throttle=["sw_thermal"] if i < 5 else []))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    def test_P2_hardware_wins_over_software(self):
        rows = [make_sample(i * 1000, gpu=make_gpu(
                    throttle=["hw_thermal"] if i < 6 else (["sw_thermal"] if i < 12 else [])))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("bad", "pc_gpu")])

    def test_P2_normal_reasons_give_nothing(self):
        normal = ["power_cap", "reliability", "idle", "app_clocks", "sync_boost", "display_clocks"]
        rows = [make_sample(i * 1000, gpu=make_gpu(throttle=normal)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    def test_P2_counts_only_samples_with_a_throttle_list(self):
        rows = [make_sample(i * 1000, gpu=make_gpu(throttle=None)) for i in range(30)]
        rows[0]["gpu"] = make_gpu(throttle=["hw_slowdown"])
        rows[1]["gpu"] = make_gpu(throttle=["hw_slowdown"])
        rows[2]["gpu"] = make_gpu(throttle=["hw_slowdown"])
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])  # only 3 lists
        rows[3]["gpu"] = make_gpu(throttle=[])
        self.assertEqual(kinds(self.run_diag(rows)), [("bad", "pc_gpu")])  # 3 of 4 = 75 %

    def test_P2_none_entries_in_the_list_are_ignored(self):
        rows = [make_sample(i * 1000, gpu=make_gpu(throttle=[None, "hw_thermal"] if i < 6 else []))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("bad", "pc_gpu")])

    def test_P2_idle_gpu_reporting_a_flag_gives_nothing(self):
        # Revision 2: an idle GPU (0 % load, 40 C) can report sw_thermal in every sample.
        for reason in ("sw_thermal", "hw_thermal", "hw_slowdown", "power_brake"):
            for util in (0, 29):
                with self.subTest(reason=reason, util=util):
                    rows = [make_sample(i * 1000, gpu=make_gpu(util=util, temp=40, throttle=[reason]))
                            for i in range(30)]
                    self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    def test_P2_busy_gpu_still_fires(self):
        rows = [make_sample(i * 1000, gpu=make_gpu(util=90, throttle=["hw_slowdown"] if i < 6 else []))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("bad", "pc_gpu")])
        rows = [make_sample(i * 1000, gpu=make_gpu(util=90, throttle=["sw_thermal"] if i < 6 else []))
                for i in range(30)]
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("warn", "pc_gpu")])
        self.assertEqual(findings[0]["title"], "GPU reports a software thermal limit while busy")

    def test_P2_util_must_be_at_least_30(self):
        rows = [make_sample(i * 1000, gpu=make_gpu(util=29, throttle=["hw_slowdown"]))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])
        rows = [make_sample(i * 1000, gpu=make_gpu(util=30, throttle=["hw_slowdown"]))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("bad", "pc_gpu")])

    def test_P2_util_none_is_not_busy(self):
        rows = [make_sample(i * 1000, gpu=make_gpu(util=None, throttle=["hw_slowdown"]))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])
        # 3 busy flagged samples; the other 27 have unknown util and must not count
        rows = [make_sample(i * 1000, gpu=make_gpu(util=90 if i < 3 else None,
                                                   throttle=["hw_slowdown"]))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])
        # 4 busy flagged samples: P2 fires and the unknown-util samples are outside the share
        rows = [make_sample(i * 1000, gpu=make_gpu(util=90 if i < 4 else None,
                                                   throttle=["hw_slowdown"]))
                for i in range(30)]
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("bad", "pc_gpu")])
        self.assertIn("4 of 4 busy samples (100 %)", findings[0]["detail"])

    def test_P2_idle_samples_do_not_dilute_the_busy_share(self):
        busy_flagged = make_gpu(util=90, throttle=["hw_slowdown"])
        busy_sw = make_gpu(util=90, throttle=["sw_thermal"])
        idle_clean = make_gpu(util=0, temp=40, throttle=[])
        idle_flagged = make_gpu(util=0, temp=40, throttle=["hw_slowdown"])
        # 4 busy flagged + 26 idle clean: 4 of 4 busy, not 4 of 30
        rows = [make_sample(i * 1000, gpu=busy_flagged if i < 4 else idle_clean) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("bad", "pc_gpu")])
        # idle samples that also carry the flag do not count either
        rows = [make_sample(i * 1000, gpu=busy_flagged if i < 4 else idle_flagged)
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("bad", "pc_gpu")])
        # 3 busy flagged samples are not enough, however many idle samples there are
        rows = [make_sample(i * 1000, gpu=busy_flagged if i < 3 else idle_flagged)
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])
        # the same dilution check for the software reason
        rows = [make_sample(i * 1000, gpu=busy_sw if i < 4 else idle_clean) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("warn", "pc_gpu")])

    def test_P2_detail_gives_busy_share_and_flagged_mean_temperature(self):
        rows = []
        for i in range(30):
            if i < 4:
                gpu = make_gpu(util=90, temp=[90, 92, 94, 96][i], throttle=["hw_slowdown"])
            elif i < 10:
                gpu = make_gpu(util=90, temp=60, throttle=[])  # busy, not flagged
            else:
                gpu = make_gpu(util=0, temp=40, throttle=["hw_slowdown"])  # idle, flagged
            rows.append(make_sample(i * 1000, gpu=gpu))
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("bad", "pc_gpu")])
        detail = findings[0]["detail"]
        self.assertIn("4 of 10 busy samples (40 %)", detail)
        self.assertIn("mean GPU temperature 93.0 C", detail)  # the 4 flagged busy samples only

    def test_P2_temperature_omitted_when_flagged_samples_have_none(self):
        rows = [make_sample(i * 1000, gpu=make_gpu(util=90 if i < 4 else 0, temp=None,
                                                   throttle=["hw_slowdown"] if i < 4 else []))
                for i in range(30)]
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("bad", "pc_gpu")])
        self.assertNotIn("mean GPU temperature", findings[0]["detail"])

    def test_P2_software_warning_does_not_claim_heat_cut_clocks(self):
        rows = [make_sample(i * 1000, gpu=make_gpu(util=90, temp=85,
                                                   throttle=["sw_thermal"] if i < 6 else []))
                for i in range(30)]
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("warn", "pc_gpu")])
        finding = findings[0]
        self.assertEqual(finding["title"], "GPU reports a software thermal limit while busy")
        self.assertIn("This can lower clocks.", finding["detail"])
        self.assertIn("On laptops", finding["detail"])
        self.assertIn("platform", finding["detail"])
        self.assertIn("mean GPU temperature 85.0 C in those samples", finding["detail"])
        self.assertNotIn("to stay cool", finding["detail"])
        self.assertNotIn("cut", finding["title"])

    def test_P3_hot_gpu_only_when_P2_gave_nothing(self):
        rows = [make_sample(i * 1000, gpu=make_gpu(temp=87)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("warn", "pc_gpu")])
        rows = [make_sample(i * 1000, gpu=make_gpu(temp=86)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])
        rows = [make_sample(i * 1000, gpu=make_gpu(temp=90, throttle=["hw_slowdown"] if i < 6 else []))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("bad", "pc_gpu")])
        rows = [make_sample(i * 1000, gpu=make_gpu(temp=90, throttle=["sw_thermal"] if i < 6 else []))
                for i in range(30)]
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("warn", "pc_gpu")])
        self.assertEqual(findings[0]["title"], "GPU reports a software thermal limit while busy")

    def test_P4_gpu_fully_busy_is_info(self):
        rows = [make_sample(i * 1000, gpu=make_gpu(util=97)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall"), ("info", "pc_gpu")])
        rows = [make_sample(i * 1000, gpu=make_gpu(util=96)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    def test_P5_cpu_busy_mean_85(self):
        rows = [make_sample(i * 1000, cpu=make_cpu(total=85.0)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("warn", "pc_cpu")])
        rows = [make_sample(i * 1000, cpu=make_cpu(total=84.9)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    def test_P6_dpc_mean_two_percent(self):
        rows = [make_sample(i * 1000, cpu=make_cpu(dpc=2.0)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("warn", "pc_cpu")])
        rows = [make_sample(i * 1000, cpu=make_cpu(dpc=1.99)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    def test_P7_memory_thresholds(self):
        rows = [make_sample(i * 1000, cpu=make_cpu(ram=92.0)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("warn", "pc_memory")])
        rows = [make_sample(i * 1000, cpu=make_cpu(ram=91.9)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall"), ("info", "pc_memory")])
        rows = [make_sample(i * 1000, cpu=make_cpu(ram=85.0)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall"), ("info", "pc_memory")])
        rows = [make_sample(i * 1000, cpu=make_cpu(ram=84.9)) for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    def test_PC_rules_need_four_samples(self):
        rows = [make_sample(i * 1000, cpu=make_cpu(total=99.0, dpc=9.0, ram=99.0)) for i in range(3)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    # -- ping health: thresholds and missing stats ----------------------------

    def test_router_health_thresholds(self):
        cases = [
            ({"loss": 5.0}, "bad"), ({"loss": 4.9}, "warn"), ({"loss": 1.5}, "warn"),
            ({"loss": 1.4}, "ok"),
            ({"p95": 50.0}, "bad"), ({"p95": 49.9}, "warn"), ({"p95": 20.0}, "warn"),
            ({"p95": 19.9}, "ok"),
            ({"jitter": 20.0}, "bad"), ({"jitter": 19.9}, "warn"), ({"jitter": 8.0}, "warn"),
            ({"jitter": 7.9}, "ok"),
            ({"spikes": 5}, "bad"), ({"spikes": 4}, "warn"), ({"spikes": 2}, "warn"),
            ({"spikes": 1}, "ok"),
        ]
        for kwargs, expected in cases:
            with self.subTest(kwargs=kwargs, expected=expected):
                rows = healthy()
                rows[-1]["net"] = make_net(router=make_target(**kwargs), cloudflare=None,
                                           google=None)
                findings = self.run_diag(rows)
                if expected == "ok":
                    self.assertEqual(kinds(findings), [("ok", "overall")])
                else:
                    self.assertEqual(kinds(findings), [(expected, "link")])

    def test_remote_health_thresholds_via_match_server(self):
        # median is 10 ms, so p95 = 70 means a 60 ms excess (remote rule uses p95 minus median)
        cases = [
            ({"loss": 5.0}, "bad"), ({"loss": 4.9}, "warn"), ({"loss": 1.5}, "warn"),
            ({"loss": 1.4}, "ok"),
            ({"p95": 70.0}, "bad"), ({"p95": 69.9}, "warn"), ({"p95": 35.0}, "warn"),
            ({"p95": 34.9}, "ok"),
            ({"jitter": 25.0}, "bad"), ({"jitter": 24.9}, "warn"), ({"jitter": 10.0}, "warn"),
            ({"jitter": 9.9}, "ok"),
            ({"spikes": 5}, "bad"), ({"spikes": 4}, "warn"), ({"spikes": 2}, "warn"),
            ({"spikes": 1}, "ok"),
        ]
        expected_kind = {"bad": ("bad", "server"), "warn": ("warn", "server"),
                         "ok": ("ok", "overall")}
        for kwargs, expected in cases:
            with self.subTest(kwargs=kwargs, expected=expected):
                rows = healthy()
                rows[-1]["net"] = make_net(game=make_target(**kwargs))
                findings = self.run_diag(rows)
                if expected == "ok":
                    self.assertEqual(kinds(findings), [("ok", "overall")])
                else:
                    self.assertEqual(kinds(findings)[0], expected_kind[expected])

    def test_remote_rule_ignores_high_p95_when_excess_is_small(self):
        rows = healthy()
        rows[-1]["net"] = make_net(game=make_target(p95=85.0, median=75.0))
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    def test_missing_stats_never_trigger_a_rule(self):
        rows = healthy()
        rows[-1]["net"] = make_net(router=make_target(loss=0.0, p95=None, jitter=None, spikes=None),
                                   cloudflare=None, google=None)
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

        rows = healthy()
        rows[-1]["net"] = make_net(game=make_target(p95=500.0, median=None))
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

        rows = healthy()
        rows[-1]["net"] = make_net(router=make_target(n=None, loss=100.0))
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])

    # -- ordering, purity and missing data ----------------------------------

    def test_sort_is_bad_warn_ok_info_and_stable_within_a_level(self):
        rows = [make_sample(i * 1000,
                            cpu=make_cpu(total=90.0),
                            gpu=make_gpu(util=97, throttle=["hw_slowdown"] if i < 6 else []),
                            net=make_net(wifi=make_wifi(40), tcp=25.0))
                for i in range(30)]
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [
            ("bad", "pc_gpu"),     # P2
            ("warn", "wifi"),      # N13 comes before P5 in rule order
            ("warn", "pc_cpu"),    # P5
            ("info", "link"),      # N15 comes before P4 in rule order
            ("info", "pc_gpu"),    # P4
        ])
        ranks = {"bad": 0, "warn": 1, "ok": 2, "info": 3}
        self.assertEqual([ranks[f["level"]] for f in findings],
                         sorted(ranks[f["level"]] for f in findings))

    def test_input_is_not_modified(self):
        rows = [make_sample(i * 1000,
                            cpu=make_cpu(total=90.0),
                            gpu=make_gpu(throttle=["hw_slowdown"] if i < 6 else []),
                            net=make_net(router=make_target(p95=25.0), game=make_target(loss=2.0),
                                         wifi=make_wifi(40), down=30.0, tcp=25.0))
                for i in range(30)]
        rows[5]["net"] = None
        rows[7]["cpu"] = None
        rows[8]["gpu"]["throttle"] = None
        snapshot = copy.deepcopy(rows)
        findings = self.run_diag(rows)
        self.assertTrue(findings)
        self.assertEqual(rows, snapshot)

    def test_all_values_missing_gives_only_what_is_known(self):
        cpu = {key: None for key in ("total", "dpc_pct", "irq_pct", "freq_mhz", "ram_used_gb",
                                     "ram_total_gb", "ram_pct")}
        cpu["cores"] = [None, None]
        gpu = {key: None for key in ("util_pct", "mem_util_pct", "vram_used_mb", "vram_total_mb",
                                     "temp_c", "power_w", "power_limit_w", "clock_mhz",
                                     "mem_clock_mhz", "pstate", "throttle_raw")}
        gpu["throttle"] = None
        net = {
            "targets": {"router": None, "cloudflare": None, "google": None, "game": None},
            "down_mbps": None, "up_mbps": None, "in_errors": None, "in_discards": None,
            "out_errors": None, "out_discards": None, "tcp_retrans_per_s": None,
            "udp_in_errors_per_s": None, "wifi": None,
        }
        rows = [{"t": None, "cpu": cpu, "gpu": gpu, "net": net} for _ in range(5)]
        findings = self.run_diag(rows)
        self.assertEqual(kinds(findings), [("bad", "link"), ("info", "server")])

    def test_malformed_entries_never_raise(self):
        cases = [
            [None, None],
            [{}],
            [{"net": "junk", "cpu": 5, "gpu": []}],
            [{"net": {"targets": None}}],
            [{"net": {"targets": {"router": {"n": 30}}}}],
        ]
        for rows in cases:
            with self.subTest(rows=rows):
                self.run_diag(rows)

    def test_single_none_stats_do_not_fake_a_problem(self):
        rows = [make_sample(i * 1000, cpu=make_cpu(total=None, dpc=None, ram=None),
                            gpu=make_gpu(util=None, used=None, total=None, temp=None))
                for i in range(30)]
        self.assertEqual(kinds(self.run_diag(rows)), [("ok", "overall")])


if __name__ == "__main__":
    unittest.main()
