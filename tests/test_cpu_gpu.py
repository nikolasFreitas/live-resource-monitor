import os
import sys
import time
import unittest

from live_resource_monitor.gpu import DEFAULT_LIBRARY, GpuCollector, decode_throttle, plausible_power

WINDOWS = sys.platform == "win32"
NEEDS_WINDOWS_CPU = "needs Windows: cpu.py reads this PC's processor counters through Windows DLLs and winreg"
if WINDOWS:  # cpu.py imports winreg and loads Windows DLLs at import, so it is imported only where they exist
    from live_resource_monitor.cpu import CpuCollector, compute_load, effective_mhz

CPU_SAMPLE_KEYS = {"total", "cores", "dpc_pct", "irq_pct", "freq_mhz",
                   "ram_used_gb", "ram_total_gb", "ram_pct"}
GPU_SAMPLE_KEYS = {"util_pct", "mem_util_pct", "vram_used_mb", "vram_total_mb", "temp_c",
                   "power_w", "power_limit_w", "clock_mhz", "mem_clock_mhz", "pstate",
                   "throttle_raw", "throttle"}


def snap(*cores):
    """Build a snapshot from (idle, kernel, user, dpc, irq) tuples."""
    return list(cores)


@unittest.skipUnless(WINDOWS, NEEDS_WINDOWS_CPU)
class ComputeLoadTests(unittest.TestCase):
    def test_idle_core_is_zero_percent(self):
        r = compute_load(snap((0, 0, 0, 0, 0)), snap((1000, 1000, 0, 0, 0)))
        self.assertEqual(r["total"], 0.0)
        self.assertEqual(r["cores"], [0.0])

    def test_half_busy(self):
        # kernel includes idle: total = 600 + 400 = 1000, idle = 500, busy = 500
        r = compute_load(snap((0, 0, 0, 0, 0)), snap((500, 600, 400, 0, 0)))
        self.assertEqual(r["total"], 50.0)
        self.assertEqual(r["cores"], [50.0])

    def test_fully_busy(self):
        r = compute_load(snap((0, 0, 0, 0, 0)), snap((0, 1000, 0, 0, 0)))
        self.assertEqual(r["total"], 100.0)
        self.assertEqual(r["cores"], [100.0])

    def test_mixed_cores_total_is_time_weighted(self):
        prev = snap((0, 0, 0, 0, 0), (0, 0, 0, 0, 0))
        cur = snap((500, 500, 500, 0, 0), (1000, 1000, 0, 0, 0))
        r = compute_load(prev, cur)
        self.assertEqual(r["cores"], [50.0, 0.0])
        self.assertEqual(r["total"], 25.0)

    def test_dpc_and_irq_percentages(self):
        r = compute_load(snap((0, 0, 0, 0, 0)), snap((500, 600, 400, 100, 50)))
        self.assertEqual(r["dpc_pct"], 10.0)
        self.assertEqual(r["irq_pct"], 5.0)

    def test_rounding_one_decimal(self):
        r = compute_load(snap((0, 0, 0, 0, 0)), snap((667, 1000, 0, 0, 0)))
        self.assertEqual(r["total"], 33.3)

    def test_zero_delta_everywhere_gives_none(self):
        s = snap((10, 20, 30, 0, 0))
        r = compute_load(s, s)
        self.assertIsNone(r["total"])
        self.assertIsNone(r["dpc_pct"])
        self.assertIsNone(r["irq_pct"])
        self.assertEqual(r["cores"], [None])

    def test_zero_delta_core_is_zero_when_snapshot_valid(self):
        prev = snap((0, 0, 0, 0, 0), (0, 0, 0, 0, 0))
        cur = snap((0, 0, 0, 0, 0), (0, 1000, 0, 0, 0))
        r = compute_load(prev, cur)
        self.assertEqual(r["cores"], [0.0, 100.0])
        self.assertEqual(r["total"], 100.0)

    def test_idle_counter_going_backwards_invalidates_snapshot(self):
        prev = snap((1000, 1000, 0, 0, 0), (0, 0, 0, 0, 0))
        cur = snap((500, 1000, 0, 0, 0), (0, 500, 0, 0, 0))
        r = compute_load(prev, cur)
        self.assertIsNone(r["total"])
        self.assertIsNone(r["dpc_pct"])
        self.assertIsNone(r["irq_pct"])
        self.assertEqual(r["cores"], [None, None])

    def test_kernel_counter_going_backwards_invalidates_snapshot(self):
        r = compute_load(snap((0, 1000, 0, 0, 0)), snap((0, 900, 0, 0, 0)))
        self.assertIsNone(r["total"])
        self.assertEqual(r["cores"], [None])

    def test_idle_larger_than_total_is_clamped(self):
        r = compute_load(snap((0, 0, 0, 0, 0)), snap((1200, 1000, 0, 0, 0)))
        self.assertEqual(r["total"], 0.0)
        self.assertEqual(r["cores"], [0.0])

    def test_length_mismatch_gives_none(self):
        r = compute_load(snap((0, 0, 0, 0, 0)), snap((0, 0, 0, 0, 0), (0, 0, 0, 0, 0)))
        self.assertIsNone(r["total"])
        self.assertEqual(r["cores"], [None, None])

    def test_no_prev_gives_none(self):
        r = compute_load(None, snap((0, 0, 0, 0, 0)))
        self.assertIsNone(r["total"])


