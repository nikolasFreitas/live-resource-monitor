"""Tests for demo mode and the portable core: the made-up collectors (shape, determinism, the scenario through the
real threshold engine), the no-I/O and portable-import checks, the --bind rules, the hello flag, the saved limits,
SIGTERM, the HTTP endpoints, the stop request from the page and its refusals, and the page contract.

Run from the project root: python -m pytest tests
The real-collector comparisons run on Windows; elsewhere the fixed shapes below are the check.
"""

import asyncio
import base64
import contextlib
import http.client
import importlib
import io
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from unittest import mock

from live_resource_monitor import addresses, demo
from live_resource_monitor import server as srv
from live_resource_monitor.app import (
    DEFAULT_CONFIG_PATH,
    MonitorApp,
    _config_path_for,
    _parse_args,
    _stop_on_sigterm,
)
from live_resource_monitor.diagnosis import diagnose
from live_resource_monitor.thresholds import MERGE_MS, ThresholdEngine, default_config, metric_values

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WINDOWS = sys.platform == "win32"
PAGE = os.path.join(ROOT, "live_resource_monitor", "static", "index.html")
NONE = type(None)
ANY = object()  # any value: where the real collector may give null
LIST = object()  # a list of any content

# The output shapes of the real collectors (cpu.py, gpu.py, netmon.py). A tuple means "any of these".
CPU_INFO = {"name": str, "logical": int, "base_mhz": int}
CPU_SAMPLE = {"total": float, "cores": LIST, "dpc_pct": float, "irq_pct": float, "freq_mhz": int,
              "ram_used_gb": float, "ram_total_gb": float, "ram_pct": float}
GPU_INFO = {"name": str, "driver": str}
GPU_SAMPLE = {"util_pct": int, "mem_util_pct": int, "vram_used_mb": int, "vram_total_mb": int, "temp_c": int,
              "power_w": float, "power_limit_w": float, "clock_mhz": int, "mem_clock_mhz": int, "pstate": int,
              "throttle_raw": int, "throttle": LIST}
TARGET = {"ip": str, "rtt_ms": (float, NONE), "sent": int, "lost": int, "n": int, "last_ms": (float, NONE),
          "avg_ms": (float, NONE), "median_ms": (float, NONE), "max_ms": (float, NONE), "p95_ms": (float, NONE),
          "jitter_ms": (float, NONE), "loss_pct": (float, NONE), "spikes": int}
WIFI = {"signal_pct": int, "rssi_dbm": int, "rx_mbps": float, "tx_mbps": float, "channel": int}
NET_INFO = {"adapter": str, "gateway": str, "link_mbps": float,
            "targets": {"router": str, "cloudflare": str, "google": str, "game": (str, NONE)}}
NET_SAMPLE = {"targets": {"router": TARGET, "cloudflare": TARGET, "google": TARGET, "game": (TARGET, NONE)},
              "down_mbps": float, "up_mbps": float, "in_errors": int, "in_discards": int, "out_errors": int,
              "out_discards": int, "tcp_retrans_per_s": float, "udp_in_errors_per_s": float, "wifi": WIFI}


class FakeClock:
    """A clock the test moves by hand. Calling it gives the current time in seconds."""

    def __init__(self, now: float = 0.0) -> None:
        self.now = float(now)

    def __call__(self) -> float:
        return self.now


class FakeCpu:
    def info(self):
        return {"name": "Fake CPU", "logical": 4, "base_mhz": None}

    def sample(self):
        return None

    def close(self):
        pass


class FakeGpu:
    available = False

    def info(self):
        return {"name": None, "driver": None}

    def sample(self):
        return None

    def close(self):
        pass


class FakeNet:
    def info(self):
        return {"adapter": None, "gateway": None, "link_mbps": None,
                "targets": {"router": None, "cloudflare": "1.1.1.1", "google": "8.8.8.8", "game": None}}

    def sample(self):
        return None

    def start(self):
        pass

    def set_game_server(self, ip):
        pass

    def close(self):
        pass


def _problems(value, shape, where: str = "value") -> list:
    """The differences between value and shape, as text. A shape is a type (exact match), a tuple (any of
    its options), a dict (the same keys with shapes of their own), LIST (any list) or ANY (anything)."""
    if shape is ANY:
        return []
    if shape is LIST:
        return [] if isinstance(value, list) else [f"{where}: expected a list, got {type(value).__name__}"]
    if isinstance(shape, tuple):
        if any(not _problems(value, option, where) for option in shape):
            return []
        return [f"{where}: {type(value).__name__} is none of the expected types"]
    if isinstance(shape, dict):
        if not isinstance(value, dict):
            return [f"{where}: expected an object, got {type(value).__name__}"]
        found = []
        if set(value) != set(shape):
            found.append(f"{where}: keys differ, extra {sorted(set(value) - set(shape))}, "
                         f"missing {sorted(set(shape) - set(value))}")
        for key in shape:
            if key in value:
                found += _problems(value[key], shape[key], f"{where}.{key}")
        return found
    if type(value) is shape:
        return []
    return [f"{where}: expected {shape.__name__}, got {type(value).__name__}"]


