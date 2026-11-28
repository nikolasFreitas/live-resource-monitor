"""Tests for live_resource_monitor/thresholds.py: settings, validation, load and save, metric values and the engine.

Run from the project root (only these):

    python -m unittest discover -s tests -p "test_thresholds.py" -v

Pure code and temporary folders only. Nothing pings, nothing is written to the project folder.
"""

import json
import os
import tempfile
import unittest
from unittest import mock

from live_resource_monitor import app
from live_resource_monitor import thresholds as th
from live_resource_monitor.thresholds import (
    METRICS,
    MERGE_MS,
    ThresholdEngine,
    apply_changes,
    default_config,
    load_config,
    metric_values,
    save_config,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APPROVED = os.path.join(ROOT, "tests", "fixtures", "approved_limits.json")


def cfg(**changes) -> dict:
    """Default config with {metric_id: {key: value}} changes applied."""
    return apply_changes(default_config(), changes)


def sample_values(**given) -> dict:
    """Every metric None, except the ones given."""
    out = {mid: None for mid in METRICS}
    out.update(given)
    return out


class TempDirTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def path(self, name="thresholds.json") -> str:
        return os.path.join(self.dir, name)

    def write(self, text: str, name="thresholds.json") -> str:
        with open(self.path(name), "w", encoding="utf-8") as handle:
            handle.write(text)
        return self.path(name)


# ------------------------------------------------------------------ constants


class ConstantsTest(unittest.TestCase):
    def setUp(self) -> None:
        with open(APPROVED, encoding="utf-8") as handle:
            self.approved = json.load(handle)["metrics"]

    def test_ids_and_order_match_the_approved_file(self):
        self.assertEqual(list(METRICS), [entry["id"] for entry in self.approved])
        self.assertEqual(list(default_config()["metrics"]), [entry["id"] for entry in self.approved])

    def test_metric_fields_match_the_approved_file(self):
        for entry in self.approved:
            with self.subTest(metric=entry["id"]):
                meta = METRICS[entry["id"]]
                for key in ("label", "unit", "direction", "min", "max"):
                    self.assertEqual(meta[key], entry[key])

    def test_defaults_match_the_approved_file(self):
        defaults = default_config()
        self.assertEqual(defaults["version"], 1)
        for entry in self.approved:
            with self.subTest(metric=entry["id"]):
                got = defaults["metrics"][entry["id"]]
                for key in ("enabled", "warn", "crit", "for_s", "clear_margin"):
                    self.assertEqual(got[key], entry[key])
                    self.assertEqual(type(got[key]), type(entry[key]))

    def test_default_config_is_a_fresh_copy(self):
        first = default_config()
        first["metrics"]["ping_router"]["warn"] = 999
        self.assertEqual(default_config()["metrics"]["ping_router"]["warn"], 20)


# ------------------------------------------------------------------ apply_changes


class ApplyChangesTest(unittest.TestCase):
    def assertRejects(self, changes, fragment):
        with self.assertRaises(ValueError) as caught:
            apply_changes(default_config(), changes)
        self.assertIn(fragment, str(caught.exception))

    def test_valid_change_returns_a_new_dict_and_leaves_input_alone(self):
        base = default_config()
        before = json.dumps(base, sort_keys=True)
        new = apply_changes(base, {"ping_router": {"warn": 30, "enabled": False}})
        self.assertEqual(json.dumps(base, sort_keys=True), before)
        self.assertIsNot(new, base)
        self.assertEqual(new["metrics"]["ping_router"]["warn"], 30)
        self.assertFalse(new["metrics"]["ping_router"]["enabled"])
        self.assertEqual(new["metrics"]["ping_router"]["crit"], 50)  # untouched keys keep their value

    def test_empty_changes_change_nothing(self):
        self.assertEqual(apply_changes(default_config(), {}), default_config())

    def test_unknown_metric_and_key(self):
        self.assertRejects({"nope": {"warn": 1}}, "unknown metric")
        self.assertRejects({"ping_router": {"label": "x"}}, "unknown setting")
        self.assertRejects({"ping_router": "warn"}, "settings must be an object")
        self.assertRejects([("ping_router", {})], "changes must be an object")

    def test_enabled_must_be_a_bool(self):
        for bad in (1, 0, "yes", None):
            with self.subTest(bad=bad):
                self.assertRejects({"ping_router": {"enabled": bad}}, "enabled must be true or false")

    def test_numbers_reject_bools_strings_nan_inf_and_null_warn(self):
        for key in ("warn", "for_s", "clear_margin"):
            for bad in (True, False, "20", float("nan"), float("inf"), None, [20]):
                with self.subTest(key=key, bad=bad):
                    self.assertRejects({"ping_router": {key: bad}}, f"{key} must be a number")

    def test_crit_may_be_null_but_not_a_bool_or_string(self):
        apply_changes(default_config(), {"ping_router": {"crit": None}})
        self.assertRejects({"ping_router": {"crit": True}}, "crit must be a number or null")
        self.assertRejects({"ping_router": {"crit": "50"}}, "crit must be a number or null")

    def test_warn_and_crit_range(self):
        self.assertRejects({"ping_router": {"warn": 1001}}, "warn must be from 0 to 1000 ms")
        self.assertRejects({"ping_router": {"warn": -1}}, "warn must be from 0 to 1000 ms")
        self.assertRejects({"gpu_temp": {"warn": 29}}, "warn must be from 30 to 110 C")
        self.assertRejects({"ping_router": {"crit": 1001}}, "crit must be from 0 to 1000 ms")
        apply_changes(default_config(), {"ping_router": {"warn": 0, "crit": 1000}})

    def test_for_s_range(self):
        self.assertRejects({"ping_router": {"for_s": 61}}, "for_s must be from 0 to 60")
        self.assertRejects({"ping_router": {"for_s": -0.5}}, "for_s must be from 0 to 60")
        apply_changes(default_config(), {"ping_router": {"for_s": 60}})

    def test_clear_margin_range_is_zero_to_span(self):
        self.assertRejects({"wifi_signal": {"clear_margin": 101}}, "clear_margin must be from 0 to 100")
        self.assertRejects({"gpu_temp": {"clear_margin": 81}}, "clear_margin must be from 0 to 80")
        apply_changes(default_config(), {"wifi_signal": {"clear_margin": 100}})

    def test_above_needs_crit_greater_than_warn_or_null(self):
        self.assertRejects({"ping_router": {"crit": 20}}, "crit must be greater than warn")
        self.assertRejects({"ping_router": {"crit": 10}}, "crit must be greater than warn")
        self.assertRejects({"ping_router": {"warn": 60}}, "crit must be greater than warn")
        apply_changes(default_config(), {"ping_router": {"crit": None}})

    def test_below_needs_crit_less_than_warn_or_null(self):
        self.assertRejects({"wifi_signal": {"crit": 66}}, "for a below limit crit must be less than warn")
        self.assertRejects({"wifi_signal": {"warn": 40}}, "for a below limit crit must be less than warn")
        apply_changes(default_config(), {"wifi_signal": {"crit": None}})

    def test_drop_takes_no_crit(self):
        self.assertRejects({"gpu_drop": {"crit": 10}}, "a drop limit has no critical value")
        apply_changes(default_config(), {"gpu_drop": {"crit": None, "warn": 30}})

    def test_ordering_is_checked_on_the_merged_result(self):
        # warn alone is fine for crit 50 ... but moving warn past crit is not.
        self.assertRejects({"ping_router": {"warn": 55}}, "crit must be greater than warn")

    def test_all_or_nothing(self):
        base = default_config()
        before = json.dumps(base, sort_keys=True)
        with self.assertRaises(ValueError):
            apply_changes(base, {"ping_router": {"warn": 30}, "gpu_temp": {"warn": 5}})
        self.assertEqual(json.dumps(base, sort_keys=True), before)


# ------------------------------------------------------------------ load and save


class LoadConfigTest(TempDirTest):
    def test_missing_file_gives_defaults_without_warning(self):
        config, warning = load_config(self.path("absent.json"))
        self.assertEqual(config, default_config())
        self.assertIsNone(warning)

    def test_corrupt_file_gives_defaults_with_warning_and_is_not_overwritten(self):
        path = self.write("{not json")
        config, warning = load_config(path)
        self.assertEqual(config, default_config())
        self.assertIn("not valid JSON", warning)
        with open(path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "{not json")

    def test_nan_in_file_is_invalid_json(self):
        path = self.write('{"version": 1, "metrics": {"ping_router": {"warn": NaN}}}')
        config, warning = load_config(path)
        self.assertEqual(config, default_config())
        self.assertIn("not valid JSON", warning)

    def test_wrong_version_and_shape(self):
        cases = {
            "version 2": '{"version": 2, "metrics": {}}',
            "version true": '{"version": true, "metrics": {}}',
            "version string": '{"version": "1", "metrics": {}}',
            "no version": '{"metrics": {}}',
            "metrics is a list": '{"version": 1, "metrics": []}',
            "top level list": '[1, 2]',
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                config, warning = load_config(self.write(text))
                self.assertEqual(config, default_config())
                self.assertIsNotNone(warning)

    def test_partial_file_merges_over_defaults(self):
        path = self.write(json.dumps({"version": 1, "metrics": {"ping_router": {"warn": 30}}}))
        config, warning = load_config(path)
        self.assertIsNone(warning)
        self.assertEqual(config["metrics"]["ping_router"]["warn"], 30)
        self.assertEqual(config["metrics"]["ping_router"]["crit"], 50)
        self.assertEqual(config["metrics"]["gpu_temp"], default_config()["metrics"]["gpu_temp"])

    def test_unknown_metric_is_named_and_ignored(self):
        path = self.write(json.dumps({"version": 1, "metrics": {"martian": {"warn": 1},
                                                                "ping_game": {"warn": 90}}}))
        config, warning = load_config(path)
        self.assertIn("martian", warning)
        self.assertEqual(config["metrics"]["ping_game"]["warn"], 90)
        self.assertNotIn("martian", config["metrics"])

    def test_invalid_metric_keeps_its_default_and_is_named(self):
        path = self.write(json.dumps({"version": 1, "metrics": {
            "ping_router": {"crit": 10},  # below warn 20: invalid
            "gpu_temp": {"warn": 85},  # valid
            "dpc_pct": {"enabled": "yes"},  # not a bool
            "cpu_total": "not an object",
        }}))
        config, warning = load_config(path)
        self.assertEqual(config["metrics"]["ping_router"], default_config()["metrics"]["ping_router"])
        self.assertEqual(config["metrics"]["gpu_temp"]["warn"], 85)
        self.assertEqual(config["metrics"]["dpc_pct"], default_config()["metrics"]["dpc_pct"])
        self.assertEqual(config["metrics"]["cpu_total"], default_config()["metrics"]["cpu_total"])
        for mid in ("ping_router", "dpc_pct", "cpu_total"):
            self.assertIn(mid, warning)

    def test_oversize_file_is_refused(self):
        big = json.dumps({"version": 1, "metrics": {}, "pad": "x" * (64 * 1024)})
        config, warning = load_config(self.write(big))
        self.assertEqual(config, default_config())
        self.assertIn("larger than 64 KiB", warning)

    def test_file_of_exactly_the_limit_is_read(self):
        head = '{"version": 1, "metrics": {}, "pad": "'
        tail = '"}'
        text = head + "x" * (64 * 1024 - len(head) - len(tail)) + tail
        self.assertEqual(len(text), 64 * 1024)
        config, warning = load_config(self.write(text))
        self.assertIsNone(warning)

    def test_byte_order_mark_is_accepted(self):
        path = self.path("bom.json")
        with open(path, "wb") as handle:
            handle.write(b"\xef\xbb\xbf" + json.dumps({"version": 1, "metrics": {}}).encode("utf-8"))
        config, warning = load_config(path)
        self.assertIsNone(warning)
        self.assertEqual(config, default_config())

    def test_unreadable_path_gives_defaults_and_warning(self):
        config, warning = load_config(self.dir)  # a folder cannot be read as a file
        self.assertEqual(config, default_config())
        self.assertIsNotNone(warning)


class SaveConfigTest(TempDirTest):
    def test_round_trip(self):
        config = cfg(ping_router={"warn": 33, "enabled": False}, gpu_drop={"warn": 40})
        path = self.path()
        save_config(path, config)
        loaded, warning = load_config(path)
        self.assertIsNone(warning)
        self.assertEqual(loaded, config)

    def test_failed_replace_keeps_the_old_file_and_leaves_no_temp_file(self):
        path = self.path()
        save_config(path, default_config())
        with open(path, "rb") as handle:
            old = handle.read()
        with mock.patch.object(th.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                save_config(path, cfg(ping_router={"warn": 25}))
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), old)
        self.assertEqual(sorted(os.listdir(self.dir)), ["thresholds.json"])

    def test_write_error_leaves_no_temp_file(self):
        path = self.path()
        with mock.patch.object(th.json, "dumps", side_effect=ValueError("boom")):
            with self.assertRaises(ValueError):
                save_config(path, default_config())
        self.assertEqual(os.listdir(self.dir), [])

    def test_missing_folder_raises_oserror(self):
        with self.assertRaises(OSError):
            save_config(os.path.join(self.dir, "no", "such", "t.json"), default_config())

    def test_temp_file_is_in_the_same_folder(self):
        seen = {}
        real = th.tempfile.mkstemp

        def spy(*args, **kwargs):
            seen["dir"] = kwargs.get("dir")
            return real(*args, **kwargs)

        with mock.patch.object(th.tempfile, "mkstemp", side_effect=spy):
            save_config(self.path(), default_config())
        self.assertEqual(os.path.normcase(seen["dir"]), os.path.normcase(self.dir))


# ------------------------------------------------------------------ metric values


class MetricValuesTest(unittest.TestCase):
    def test_empty_sample_gives_none_everywhere_never_zero(self):
        for sample in ({}, {"net": None, "gpu": None, "cpu": None}, None):
            with self.subTest(sample=sample):
                values = metric_values(sample)
                self.assertEqual(list(values), list(METRICS))
                self.assertTrue(all(value is None for value in values.values()))

    def test_full_sample_mapping(self):
        sample = {
            "t": 1,
            "cpu": {"total": 12.5, "dpc_pct": 0.5, "ram_pct": 50.0},
            "gpu": {"temp_c": 70, "vram_used_mb": 2000, "vram_total_mb": 8000, "util_pct": 90},
            "net": {
                "targets": {
                    "router": {"rtt_ms": 3.0, "n": 40},
                    "cloudflare": {"rtt_ms": 9.0, "n": 40, "jitter_ms": 2.0, "loss_pct": 0.0},
                    "google": {"rtt_ms": 7.0, "n": 40, "jitter_ms": 4.0, "loss_pct": 1.0},
                    "game": {"rtt_ms": 60.0, "n": 40, "loss_pct": 2.0},
                },
                "wifi": {"signal_pct": 80},
                "up_mbps": 0.5,
                "down_mbps": 12.0,
            },
        }
        values = metric_values(sample)
        self.assertEqual(values["ping_router"], 3.0)
        self.assertEqual(values["ping_internet"], 7.0)  # the lower of the two anchors
        self.assertEqual(values["ping_game"], 60.0)
        self.assertEqual(values["jitter_internet"], 2.0)
        self.assertEqual(values["loss_internet"], 0.0)
        self.assertEqual(values["loss_game"], 2.0)
        self.assertEqual(values["wifi_signal"], 80)
        self.assertEqual(values["gpu_temp"], 70)
        self.assertEqual(values["vram_pct"], 25.0)
        self.assertEqual(values["gpu_drop"], 90)
        self.assertEqual(values["cpu_total"], 12.5)
        self.assertEqual(values["ram_pct"], 50.0)
        self.assertEqual(values["dpc_pct"], 0.5)
        self.assertEqual(values["up_mbps"], 0.5)
        self.assertEqual(values["down_mbps"], 12.0)

    def test_lowest_ignores_missing_anchor_values(self):
        net = {"targets": {"cloudflare": {"rtt_ms": None, "n": 40}, "google": {"rtt_ms": 8.0, "n": 40}}}
        self.assertEqual(metric_values({"net": net})["ping_internet"], 8.0)
        net = {"targets": {"cloudflare": None, "google": None}}
        self.assertIsNone(metric_values({"net": net})["ping_internet"])

    def test_jitter_and_loss_need_twenty_pings(self):
        net = {"targets": {
            "cloudflare": {"rtt_ms": 9.0, "n": 10, "jitter_ms": 1.0, "loss_pct": 0.0},
            "google": {"rtt_ms": 9.0, "n": 19, "jitter_ms": 1.0, "loss_pct": 0.0},
        }}
        values = metric_values({"net": net})
        self.assertIsNone(values["jitter_internet"])
        self.assertIsNone(values["loss_internet"])
        self.assertEqual(values["ping_internet"], 9.0)  # the RTT rule has no ping count

    def test_jitter_uses_only_judged_anchors(self):
        net = {"targets": {
            "cloudflare": {"rtt_ms": 9.0, "n": 10, "jitter_ms": 1.0, "loss_pct": 0.0},
            "google": {"rtt_ms": 9.0, "n": 25, "jitter_ms": 6.0, "loss_pct": 3.0},
        }}
        values = metric_values({"net": net})
        self.assertEqual(values["jitter_internet"], 6.0)
        self.assertEqual(values["loss_internet"], 3.0)

    def test_loss_game_is_null_at_one_hundred_percent(self):
        def game(loss, n=40):
            return metric_values({"net": {"targets": {"game": {"rtt_ms": None, "n": n, "loss_pct": loss}}}})

        self.assertIsNone(game(100)["loss_game"])
        self.assertEqual(game(40)["loss_game"], 40)
        self.assertEqual(game(0)["loss_game"], 0)  # zero is a value, not null
        self.assertIsNone(game(5, n=19)["loss_game"])

    def test_vram_needs_a_positive_total(self):
        self.assertIsNone(metric_values({"gpu": {"vram_used_mb": 1, "vram_total_mb": 0}})["vram_pct"])
        self.assertIsNone(metric_values({"gpu": {"vram_used_mb": None, "vram_total_mb": 8}})["vram_pct"])

    def test_non_numbers_are_none(self):
        values = metric_values({"cpu": {"total": "12", "ram_pct": True, "dpc_pct": float("nan")}})
        self.assertIsNone(values["cpu_total"])
        self.assertIsNone(values["ram_pct"])
        self.assertIsNone(values["dpc_pct"])


# ------------------------------------------------------------------ engine


def run(engine: ThresholdEngine, series) -> list:
    """Feed (t_ms, values) pairs; return every event change in order, copies."""
    changes = []
    for t_ms, values in series:
        changes.extend(engine.feed(t_ms, values))
    return changes


class EngineLevelsTest(unittest.TestCase):
    def test_above_opens_warn_then_escalates_and_never_goes_back(self):
        engine = ThresholdEngine(default_config())
        opened = engine.feed(0, sample_values(ping_router=25))
        self.assertEqual(len(opened), 1)
        event = opened[0]
        self.assertEqual((event["metric"], event["level"], event["limit"]), ("ping_router", "warn", 20))
        self.assertEqual((event["start"], event["end"], event["peak"], event["peak_t"]), (0, None, 25, 0))
        self.assertEqual((event["label"], event["unit"], event["direction"]),
                         ("Ping to router", "ms", "above"))

        escalated = engine.feed(250, sample_values(ping_router=60))
        self.assertEqual(len(escalated), 1)
        self.assertEqual((escalated[0]["id"], escalated[0]["level"], escalated[0]["limit"]),
                         (event["id"], "crit", 50))
        self.assertEqual((escalated[0]["peak"], escalated[0]["peak_t"]), (60, 250))

        self.assertEqual(engine.feed(500, sample_values(ping_router=30)), [])  # warn again: no change
        self.assertEqual(engine.events()[0]["level"], "crit")

    def test_below_direction_uses_lower_is_worse(self):
        engine = ThresholdEngine(cfg(wifi_signal={"for_s": 0}))  # the approved for_s is 10
        opened = engine.feed(0, sample_values(wifi_signal=60))
        self.assertEqual((opened[0]["level"], opened[0]["limit"], opened[0]["peak"]), ("warn", 66, 60))
        escalated = engine.feed(250, sample_values(wifi_signal=45))
        self.assertEqual((escalated[0]["level"], escalated[0]["limit"], escalated[0]["peak"]), ("crit", 50, 45))
        self.assertEqual(engine.feed(500, sample_values(wifi_signal=47)), [])  # higher than the peak: no change
        self.assertEqual(engine.events()[0]["peak"], 45)

    def test_drop_opens_below_warn_with_warn_level_only(self):
        engine = ThresholdEngine(cfg(gpu_drop={"warn": 25}))
        run(engine, [(0, sample_values(gpu_drop=90)), (250, sample_values(gpu_drop=90)),
                     (500, sample_values(gpu_drop=90)), (750, sample_values(gpu_drop=90))])
        opened = engine.feed(1000, sample_values(gpu_drop=10))
        self.assertEqual(len(opened), 1)
        self.assertEqual((opened[0]["level"], opened[0]["limit"], opened[0]["peak"]), ("warn", 25, 10))
        self.assertEqual(engine.feed(1250, sample_values(gpu_drop=0)), [])  # worse, still warn: no change
        self.assertEqual(engine.events()[0]["peak"], 0)

    def test_disabled_metric_produces_nothing(self):
        engine = ThresholdEngine(cfg(ping_router={"enabled": False}))
        self.assertEqual(engine.feed(0, sample_values(ping_router=500)), [])
        self.assertEqual(engine.events(), [])


class EngineForSTest(unittest.TestCase):
    def test_a_run_must_stay_past_the_limit_for_for_s(self):
        # jitter_internet: for_s 10, warn 20, crit 30
        engine = ThresholdEngine(default_config())
        series = [(t, sample_values(jitter_internet=25)) for t in range(0, 9001, 250)]
        series.append((9250, sample_values(jitter_internet=10)))  # breaks the run
        series += [(t, sample_values(jitter_internet=25)) for t in range(9500, 19500, 250)]
        self.assertEqual(run(engine, series), [])  # 9750 ms into the new run: not yet
        opened = engine.feed(19500, sample_values(jitter_internet=25))
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0]["start"], 9500)
        self.assertEqual(engine.events()[0]["start"], 9500)

    def test_run_start_and_level_include_the_run(self):
        engine = ThresholdEngine(default_config())
        series = [(0, sample_values(jitter_internet=21)), (4000, sample_values(jitter_internet=35)),
                  (6000, sample_values(jitter_internet=22)), (9999, sample_values(jitter_internet=22))]
        self.assertEqual(run(engine, series), [])
        opened = engine.feed(10000, sample_values(jitter_internet=22))
        self.assertEqual(len(opened), 1)
        event = opened[0]
        self.assertEqual((event["start"], event["level"], event["limit"]), (0, "crit", 30))
        self.assertEqual((event["peak"], event["peak_t"]), (35, 4000))

    def test_for_s_restarts_after_a_break(self):
        engine = ThresholdEngine(default_config())
        run(engine, [(0, sample_values(jitter_internet=25)), (5000, sample_values(jitter_internet=0))])
        self.assertEqual(engine.feed(6000, sample_values(jitter_internet=25)), [])
        self.assertEqual(engine.feed(15000, sample_values(jitter_internet=25)), [])  # only 9 s
        self.assertEqual(len(engine.feed(16000, sample_values(jitter_internet=25))), 1)
        self.assertEqual(engine.events()[0]["start"], 6000)