@unittest.skipUnless(WINDOWS, NEEDS_WINDOWS_CPU)
class EffectiveMhzTests(unittest.TestCase):
    def test_nominal_at_full_performance(self):
        self.assertEqual(effective_mhz(2200.0, 100.0), 2200)

    def test_turbo_above_one_hundred_percent(self):
        # 1900 x 195.19 / 100 = 3708.61
        self.assertEqual(effective_mhz(1900.0, 195.19), 3709)

    def test_half_performance(self):
        self.assertEqual(effective_mhz(1900.0, 50.0), 950)

    def test_missing_input_gives_none(self):
        self.assertIsNone(effective_mhz(None, 100.0))
        self.assertIsNone(effective_mhz(1900.0, None))

    def test_non_finite_input_gives_none(self):
        self.assertIsNone(effective_mhz(float("nan"), 100.0))
        self.assertIsNone(effective_mhz(1900.0, float("inf")))

    def test_non_positive_input_gives_none(self):
        self.assertIsNone(effective_mhz(0.0, 100.0))
        self.assertIsNone(effective_mhz(1900.0, 0.0))
        self.assertIsNone(effective_mhz(1900.0, -5.0))


class DecodeThrottleTests(unittest.TestCase):
    def test_zero_is_empty(self):
        self.assertEqual(decode_throttle(0), [])

    def test_single_bit(self):
        self.assertEqual(decode_throttle(0x2), ["app_clocks"])

    def test_several_bits_low_to_high(self):
        self.assertEqual(decode_throttle(0x4 | 0x40 | 0x80), ["power_cap", "hw_thermal", "power_brake"])

    def test_reliability_bit(self):
        self.assertEqual(decode_throttle(0x400), ["reliability"])

    def test_unknown_bit(self):
        self.assertEqual(decode_throttle(0x800), ["unknown_0x800"])

    def test_known_and_unknown_mixed(self):
        self.assertEqual(decode_throttle(0x800 | 0x20 | 0x1), ["idle", "sw_thermal", "unknown_0x800"])

    def test_all_known_bits(self):
        # bits 0x1..0x100 plus 0x400 (reliability) are the ten named bits; 0x200 is not named
        names = decode_throttle(0x5FF)
        self.assertEqual(len(names), 10)
        self.assertFalse([n for n in names if n.startswith("unknown_")])


class PlausiblePowerTests(unittest.TestCase):
    def test_none_stays_none(self):
        self.assertIsNone(plausible_power(None, 140.0))
        self.assertIsNone(plausible_power(None, None))

    def test_reading_within_ceiling_is_kept(self):
        self.assertEqual(plausible_power(83.6, 140.0), 83.6)
        self.assertEqual(plausible_power(0.0, 140.0), 0.0)

    def test_reading_at_ceiling_is_kept(self):
        # ceiling = max(400, 2 x 140) = 400 for a 140 W limit
        self.assertEqual(plausible_power(400.0, 140.0), 400.0)

    def test_impossible_reading_is_dropped(self):
        # the incident: 590.01 W on an idle GPU with a 140 W limit
        self.assertIsNone(plausible_power(590.01, 140.0))

    def test_ceiling_grows_with_large_limit(self):
        # ceiling = max(400, 2 x 300) = 600
        self.assertEqual(plausible_power(500.0, 300.0), 500.0)
        self.assertIsNone(plausible_power(601.0, 300.0))

    def test_small_limit_still_allows_400(self):
        # ceiling = max(400, 2 x 55) = 400
        self.assertEqual(plausible_power(300.0, 55.0), 300.0)
        self.assertIsNone(plausible_power(410.0, 55.0))

    def test_no_limit_uses_400(self):
        self.assertEqual(plausible_power(399.9, None), 399.9)
        self.assertIsNone(plausible_power(400.1, None))
        self.assertIsNone(plausible_power(590.01, None))


class SampleRoutingTests(unittest.TestCase):
    """sample() must pass power_w through plausible_power, using the same call's limit."""

    def _collector(self, power_w_reading, limit_reading):
        g = GpuCollector.__new__(GpuCollector)  # no NVML needed: every call is faked
        g.available = True
        g._handle = 1
        g._initialized = False
        g._functions = {}
        readings = {"nvmlDeviceGetPowerUsage": power_w_reading,
                    "nvmlDeviceGetEnforcedPowerLimit": limit_reading}
        g._watts = lambda handle, name: readings.get(name)
        g._call = lambda name, *args: False
        g._memory = lambda handle: (None, None)
        return g

    def test_impossible_power_becomes_none_and_limit_is_kept(self):
        s = self._collector(590.01, 140.0).sample()
        self.assertIsNone(s["power_w"])
        self.assertEqual(s["power_limit_w"], 140.0)

    def test_plausible_power_passes_through(self):
        s = self._collector(83.6, 140.0).sample()
        self.assertEqual(s["power_w"], 83.6)