def _shape_of(value):
    """The shape of a real collector's output: its types, with ANY where the real value is null."""
    if value is None:
        return ANY
    if isinstance(value, dict):
        return {key: _shape_of(item) for key, item in value.items()}
    if isinstance(value, list):
        return LIST
    return type(value)


def _null_paths(value, where: str = "") -> list:
    """The paths of the null values in a nested output (dicts and lists)."""
    if value is None:
        return [where]
    if isinstance(value, dict):
        found = []
        for key, item in value.items():
            found += _null_paths(item, f"{where}.{key}" if where else key)
        return found
    return []


CYCLE_MS = round(demo.CYCLE_S * 1000)  # the scenario's cycle, in milliseconds


def _episodes(seconds: float) -> list:
    """Events the real threshold engine opens for the demo, sampled every 0.5 s with a fake clock."""
    clock = FakeClock()
    cpu = demo.DemoCpuCollector(clock=clock)
    gpu = demo.DemoGpuCollector(clock=clock)
    net = demo.DemoNetworkCollector(clock=clock)
    engine = ThresholdEngine(default_config())
    step = 0
    while step * 500 <= seconds * 1000:
        clock.now = step * 0.5
        sample = {"t": step * 500, "cpu": cpu.sample(), "gpu": gpu.sample(), "net": net.sample()}
        engine.feed(step * 500, metric_values(sample))
        step += 1
    return engine.events()


def _sampled(seconds: float, keep: int = 60) -> list:
    """The demo samples up to `seconds`, every 0.5 s. Only the last `keep` are kept, as the app keeps 30 s."""
    clock = FakeClock()
    cpu = demo.DemoCpuCollector(clock=clock)
    gpu = demo.DemoGpuCollector(clock=clock)
    net = demo.DemoNetworkCollector(clock=clock)
    rows = []
    step = 0
    while step * 0.5 <= seconds:
        clock.now = step * 0.5
        rows.append({"t": step * 500, "cpu": cpu.sample(), "gpu": gpu.sample(), "net": net.sample()})
        rows = rows[-keep:]
        step += 1
    return rows


def _covered_ms(events: list, until_ms: int, tail_ms: int = 0) -> int:
    """Milliseconds before until_ms covered by at least one event: from its start to its end, plus tail_ms (the
    engine keeps an event open for MERGE_MS after its value clears). An open event runs to until_ms."""
    spans = sorted((event["start"], until_ms if event["end"] is None else min(event["end"] + tail_ms, until_ms))
                   for event in events if event["start"] < until_ms)
    covered, reach = 0, None
    for start, end in spans:
        if reach is None or start > reach:
            covered += end - start
            reach = end
        elif end > reach:
            covered += end - reach
            reach = end
    return covered


def _load_netmon():
    """The netmon module. Off Windows its two DLL loads are stubbed during the import, so the check runs anywhere
    and the module object that other tests use is left as it was."""
    if WINDOWS:
        from live_resource_monitor import netmon
        return netmon
    name = "live_resource_monitor.netmon"
    saved = sys.modules.pop(name, None)
    try:
        with mock.patch("ctypes.WinDLL", create=True, new=mock.MagicMock()):
            return importlib.import_module(name)
    finally:
        sys.modules.pop(name, None)
        if saved is not None:
            sys.modules[name] = saved


_NO_IO_SCRIPT = """
import json, socket, sys
created = []
original_init = socket.socket.__init__
def counting_init(self, *args, **kwargs):
    created.append(args)
    original_init(self, *args, **kwargs)
socket.socket.__init__ = counting_init
from live_resource_monitor.app import MonitorApp
monitor = MonitorApp(demo=True, port=0, game_server="192.0.2.10")
monitor.cpu.sample()
monitor.gpu.sample()
monitor.net.start()
monitor.net.set_game_server("192.0.2.11")
monitor.net.sample()
monitor.net.sample()
monitor.net.close()
monitor.cpu.close()
monitor.gpu.close()
loaded = [name for name in ("live_resource_monitor.netmon", "live_resource_monitor.cpu",
                             "live_resource_monitor.gpu") if name in sys.modules]
print(json.dumps({"sockets": len(created), "loaded": loaded}))
"""

_PORTABLE_SCRIPT = """
import ctypes, json, sys
sys.modules["winreg"] = None  # cpu.py imports winreg: the portable core must not need it
if hasattr(ctypes, "WinDLL"):
    del ctypes.WinDLL  # and must not need any Windows DLL, as on Linux
import live_resource_monitor.app, live_resource_monitor.server, live_resource_monitor.store
import live_resource_monitor.diagnosis, live_resource_monitor.thresholds
import live_resource_monitor.demo, live_resource_monitor.addresses
monitor = live_resource_monitor.app.MonitorApp(demo=True, port=0)
monitor.cpu.sample()
monitor.gpu.sample()
monitor.net.sample()
monitor.cpu.close()
monitor.gpu.close()
monitor.net.close()
live_resource_monitor.app._lower_priority()
loaded = [name for name in ("live_resource_monitor.netmon", "live_resource_monitor.cpu",
                             "live_resource_monitor.gpu") if name in sys.modules]
print(json.dumps({"loaded": loaded}))
"""