class EngineHysteresisAndMergeTest(unittest.TestCase):
    def test_band_keeps_the_event_open_and_merge_closes_it_at_end_of_last_violation(self):
        engine = ThresholdEngine(default_config())  # ping_router: warn 20, margin 5, merge 3 s
        run(engine, [(0, sample_values(ping_router=25)), (250, sample_values(ping_router=17))])
        self.assertIsNone(engine.events()[0]["end"])  # 17 is in the band: still open
        self.assertEqual(engine.feed(500, sample_values(ping_router=14)), [])  # cleared from 500
        self.assertEqual(engine.feed(2000, sample_values(ping_router=25)), [])  # violation: same event
        self.assertEqual(engine.feed(2250, sample_values(ping_router=14)), [])  # cleared from 2250
        self.assertEqual(engine.feed(5249, sample_values(ping_router=14)), [])  # 2999 ms cleared
        closed = engine.feed(5250, sample_values(ping_router=14))  # 3000 ms cleared: closes
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["end"], 2000)  # the last time it was past the limit
        events = engine.events()
        self.assertEqual(len(events), 1)  # merged: one event, not two
        self.assertEqual((events[0]["start"], events[0]["end"]), (0, 2000))

    def test_a_violation_after_a_close_opens_a_new_event(self):
        engine = ThresholdEngine(default_config())
        run(engine, [(0, sample_values(ping_router=25)), (250, sample_values(ping_router=0)),
                     (3250, sample_values(ping_router=0))])
        self.assertEqual(engine.events()[0]["end"], 0)
        opened = engine.feed(4000, sample_values(ping_router=25))
        self.assertEqual(len(opened), 1)
        self.assertNotEqual(opened[0]["id"], engine.events()[0]["id"])
        self.assertEqual(len(engine.events()), 2)

    def test_hysteresis_for_below_uses_warn_plus_margin(self):
        engine = ThresholdEngine(cfg(wifi_signal={"for_s": 0}))  # warn 66, margin 3 (approved for_s is 10)
        run(engine, [(0, sample_values(wifi_signal=60)), (250, sample_values(wifi_signal=68))])
        self.assertIsNone(engine.events()[0]["end"])  # 68 < 69: still open
        run(engine, [(500, sample_values(wifi_signal=69)), (3499, sample_values(wifi_signal=69))])
        self.assertIsNone(engine.events()[0]["end"])
        closed = engine.feed(3500, sample_values(wifi_signal=69))
        self.assertEqual(closed[0]["end"], 0)

    def test_merge_window_constant(self):
        self.assertEqual(MERGE_MS, 3000)