class GpuBadLibraryTests(unittest.TestCase):
    def test_missing_library_is_unavailable_and_never_raises(self):
        g = GpuCollector(r"C:\live_resource_monitor-test-missing\nvml.dll")
        self.assertFalse(g.available)
        self.assertIsNone(g.sample())
        self.assertEqual(g.info(), {"name": None, "driver": None})
        g.close()
        g.close()

    def test_relative_library_path_is_refused(self):
        g = GpuCollector("nvml.dll")
        self.assertFalse(g.available)
        self.assertIsNone(g.sample())
        g.close()
        g.close()


@unittest.skipUnless(WINDOWS, NEEDS_WINDOWS_CPU)
class CpuCloseTests(unittest.TestCase):
    def test_close_twice(self):
        c = CpuCollector()
        c.close()
        c.close()


@unittest.skipUnless(WINDOWS, NEEDS_WINDOWS_CPU)
class LiveCpuTests(unittest.TestCase):
    def test_live_sample(self):
        c = CpuCollector()
        try:
            info = c.info()
            self.assertEqual(set(info), {"name", "logical", "base_mhz"})
            self.assertEqual(info["logical"], os.cpu_count())
            if info["base_mhz"] is not None:  # None where the counter cannot be read (rule 8): not judged
                self.assertIsInstance(info["base_mhz"], int)
                self.assertTrue(500 <= info["base_mhz"] <= 8000, info["base_mhz"])
            time.sleep(0.5)
            s = c.sample()
            self.assertEqual(set(s), CPU_SAMPLE_KEYS)
            self.assertEqual(len(s["cores"]), info["logical"])
            self.assertIsNotNone(s["total"])
            self.assertTrue(0.0 <= s["total"] <= 100.0)
            for value in s["cores"]:
                self.assertIsInstance(value, float)
                self.assertTrue(0.0 <= value <= 100.0)
            for key in ("dpc_pct", "irq_pct"):
                if s[key] is not None:
                    self.assertTrue(0.0 <= s[key] <= 100.0, key)
            if s["freq_mhz"] is not None:
                self.assertIsInstance(s["freq_mhz"], int)
                self.assertTrue(100 <= s["freq_mhz"] <= 7000, s["freq_mhz"])
            self.assertTrue(0.0 < s["ram_total_gb"] < 1024.0)
            self.assertTrue(0.0 <= s["ram_used_gb"] <= s["ram_total_gb"])
            self.assertTrue(0.0 <= s["ram_pct"] <= 100.0)
        finally:
            c.close()
            c.close()


@unittest.skipUnless(WINDOWS, "needs Windows: it reads this PC's NVIDIA GPU through nvml.dll")
@unittest.skipUnless(os.path.isfile(DEFAULT_LIBRARY), "needs Windows: nvml.dll is not installed")
class LiveGpuTests(unittest.TestCase):
    def test_live_sample_on_this_pc(self):
        g = GpuCollector()
        try:
            self.assertTrue(g.available)
            info = g.info()
            self.assertIsInstance(info["name"], str)
            self.assertIsInstance(info["driver"], str)
            s = g.sample()
            self.assertEqual(set(s), GPU_SAMPLE_KEYS)
            self.assertTrue(0 <= s["util_pct"] <= 100)
            self.assertTrue(0 <= s["mem_util_pct"] <= 100)
            self.assertTrue(0 <= s["vram_used_mb"] <= s["vram_total_mb"])
            self.assertTrue(0 < s["vram_total_mb"])
            self.assertTrue(0 < s["temp_c"] < 120)
            # The enforced limit moves with Dynamic Boost, so check each reading on its own range.
            # power_w is None when the reading is implausible for this limit (plausible_power)
            self.assertTrue(s["power_w"] is None or 0.0 <= s["power_w"] <= max(400.0, 2 * s["power_limit_w"]))
            self.assertTrue(5.0 <= s["power_limit_w"] <= 600.0)
            self.assertTrue(0 <= s["clock_mhz"] < 5000)
            self.assertTrue(0 < s["mem_clock_mhz"] < 20000)
            self.assertTrue(s["pstate"] is None or 0 <= s["pstate"] <= 15)
            self.assertIsInstance(s["throttle_raw"], int)
            self.assertIsInstance(s["throttle"], list)
            self.assertEqual(s["throttle"], decode_throttle(s["throttle_raw"]))
        finally:
            g.close()
            g.close()


if __name__ == "__main__":
    unittest.main()