_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _start_demo(*extra: str):
    """Start the demo as its own process on a free port. Returns (process, first output line)."""
    command = [sys.executable, "-m", "live_resource_monitor", "--demo", "--no-browser", "--port", "0", *extra]
    proc = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    watchdog = threading.Timer(30, proc.kill)
    watchdog.start()
    try:
        line = proc.stdout.readline()
    finally:
        watchdog.cancel()
    return proc, line.strip()


def _port_of(line: str) -> int:
    match = re.fullmatch(r"Live Resource Monitor \(DEMO DATA\): http://127\.0\.0\.1:(\d+)  \(Ctrl\+C to stop\)", line)
    return int(match.group(1)) if match else 0


def _file_stamp(path: str):
    """(modification time, size) of a file, or None when it does not exist. Only read, never written."""
    try:
        info = os.stat(path)
    except FileNotFoundError:
        return None
    return info.st_mtime_ns, info.st_size


def _get_json(port: int, path: str) -> dict:
    with _NO_PROXY.open(f"http://127.0.0.1:{port}{path}", timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


def _request(port: int, method: str, path: str, headers: dict, body: bytes | None = None) -> tuple:
    """One request on its own connection to the demo's loopback address. Returns (status, headers, body)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        return response.status, response.headers, response.read()
    finally:
        conn.close()


def _open_websocket(port: int):
    """A WebSocket to the demo's /ws with the page's Origin, by a raw handshake. Returns (socket, file, status line)."""
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    stream = sock.makefile("rb")
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    sock.sendall((f"GET /ws HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: http://127.0.0.1:{port}\r\n"
                  "Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                  f"Sec-WebSocket-Key: {key}\r\n\r\n").encode("ascii"))
    status = stream.readline()
    while stream.readline() not in (b"\r\n", b""):
        pass  # the rest of the handshake's headers
    return sock, stream, status


def _read_bytes(stream, count: int) -> bytes:
    data = stream.read(count)
    if data is None or len(data) != count:
        raise EOFError("the connection closed early")
    return data


def _read_frame(stream) -> tuple:
    """Opcode and payload of the next server frame (server frames are not masked)."""
    first, second = _read_bytes(stream, 2)
    size = second & 0x7F
    if size == 126:
        size = int.from_bytes(_read_bytes(stream, 2), "big")
    elif size == 127:
        size = int.from_bytes(_read_bytes(stream, 8), "big")
    return first & 0x0F, _read_bytes(stream, size)


def _close_code(stream) -> int | None:
    """Skip the other frames and return the code of the close frame (None when it carries none)."""
    while True:
        opcode, payload = _read_frame(stream)
        if opcode == 0x8:
            return int.from_bytes(payload[:2], "big") if len(payload) >= 2 else None


class DemoShapeTest(unittest.TestCase):
    """The demo output has the keys, nesting and value types of the real collectors."""

    def test_cpu_output_has_the_real_shape(self):
        clock = FakeClock()
        cpu = demo.DemoCpuCollector(clock=clock)
        self.assertEqual(_problems(cpu.info(), CPU_INFO, "cpu.info"), [])
        for now in (0.0, 12.5, 61.0):
            clock.now = now
            self.assertEqual(_problems(cpu.sample(), CPU_SAMPLE, "cpu.sample"), [])
        self.assertEqual(len(cpu.sample()["cores"]), cpu.info()["logical"])

    def test_gpu_output_has_the_real_shape(self):
        clock = FakeClock()
        gpu = demo.DemoGpuCollector(clock=clock)
        self.assertEqual(_problems(gpu.info(), GPU_INFO, "gpu.info"), [])
        for now in (0.0, 31.0, 50.0, 80.0):
            clock.now = now
            self.assertEqual(_problems(gpu.sample(), GPU_SAMPLE, "gpu.sample"), [])
        self.assertTrue(demo.DemoGpuCollector.available)

    def test_network_output_has_the_real_shape(self):
        clock = FakeClock()
        net = demo.DemoNetworkCollector(game_server="192.0.2.10", clock=clock)
        self.assertEqual(_problems(net.info(), NET_INFO, "net.info"), [])
        for now in (0.0, 1.0, 40.0, 95.0):
            clock.now = now
            self.assertEqual(_problems(net.sample(), NET_SAMPLE, "net.sample"), [])

    def test_null_appears_only_where_the_real_collector_can_give_it(self):
        clock = FakeClock()
        net = demo.DemoNetworkCollector(clock=clock)
        cpu = demo.DemoCpuCollector(clock=clock)
        gpu = demo.DemoGpuCollector(clock=clock)
        # The first sample comes before any ping has completed, so its window is empty. Jitter needs two pings,
        # so it is null there, as the real collector's is.
        self.assertIn("targets.router.jitter_ms", _null_paths(net.sample()))
        clock.now = 5.0  # twenty pings into the window
        self.assertEqual(_null_paths(net.sample()), ["targets.game"])
        self.assertEqual(_null_paths(net.info()), ["targets.game"])
        net.set_game_server("192.0.2.10")
        clock.now = 6.0  # one second on: pings have completed since the last sample, so every figure is there
        self.assertEqual(_null_paths(net.sample()), [])
        self.assertEqual(_null_paths(net.info()), [])
        self.assertEqual(_null_paths(cpu.sample()), [])
        self.assertEqual(_null_paths(gpu.sample()), [])

    @unittest.skipUnless(WINDOWS, "needs Windows: it compares the demo with this PC's real collectors")
    def test_shapes_match_the_real_collectors_on_windows(self):
        """On Windows the demo has the same keys and value types as the real collectors' output."""
        from live_resource_monitor.cpu import CpuCollector
        from live_resource_monitor.gpu import GpuCollector
        from live_resource_monitor.netmon import CLOUDFLARE_IP, GOOGLE_IP, NetworkCollector

        self.assertEqual((demo.CLOUDFLARE_IP, demo.GOOGLE_IP), (CLOUDFLARE_IP, GOOGLE_IP))
        clock = FakeClock(40.0)
        real_cpu = CpuCollector()
        try:
            self.assertEqual(_problems(demo.DemoCpuCollector(clock=clock).info(), _shape_of(real_cpu.info())), [])
            real_sample = real_cpu.sample()
            self.assertEqual(_problems(demo.DemoCpuCollector(clock=clock).sample(), _shape_of(real_sample)), [])
        finally:
            real_cpu.close()
        real_gpu = GpuCollector()
        try:
            self.assertEqual(_problems(demo.DemoGpuCollector(clock=clock).info(), _shape_of(real_gpu.info())), [])
            real_sample = real_gpu.sample()  # None when the NVIDIA driver is not available
            self.assertEqual(_problems(demo.DemoGpuCollector(clock=clock).sample(), _shape_of(real_sample)), [])
        finally:
            real_gpu.close()
        real_net = NetworkCollector()  # no start(): nothing is pinged, only counters are read
        try:
            self.assertEqual(_problems(demo.DemoNetworkCollector(clock=clock).info(), _shape_of(real_net.info())), [])
            real_sample = real_net.sample()
            self.assertEqual(_problems(demo.DemoNetworkCollector(clock=clock).sample(), _shape_of(real_sample)), [])
        finally:
            real_net.close()


class DemoDeterminismTest(unittest.TestCase):
    """The output depends only on the seed and the clock, and the scenario repeats every cycle."""

    def _samples(self, seed: int, times: list) -> list:
        clock = FakeClock()
        cpu = demo.DemoCpuCollector(seed=seed, clock=clock)
        gpu = demo.DemoGpuCollector(seed=seed, clock=clock)
        net = demo.DemoNetworkCollector(seed=seed, clock=clock)
        out = []
        for now in times:
            clock.now = now
            out.append((cpu.sample(), gpu.sample(), net.sample()))
        return out

    def test_same_seed_and_clock_give_the_same_values(self):
        times = [step * 0.5 for step in range(240)]
        self.assertEqual(self._samples(1, times), self._samples(1, times))

    def test_another_seed_gives_other_values(self):
        times = [step * 0.5 for step in range(40)]
        self.assertNotEqual(self._samples(1, times), self._samples(2, times))

    def test_the_scenario_repeats_every_cycle(self):
        # Each pair is a sample and the one before it, so sent and lost match. After the first 30 s every ping
        # window is full, so one cycle later the output is the same.
        for now in (40.0, 61.5, 100.0):
            samples = self._samples(1, [now - 0.5, now, now + demo.CYCLE_S - 0.5, now + demo.CYCLE_S])
            self.assertEqual(samples[1], samples[3], f"at {now} s")


class DemoScenarioTest(unittest.TestCase):
    """Fed through the real threshold engine with the default limits, the episodes open the events specified."""

    @classmethod
    def setUpClass(cls):
        cls.events = _episodes(2 * demo.CYCLE_S)

    def test_the_first_event_appears_within_30_seconds(self):
        self.assertLessEqual(min(event["start"] for event in self.events), 30_000)

    def test_at_least_three_metrics_have_events_in_the_first_120_seconds(self):
        metrics = {event["metric"] for event in self.events if event["start"] < 120_000}
        self.assertGreaterEqual(len(metrics), 3, sorted(metrics))

    def test_the_episodes_are_the_ones_the_scenario_describes(self):
        first_cycle = {(event["metric"], event["start"]) for event in self.events if event["start"] < CYCLE_MS}
        metrics = {metric for metric, _ in first_cycle}
        self.assertEqual(metrics, {"ping_internet", "gpu_drop", "gpu_temp", "loss_internet"})
        levels = {event["metric"]: event["level"] for event in self.events if event["start"] < CYCLE_MS}
        self.assertEqual(levels["ping_internet"], "crit")
        self.assertEqual(levels["loss_internet"], "crit")
        dip = [start for metric, start in first_cycle if metric == "gpu_drop"]
        self.assertEqual(len(dip), 1)
        self.assertTrue(29_000 <= dip[0] <= 31_000, dip)  # the GPU is busy until the dip, so it counts

    def test_the_loss_event_opens_during_the_burst_and_reaches_critical(self):
        start, end = demo.LOSS_BURST_S
        losses = [event for event in self.events if event["metric"] == "loss_internet" and event["start"] < CYCLE_MS]
        self.assertEqual(len(losses), 1)
        self.assertTrue(start * 1000 <= losses[0]["start"] <= end * 1000, losses[0]["start"])
        self.assertEqual(losses[0]["level"], "crit")
        self.assertGreaterEqual(losses[0]["peak"], 5.0)  # at least 5 % of the window's pings were lost

    def test_the_episodes_repeat_every_cycle(self):
        first = sorted((event["metric"], event["start"]) for event in self.events if event["start"] < CYCLE_MS)
        second = sorted((event["metric"], event["start"] - CYCLE_MS) for event in self.events
                        if CYCLE_MS <= event["start"] < 2 * CYCLE_MS)
        self.assertEqual(first, second)

    def test_most_of_the_time_everything_stays_inside_the_limits(self):
        # an event is open from its start to its end; with the engine's close delay added it is still under half
        self.assertLess(_covered_ms(self.events, CYCLE_MS), CYCLE_MS / 2)
        self.assertLess(_covered_ms(self.events, CYCLE_MS, tail_ms=MERGE_MS), CYCLE_MS / 2)

    def test_the_loss_burst_is_blamed_on_the_internet_not_the_router(self):
        rows = _sampled(77.0)  # the burst's lost pings are still in the 30 s window at 77 s
        self.assertEqual(rows[-1]["net"]["targets"]["router"]["loss_pct"], 0.0)
        self.assertGreater(rows[-1]["net"]["targets"]["cloudflare"]["loss_pct"], 1.5)
        titles = [finding["title"] for finding in diagnose(rows)]
        self.assertIn("Trouble likely past the router: ISP or internet", titles)
        self.assertFalse([title for title in titles if title.startswith("Delay likely starts between")], titles)


def _pings(interval_s: float, seconds: float) -> list:
    """(time in s, sample) pairs of a demo run whose samples are interval_s seconds apart."""
    clock = FakeClock()
    net = demo.DemoNetworkCollector(clock=clock)
    rows = []
    for k in range(1, round(seconds / interval_s) + 1):
        clock.now = k * interval_s
        rows.append((k * interval_s, net.sample()))
    return rows


class DemoPingTest(unittest.TestCase):
    """The pings follow the real collector: each ping has one outcome, reported by the sample that completes it."""

    SECONDS = 120.0
    INTERVALS = (0.25, 0.5, 1.0)

    @classmethod
    def setUpClass(cls):
        cls.runs = {interval: _pings(interval, cls.SECONDS) for interval in cls.INTERVALS}

    def _total(self, interval: float, target: str, key: str) -> int:
        return sum(sample["targets"][target][key] for _, sample in self.runs[interval])

    def test_the_sent_pings_add_up_to_the_pings_elapsed_at_every_interval(self):
        for interval in self.INTERVALS:
            for target in ("router", "cloudflare", "google"):
                with self.subTest(interval=interval, target=target):
                    self.assertEqual(self._total(interval, target, "sent"), round(self.SECONDS / demo.PING_SLOT_S))

    def test_each_sample_reports_the_pings_completed_since_the_previous_one(self):
        for interval in self.INTERVALS:
            with self.subTest(interval=interval):
                sent = {sample["targets"]["cloudflare"]["sent"] for _, sample in self.runs[interval]}
                self.assertEqual(sent, {round(interval / demo.PING_SLOT_S)})

    def test_the_lost_pings_add_up_to_the_lost_slots_at_every_interval(self):
        lost_slots = self._total(0.25, "cloudflare", "lost")  # at 0.25 s each sample reports one ping
        self.assertGreater(lost_slots, 0)
        for interval in self.INTERVALS:
            for target in ("cloudflare", "google"):
                with self.subTest(interval=interval, target=target):
                    self.assertEqual(self._total(interval, target, "lost"), lost_slots)
            with self.subTest(interval=interval, target="router"):
                self.assertEqual(self._total(interval, "router", "lost"), 0)

    def test_lost_pings_appear_during_the_burst_and_nowhere_else(self):
        start, end = demo.LOSS_BURST_S
        for interval in self.INTERVALS:
            with self.subTest(interval=interval):
                reported = [when for when, sample in self.runs[interval] if sample["targets"]["cloudflare"]["lost"]]
                self.assertTrue(reported)
                for when in reported:
                    # a ping sent at s completes at s + PING_SLOT_S, and a sample reports those completed since the last
                    self.assertTrue(start < when <= end + demo.PING_SLOT_S + interval, when)

    def test_the_window_loss_is_the_loss_of_the_pings_in_the_window(self):
        rows = self.runs[0.25]  # each sample completes one ping, so its lost count is that ping's outcome
        lost = [sample["targets"]["cloudflare"]["lost"] for _, sample in rows]
        for index, (_, sample) in enumerate(rows):
            window = lost[max(0, index - demo.PING_WINDOW + 1): index + 1]
            cloudflare = sample["targets"]["cloudflare"]
            self.assertEqual(cloudflare["n"], len(window), index)
            if len(window) >= 20:  # the threshold engine judges a target only with 20 pings in its window
                self.assertEqual(cloudflare["loss_pct"], round(sum(window) * 100 / len(window), 1), index)

    def test_the_window_figures_do_not_depend_on_the_sample_interval(self):
        keys = ("n", "loss_pct", "median_ms", "p95_ms", "jitter_ms", "avg_ms", "max_ms", "spikes")
        for when in (30.0, 60.0, 90.0, 120.0):
            fine = self.runs[0.25][round(when / 0.25) - 1][1]["targets"]["cloudflare"]
            coarse = self.runs[1.0][round(when / 1.0) - 1][1]["targets"]["cloudflare"]
            with self.subTest(at=when):
                self.assertEqual({key: fine[key] for key in keys}, {key: coarse[key] for key in keys})

    def test_rtt_is_the_worst_answered_ping_since_the_previous_sample(self):
        for interval in self.INTERVALS:
            for when, sample in self.runs[interval]:
                for target in ("router", "cloudflare", "google"):
                    figures = sample["targets"][target]
                    with self.subTest(interval=interval, at=when, target=target):
                        if figures["sent"] == figures["lost"]:  # nothing answered since the previous sample
                            self.assertIsNone(figures["rtt_ms"])
                        else:
                            self.assertIsNotNone(figures["rtt_ms"])

    def test_a_sample_with_no_new_completed_ping_reports_no_rtt(self):
        clock = FakeClock()
        net = demo.DemoNetworkCollector(clock=clock)
        clock.now = 10.0
        net.sample()
        again = net.sample()["targets"]["cloudflare"]  # the same instant: no ping has completed since
        self.assertEqual((again["sent"], again["lost"], again["rtt_ms"]), (0, 0, None))


class DemoNoIoTest(unittest.TestCase):
    """Building and sampling a demo app opens no socket and loads none of the Windows collectors."""

    def test_no_socket_is_opened_and_no_windows_collector_is_loaded(self):
        proc = subprocess.run([sys.executable, "-c", _NO_IO_SCRIPT], cwd=ROOT, capture_output=True, text=True,
                              timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(result, {"sockets": 0, "loaded": []})


class PortableCoreTest(unittest.TestCase):
    """The portable core imports and runs with no Windows DLL and no winreg, as it must on Linux."""

    def test_the_portable_core_runs_without_windows_dlls(self):
        proc = subprocess.run([sys.executable, "-c", _PORTABLE_SCRIPT], cwd=ROOT, capture_output=True, text=True,
                              timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout.strip().splitlines()[-1]), {"loaded": []})

    def test_the_game_server_check_is_the_same_in_both_places(self):
        netmon = _load_netmon()
        self.assertIs(netmon.validate_game_server, addresses.validate_game_server)
        self.assertEqual(addresses.validate_game_server(" 10.0.0.5 "), "10.0.0.5")
        for bad in ("127.0.0.1", "example.com", "224.0.0.1", "255.255.255.255", "::1"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                addresses.validate_game_server(bad)
        with self.assertRaisesRegex(ValueError, "^unusable game server address: 127.0.0.1$"):
            netmon.validate_game_server("127.0.0.1")
        with self.assertRaisesRegex(ValueError, "^not a dotted IPv4 address: 'example.com'$"):
            netmon.validate_game_server("example.com")


class BindRuleTest(unittest.TestCase):
    """--bind 0.0.0.0 is accepted only together with --demo; everything else stays on 127.0.0.1."""

    def test_the_default_is_the_loopback_address_and_not_demo(self):
        args = _parse_args([])
        self.assertEqual(args.bind, "127.0.0.1")
        self.assertFalse(args.demo)

    def test_all_interfaces_is_accepted_with_demo(self):
        args = _parse_args(["--demo", "--bind", "0.0.0.0"])
        self.assertEqual((args.demo, args.bind), (True, "0.0.0.0"))

    def test_all_interfaces_without_demo_is_an_argparse_error_with_exit_code_2(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as caught:
            _parse_args(["--bind", "0.0.0.0"])
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("--bind 0.0.0.0 is only allowed with --demo", stderr.getvalue())

    def test_other_addresses_are_refused_by_the_parser(self):
        for argv in (["--demo", "--bind", "192.0.2.5"], ["--bind", "localhost"]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as caught:
                _parse_args(argv)
            self.assertEqual(caught.exception.code, 2)

    def test_the_monitor_refuses_other_binds_unless_demo(self):
        with self.assertRaisesRegex(ValueError, "only allowed with demo"):
            MonitorApp(bind="0.0.0.0", cpu=FakeCpu(), gpu=FakeGpu(), net=FakeNet())
        with self.assertRaisesRegex(ValueError, "bind must be one of"):
            MonitorApp(demo=True, bind="192.0.2.5")
        self.assertEqual(MonitorApp(demo=True, bind="0.0.0.0", port=0).demo, True)

    def test_the_server_accepts_only_the_two_addresses(self):
        for bind in ("10.0.0.1", "localhost", ""):
            with self.subTest(bind=bind), self.assertRaises(ValueError):
                srv.MonitorServer(static_dir=".", hello=dict, history=list, on_message=lambda m: None,
                                  health=dict, bind=bind)

    def test_the_server_listens_on_the_chosen_address_only(self):
        calls = []

        class FakeSocket:
            def getsockname(self):
                return ("0.0.0.0", 8780)

        class FakeListener:
            sockets = [FakeSocket()]

        async def fake_start_server(callback, host=None, port=None, **kwargs):
            calls.append((host, port))
            return FakeListener()

        async def run():
            listening = srv.MonitorServer(static_dir=".", hello=dict, history=list, on_message=lambda m: None,
                                          health=dict, port=8780, bind="0.0.0.0")
            with mock.patch.object(asyncio, "start_server", fake_start_server):
                await listening.start()
            return listening.port

        self.assertEqual(asyncio.run(run()), 8780)
        self.assertEqual(calls, [("0.0.0.0", 8780)])


class HelloAndPageTest(unittest.TestCase):
    """hello says whether the data is made up; the page shows the badge and the title suffix for it."""

    def test_hello_reports_demo_true_in_demo_mode_and_false_for_the_real_monitor(self):
        self.assertIs(MonitorApp(demo=True, port=0)._hello()["demo"], True)
        self.assertIs(MonitorApp(cpu=FakeCpu(), gpu=FakeGpu(), net=FakeNet(), port=0)._hello()["demo"], False)

    def test_the_page_has_the_badge_text_and_the_title_suffix(self):
        with open(PAGE, encoding="utf-8") as handle:
            page = handle.read()
        self.assertIn("DEMO DATA: not your PC", page)
        self.assertIn("BASE_TITLE + ' (demo)'", page)
        self.assertIn("setDemo(msg.demo === true);", page)

    def test_the_info_texts_no_longer_describe_one_computer(self):
        with open(PAGE, encoding="utf-8") as handle:
            page = handle.read()
        old = ["laptop's graphics chip", "8 GB video memory", "32 threads that are busy", "32 GB system memory",
               "all 32 threads busy", "share of 32 GB in use", "airflow under the laptop",
               "Set the laptop's performance mode"]
        new = ["Core temperature of the graphics chip", "Share of the GPU's video memory in use",
               "Share of all CPU threads that are busy", "Share of the system memory in use",
               "the share of all CPU threads busy", "the share of system memory in use",
               "Improve airflow around the computer", "On a laptop, use the performance mode"]
        for phrase in old:
            self.assertNotIn(phrase, page)
        for phrase in new:
            self.assertIn(phrase, page)


class DemoThresholdFileTest(unittest.IsolatedAsyncioTestCase):
    """Demo mode keeps the limits in memory; the saved file is used only by the real monitor or with --config."""

    async def test_demo_mode_never_loads_or_saves_the_thresholds_file(self):
        with mock.patch("live_resource_monitor.app.load_config") as load, \
                mock.patch("live_resource_monitor.app.save_config") as save:
            app = MonitorApp(demo=True, port=0, config_path=_config_path_for(_parse_args(["--demo"])))
            self.assertIsNone(app._config_path)
            app._on_message({"type": "set_thresholds", "changes": {"cpu_total": {"warn": 70}}})
            app._on_message({"type": "reset_thresholds"})
            await asyncio.sleep(0.05)  # let the replay task finish
        load.assert_not_called()
        save.assert_not_called()

    async def test_the_real_monitor_saves_to_its_file(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch("live_resource_monitor.app.save_config") as save:
            path = os.path.join(folder, "thresholds.json")
            app = MonitorApp(cpu=FakeCpu(), gpu=FakeGpu(), net=FakeNet(), config_path=path, port=0)
            app._on_message({"type": "set_thresholds", "changes": {"cpu_total": {"warn": 70}}})
            await asyncio.sleep(0.05)
        save.assert_called_once()

    def test_the_config_path_rules(self):
        self.assertIsNone(_config_path_for(_parse_args(["--demo"])))
        self.assertEqual(_config_path_for(_parse_args([])), DEFAULT_CONFIG_PATH)
        self.assertEqual(_config_path_for(_parse_args(["--demo", "--config", "x.json"])), "x.json")
        self.assertEqual(_config_path_for(_parse_args(["--config", "x.json"])), "x.json")


class DemoServerTest(unittest.IsolatedAsyncioTestCase):
    """The demo app serves its page and /healthz on the loopback address; nothing else is needed."""

    async def _get(self, port: int, path: str) -> bytes:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode("ascii"))
        await writer.drain()
        data = await reader.read()
        writer.close()
        return data

    async def test_page_and_healthz_are_served(self):
        app = MonitorApp(demo=True, port=0, interval_ms=250)
        await app.start()
        try:
            health = await self._get(app.port, "/healthz")
            page = await self._get(app.port, "/")
        finally:
            await app.stop()
        self.assertIn(b"HTTP/1.1 200 OK", health)
        self.assertIn(b'"ok":true', health)
        self.assertIn(b"HTTP/1.1 200 OK", page)
        self.assertIn("DEMO DATA: not your PC".encode("utf-8"), page)


class DemoProcessTest(unittest.TestCase):
    """The demo as a real process: its startup line, its endpoints, and a clean stop on SIGTERM."""

    def test_startup_line_endpoints_and_clean_stop(self):
        saved_limits = _file_stamp(DEFAULT_CONFIG_PATH)
        proc, line = _start_demo()
        try:
            port = _port_of(line)
            self.assertGreater(port, 0, line)
            self.assertTrue(_get_json(port, "/healthz")["ok"])
            started = time.monotonic()
            if WINDOWS:  # asyncio has no SIGTERM handler on Windows: the demo is stopped with kill
                proc.kill()
            else:
                proc.send_signal(signal.SIGTERM)
            code = proc.wait(timeout=10)
            if not WINDOWS:
                self.assertEqual(code, 0)
                self.assertLess(time.monotonic() - started, 2.0)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.communicate()
        self.assertEqual(_file_stamp(DEFAULT_CONFIG_PATH), saved_limits)  # the saved limits were not touched

    def test_stop_from_the_page_ends_the_process_cleanly(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "thresholds.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(default_config(), handle)
            saved = _file_stamp(path)
            proc, line = _start_demo("--config", path)
            sock = stream = None
            try:
                port = _port_of(line)
                self.assertGreater(port, 0, line)
                sock, stream, status = _open_websocket(port)
                self.assertIn(b" 101 ", status)
                opcode, payload = _read_frame(stream)
                self.assertEqual(opcode, 0x1)
                self.assertIs(json.loads(payload)["can_stop"], True)  # the page is offered the Stop button
                status, _, answer = _request(port, "POST", "/stop",
                                             {"Origin": f"http://127.0.0.1:{port}", "Content-Length": "0"})
                self.assertEqual((status, answer), (202, b'{"ok":true}'))
                self.assertEqual(_close_code(stream), 1001)  # the open page is told the server is going away
                self.assertEqual(proc.wait(timeout=10), 0)
                self.assertIn("Stopped from the page.", proc.stdout.read())
                # Once the process has gone nothing accepts on the port. Some systems refuse at once, others let
                # the connect time out, so any OSError counts as closed.
                with self.assertRaises(OSError):
                    socket.create_connection(("127.0.0.1", port), timeout=2)
            finally:
                for handle in (stream, sock):
                    if handle is not None:
                        handle.close()
                if proc.poll() is None:
                    proc.kill()
                proc.communicate()
            self.assertEqual(_file_stamp(path), saved)  # the limits file was not rewritten

    def test_refused_stop_requests_leave_the_monitor_running(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "thresholds.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(default_config(), handle)
            saved = _file_stamp(path)
            proc, line = _start_demo("--config", path)
            try:
                port = _port_of(line)
                self.assertGreater(port, 0, line)
                origin = f"http://127.0.0.1:{port}"
                # label, method, headers, body, status, Allow header (None: not checked)
                refused = [
                    ("POST with no Origin", "POST", {"Content-Length": "0"}, None, 403, None),
                    ("POST from a foreign Origin", "POST", {"Origin": "http://evil.example", "Content-Length": "0"},
                     None, 403, None),
                    ("POST with a body", "POST", {"Origin": origin}, b"x=1", 400, None),
                    ("GET /stop", "GET", {"Origin": origin}, None, 405, "POST"),
                ]
                for label, method, headers, body, status, allow in refused:
                    with self.subTest(label):
                        got, got_headers, _ = _request(port, method, "/stop", headers, body)
                        self.assertEqual(got, status)
                        if allow is not None:
                            self.assertEqual(got_headers.get("Allow"), allow)
                        self.assertIsNone(proc.poll())  # the monitor is still running
                        self.assertTrue(_get_json(port, "/healthz")["ok"])
                got, _, answer = _request(port, "POST", "/stop", {"Origin": origin, "Content-Length": "0"})
                self.assertEqual((got, answer), (202, b'{"ok":true}'))
                self.assertEqual(proc.wait(timeout=10), 0)
                self.assertIn("Stopped from the page.", proc.stdout.read())
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.communicate()
            self.assertEqual(_file_stamp(path), saved)  # the limits file was not rewritten

    def test_all_interfaces_without_demo_exits_with_code_2(self):
        proc = subprocess.run([sys.executable, "-m", "live_resource_monitor", "--bind", "0.0.0.0", "--no-browser"],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("only allowed with --demo", proc.stderr)


class SigtermTest(unittest.TestCase):
    """SIGTERM ends the run through the same stop path as Ctrl+C, where the platform supports it."""

    def test_the_handler_is_installed_only_where_the_loop_supports_it(self):
        async def run():
            loop = asyncio.get_running_loop()
            handled = _stop_on_sigterm(loop, asyncio.Event())
            if handled:
                loop.remove_signal_handler(signal.SIGTERM)
            return handled

        self.assertEqual(asyncio.run(run()), not WINDOWS)


if __name__ == "__main__":
    unittest.main()