class EngineNullAndGapTest(unittest.TestCase):
    def test_null_longer_than_two_seconds_breaks_a_pending_run(self):
        engine = ThresholdEngine(cfg(ping_router={"for_s": 5}))
        run(engine, [(0, sample_values(ping_router=25))])
        run(engine, [(t, sample_values()) for t in range(250, 2501, 250)])  # nulls from 250 to 2500
        run(engine, [(2750, sample_values(ping_router=25))])  # the run restarts here
        self.assertEqual(engine.feed(7000, sample_values(ping_router=25)), [])
        opened = engine.feed(7750, sample_values(ping_router=25))
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0]["start"], 2750)

    def test_null_of_two_seconds_or_less_does_not_break_the_run(self):
        engine = ThresholdEngine(cfg(ping_router={"for_s": 5}))
        run(engine, [(0, sample_values(ping_router=25))])
        run(engine, [(t, sample_values()) for t in range(250, 2001, 250)])  # gap 2000: not over 2 s
        opened = engine.feed(5000, sample_values(ping_router=25))
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0]["start"], 0)

    def test_open_event_closes_after_ten_seconds_without_a_value(self):
        engine = ThresholdEngine(default_config())
        run(engine, [(0, sample_values(ping_router=25))])
        self.assertEqual(engine.feed(10000, sample_values()), [])  # exactly 10 s: still open
        closed = engine.feed(10250, sample_values())
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["end"], 0)

    def test_a_gap_over_ten_seconds_closes_all_open_events(self):
        engine = ThresholdEngine(default_config())
        run(engine, [(0, sample_values(ping_router=25, loss_internet=2.0))])
        self.assertEqual(len(engine.events()), 2)
        changes = engine.feed(10001, sample_values(ping_router=25))
        closed = [event for event in changes if event["end"] is not None]
        self.assertEqual({event["metric"] for event in closed}, {"ping_router", "loss_internet"})
        self.assertTrue(all(event["end"] == 0 for event in closed))
        reopened = [event for event in changes if event["end"] is None]
        self.assertEqual(len(reopened), 1)
        self.assertEqual(reopened[0]["start"], 10001)

    def test_a_gap_of_exactly_ten_seconds_does_not_close(self):
        engine = ThresholdEngine(default_config())
        run(engine, [(0, sample_values(ping_router=25))])
        self.assertEqual(engine.feed(10000, sample_values(ping_router=25)), [])
        self.assertIsNone(engine.events()[0]["end"])

    def test_time_going_back_more_than_five_seconds_closes_and_restarts(self):
        engine = ThresholdEngine(default_config())
        run(engine, [(10000, sample_values(ping_router=25))])
        changes = engine.feed(4000, sample_values(ping_router=25))
        closed = [event for event in changes if event["end"] is not None]
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["end"], 10000)
        self.assertEqual([event["start"] for event in changes if event["end"] is None], [4000])

    def test_a_small_step_back_is_ignored(self):
        engine = ThresholdEngine(default_config())
        run(engine, [(10000, sample_values(ping_router=25))])
        self.assertEqual(engine.feed(9000, sample_values(ping_router=25)), [])
        self.assertEqual(len(engine.events()), 1)
        self.assertIsNone(engine.events()[0]["end"])
        self.assertEqual(engine.feed(9500, sample_values(ping_router=10)), [])  # not 5 s back from 10000


class EngineGpuDropTest(unittest.TestCase):
    def test_idle_gpu_never_opens_a_drop_event(self):
        engine = ThresholdEngine(default_config())
        series = [(t, sample_values(gpu_drop=5)) for t in range(0, 10001, 250)]
        self.assertEqual(run(engine, series), [])
        self.assertEqual(engine.events(), [])

    def test_busy_just_before_then_a_drop_opens_and_later_busy_is_not_retested(self):
        engine = ThresholdEngine(default_config())  # gpu_drop: warn 25, margin 10
        run(engine, [(t, sample_values(gpu_drop=90)) for t in range(0, 1001, 250)])
        opened = engine.feed(1250, sample_values(gpu_drop=10))
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0]["start"], 1250)
        # Busy history no longer matters once open: a low value stays low and the event stays open.
        self.assertEqual(engine.feed(1500, sample_values(gpu_drop=12)), [])
        self.assertIsNone(engine.events()[0]["end"])

    def test_fewer_than_four_busy_values_is_not_busy(self):
        engine = ThresholdEngine(default_config())
        run(engine, [(0, sample_values(gpu_drop=90)), (250, sample_values(gpu_drop=90)),
                     (500, sample_values(gpu_drop=90))])
        self.assertEqual(engine.feed(750, sample_values(gpu_drop=10)), [])

    def test_median_must_reach_fifty(self):
        engine = ThresholdEngine(default_config())
        run(engine, [(0, sample_values(gpu_drop=90)), (250, sample_values(gpu_drop=10)),
                     (500, sample_values(gpu_drop=10)), (750, sample_values(gpu_drop=10))])
        self.assertEqual(engine.feed(1000, sample_values(gpu_drop=10)), [])  # median 10: not busy

    def test_busy_window_is_five_seconds(self):
        engine = ThresholdEngine(default_config())
        run(engine, [(t, sample_values(gpu_drop=90)) for t in range(0, 1001, 250)])  # busy at 0..1000
        self.assertEqual(engine.feed(6500, sample_values(gpu_drop=10)), [])  # busy values are over 5 s old
        self.assertEqual(engine.events(), [])

    def test_gpu_drop_clears_at_warn_plus_margin(self):
        engine = ThresholdEngine(default_config())  # warn 25, margin 10: cleared at 35 or more
        run(engine, [(t, sample_values(gpu_drop=90)) for t in (0, 250, 500, 750)])
        run(engine, [(1000, sample_values(gpu_drop=10))])  # busy before, so the event opens
        self.assertEqual(len(engine.events()), 1)
        run(engine, [(1250, sample_values(gpu_drop=30))])  # 30 is in the band (25..35): still open
        self.assertIsNone(engine.events()[0]["end"])
        run(engine, [(1500, sample_values(gpu_drop=80))])  # cleared from 1500
        closed = engine.feed(4500, sample_values(gpu_drop=80))
        self.assertEqual(closed[0]["end"], 1000)  # the last time it was past the limit


class EngineRetentionTest(unittest.TestCase):
    def test_ttl_removes_closed_events_older_than_ttl_by_end(self):
        engine = ThresholdEngine(default_config(), ttl_s=10)
        run(engine, [(0, sample_values(ping_router=25))])
        run(engine, [(11000, sample_values())])  # a gap over 10 s closes it with end 0
        self.assertEqual(engine.events(), [])  # end 0 is 11 s before the newest time

    def test_ttl_keeps_events_that_are_exactly_ttl_old(self):
        engine = ThresholdEngine(default_config(), ttl_s=10)
        run(engine, [(0, sample_values(ping_router=25)), (250, sample_values(ping_router=14))])
        run(engine, [(3250, sample_values(ping_router=14))])  # merged: closed with end 0
        self.assertEqual(engine.events()[0]["end"], 0)
        run(engine, [(10000, sample_values())])  # 10 s after end 0: not older than the TTL
        self.assertEqual(len(engine.events()), 1)
        run(engine, [(10250, sample_values())])
        self.assertEqual(engine.events(), [])

    def test_cap_drops_the_oldest_closed_events_first(self):
        engine = ThresholdEngine(default_config(), max_events=2)
        run(engine, [(0, sample_values(ping_router=25))])
        run(engine, [(11000, sample_values(ping_router=25))])  # closes #1 at end 0, opens #2
        run(engine, [(22000, sample_values(ping_router=25))])  # closes #2, opens #3
        events = engine.events()
        self.assertEqual([event["start"] for event in events], [11000, 22000])
        self.assertIsNone(events[-1]["end"])

    def test_feed_returns_copies(self):
        engine = ThresholdEngine(default_config())
        opened = engine.feed(0, sample_values(ping_router=25))
        opened[0]["level"] = "tampered"
        self.assertEqual(engine.events()[0]["level"], "warn")
        listed = engine.events()
        listed[0]["peak"] = -1
        self.assertEqual(engine.events()[0]["peak"], 25)

    def test_events_are_oldest_start_first_and_recent_filters_by_end(self):
        engine = ThresholdEngine(default_config())
        run(engine, [(0, sample_values(ping_router=25))])
        run(engine, [(11000, sample_values(ping_router=25))])  # closes #1 at end 0
        run(engine, [(15000, sample_values(dpc_pct=3))])  # dpc_pct open from 15000 (for_s 10: not yet)
        self.assertEqual([event["start"] for event in engine.events()], [0, 11000])
        self.assertEqual([event["start"] for event in engine.recent(5000)], [11000])
        self.assertEqual([event["start"] for event in engine.recent(0)], [0, 11000])

    def test_engine_arguments_are_checked(self):
        for kwargs in ({"ttl_s": 0}, {"ttl_s": float("nan")}, {"max_events": 0}, {"max_events": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                ThresholdEngine(default_config(), **kwargs)

    def test_values_that_are_not_finite_numbers_count_as_null(self):
        engine = ThresholdEngine(default_config())
        self.assertEqual(engine.feed(0, sample_values(ping_router=float("nan"))), [])
        self.assertEqual(engine.feed(250, sample_values(ping_router=True)), [])
        self.assertEqual(engine.events(), [])
        self.assertEqual(len(engine.feed(500, sample_values(ping_router=25))), 1)


class GpuDropHoldTest(unittest.TestCase):
    """A drop with a hold (for_s): the busy test applies when the run starts, not on every sample."""

    def busy_then(self, engine, dip_from, dip_to, dip_value=10, busy_value=70):
        run(engine, [(t, sample_values(gpu_drop=busy_value)) for t in range(0, 6001, 250)])
        return run(engine, [(t, sample_values(gpu_drop=dip_value)) for t in range(dip_from, dip_to, 250)])

    def test_a_hold_opens_after_a_dip_that_would_drag_the_median_down(self):
        engine = ThresholdEngine(cfg(gpu_drop={"for_s": 4}))
        self.assertEqual(self.busy_then(engine, 6250, 10250), [])  # 6250..10000: 4 s not reached yet
        opened = engine.feed(10250, sample_values(gpu_drop=10))
        self.assertEqual(len(opened), 1)
        self.assertEqual((opened[0]["start"], opened[0]["level"], opened[0]["peak"]), (6250, "warn", 10))
        self.assertEqual(len(engine.events()), 1)

    def test_a_ten_second_hold_opens_after_twelve_seconds_of_dip(self):
        engine = ThresholdEngine(cfg(gpu_drop={"for_s": 10}))
        self.assertEqual(self.busy_then(engine, 6250, 16000), [])  # the last dip sample is 15750
        opened = engine.feed(16250, sample_values(gpu_drop=10))  # 10 s after the dip began
        self.assertEqual([event["start"] for event in opened], [6250])

    def test_a_dip_shorter_than_the_hold_gives_nothing(self):
        engine = ThresholdEngine(cfg(gpu_drop={"for_s": 4}))
        self.assertEqual(self.busy_then(engine, 6250, 7750), [])  # a 1.5 s dip
        self.assertEqual(run(engine, [(t, sample_values(gpu_drop=70)) for t in range(8000, 12001, 250)]), [])
        self.assertEqual(engine.events(), [])

    def test_a_long_idle_while_the_event_is_open_adds_no_new_event(self):
        engine = ThresholdEngine(cfg(gpu_drop={"for_s": 4}))
        self.busy_then(engine, 6250, 10500)  # the dip's last sample, 10250, opens the event
        self.assertEqual(len(engine.events()), 1)
        first_id = engine.events()[0]["id"]
        changes = run(engine, [(t, sample_values(gpu_drop=5)) for t in range(10500, 60001, 250)])
        self.assertTrue(all(event["id"] == first_id for event in changes))  # only its peak is pushed
        events = engine.events()
        self.assertEqual([event["id"] for event in events], [first_id])
        self.assertIsNone(events[0]["end"])
        self.assertEqual(events[0]["peak"], 5)

    def test_a_long_idle_with_a_hold_gives_nothing(self):
        engine = ThresholdEngine(cfg(gpu_drop={"for_s": 4}))
        self.assertEqual(run(engine, [(t, sample_values(gpu_drop=5)) for t in range(0, 60001, 250)]), [])
        self.assertEqual(engine.events(), [])


class PeakPushTest(unittest.TestCase):
    """An open event sends its peak again once it has grown, at most once per second of event time."""

    def test_growth_inside_a_second_waits_for_the_first_allowed_feed(self):
        engine = ThresholdEngine(default_config())  # ping_router: warn 20, crit 50
        (opened,) = engine.feed(0, sample_values(ping_router=25))
        self.assertEqual(opened["peak"], 25)
        self.assertEqual(engine.feed(250, sample_values(ping_router=26)), [])
        self.assertEqual(engine.feed(500, sample_values(ping_router=27)), [])
        pushed = engine.feed(1000, sample_values(ping_router=28))
        self.assertEqual([(e["id"], e["peak"], e["peak_t"]) for e in pushed], [(opened["id"], 28, 1000)])
        self.assertEqual(engine.feed(1250, sample_values(ping_router=29)), [])
        self.assertEqual(engine.feed(1500, sample_values(ping_router=29.5)), [])
        pushed = engine.feed(2000, sample_values(ping_router=30))
        self.assertEqual([(e["id"], e["peak"]) for e in pushed], [(opened["id"], 30)])

    def test_a_peak_that_does_not_grow_is_not_sent(self):
        engine = ThresholdEngine(default_config())
        engine.feed(0, sample_values(ping_router=25))
        for t in range(250, 5001, 250):
            self.assertEqual(engine.feed(t, sample_values(ping_router=25)), [])
        pushed = engine.feed(5250, sample_values(ping_router=26))  # grew, and 5 s since the last copy
        self.assertEqual([e["peak"] for e in pushed], [26])

    def test_escalation_is_immediate_and_restarts_the_second(self):
        engine = ThresholdEngine(default_config())
        engine.feed(0, sample_values(ping_router=25))
        self.assertEqual(engine.feed(250, sample_values(ping_router=30)), [])  # growth, not yet due
        escalated = engine.feed(500, sample_values(ping_router=60))  # crit: sent at once, with the peak
        self.assertEqual([(e["level"], e["peak"]) for e in escalated], [("crit", 60)])
        self.assertEqual(engine.feed(750, sample_values(ping_router=65)), [])  # 250 ms after that copy
        pushed = engine.feed(1500, sample_values(ping_router=66))
        self.assertEqual([e["peak"] for e in pushed], [66])

    def test_the_closing_message_carries_the_final_peak(self):
        engine = ThresholdEngine(default_config())
        engine.feed(0, sample_values(ping_router=25))
        self.assertEqual(engine.feed(250, sample_values(ping_router=27)), [])  # growth, not yet due
        self.assertEqual(engine.feed(500, sample_values(ping_router=14)), [])  # cleared from 500
        closed = engine.feed(3500, sample_values(ping_router=14))
        self.assertEqual(len(closed), 1)
        self.assertEqual((closed[0]["end"], closed[0]["peak"], closed[0]["peak_t"]), (250, 27, 250))

    def test_a_falling_drop_peak_is_pushed_once_a_second(self):
        engine = ThresholdEngine(default_config())
        run(engine, [(t, sample_values(gpu_drop=90)) for t in (0, 250, 500, 750)])
        (opened,) = engine.feed(1000, sample_values(gpu_drop=20))
        self.assertEqual(opened["peak"], 20)
        self.assertEqual(engine.feed(1250, sample_values(gpu_drop=15)), [])
        pushed = engine.feed(2000, sample_values(gpu_drop=12))
        self.assertEqual([(e["peak"], e["peak_t"]) for e in pushed], [(12, 2000)])


class LagCheckSupportTest(unittest.TestCase):
    def test_metric_ids_cover_every_metric_once(self):
        self.assertEqual(len(METRICS), len(set(METRICS)))
        self.assertEqual(len(METRICS), 15)


class GuardTest(unittest.TestCase):
    """Two traps found while writing the architecture documents. Both must hold on every platform."""

    def test_every_metric_but_ping_router_has_a_lag_area_and_no_area_names_an_unknown_id(self):
        areas = set(app._LIMIT_AREA)
        self.assertLessEqual(set(METRICS) - {"ping_router"}, areas, "a metric has no lag-check area")
        self.assertLessEqual(areas, set(METRICS), "a lag-check area is named for an id that is not a metric")

    def test_metric_values_returns_every_metric_id_for_an_empty_and_for_a_full_sample(self):
        empty = metric_values({"t": 0, "cpu": None, "gpu": None, "net": None})
        full = metric_values({
            "t": 1,
            "cpu": {"total": 12.5, "dpc_pct": 0.5, "ram_pct": 50.0},
            "gpu": {"temp_c": 70, "vram_used_mb": 2000, "vram_total_mb": 8000, "util_pct": 90},
            "net": {
                "targets": {
                    "router": {"rtt_ms": 3.0, "n": 40},
                    "cloudflare": {"rtt_ms": 9.0, "n": 40, "jitter_ms": 2.0, "loss_pct": 0.0},
                    "google": {"rtt_ms": 7.0, "n": 40, "jitter_ms": 4.0, "loss_pct": 1.0},
                    "game": {"rtt_ms": 60.0, "n": 40, "loss_pct": 2.0},
                },
                "wifi": {"signal_pct": 80},
                "up_mbps": 0.5,
                "down_mbps": 12.0,
            },
        })
        self.assertEqual(set(empty), set(METRICS))
        self.assertEqual(set(full), set(METRICS))


if __name__ == "__main__":
    unittest.main()
