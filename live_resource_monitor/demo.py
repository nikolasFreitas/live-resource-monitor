"""Made-up data for demo mode: python -m live_resource_monitor --demo.

DemoCpuCollector, DemoGpuCollector and DemoNetworkCollector have the public methods of the real collectors
(cpu.py, gpu.py, netmon.py) and the same output shape: the same keys, the same nesting and the same value types,
with null only where the real collector can return null. They read nothing and send nothing: no sockets, no
ctypes, no files, no subprocesses and no threads. This module does not import cpu, gpu or netmon.

The values follow a scenario that repeats every CYCLE_S seconds. Most of the time everything stays inside the
default limits. A few short episodes cross them: a ping spike to the internet, a GPU load dip while the GPU is
busy, a GPU temperature rise and a packet-loss burst. Noise is a hash of the seed, so the same seed and the same
clock always give the same values. Standard library only.

The pings follow the real collector. Ping k is sent at k * PING_SLOT_S and completes one slot later. Its outcome,
lost or its round-trip time, depends only on k, so it never changes. Each sample reports the pings completed since
the previous sample (sent, lost, rtt_ms), and the 30 s window figures come from the same outcomes.
"""

import hashlib
import itertools
import math
import statistics
import time

from live_resource_monitor.addresses import validate_game_server

SEED = 1
CYCLE_S = 120.0  # the scenario repeats every 120 s
PING_SLOT_S = 0.25  # one ping every 0.25 s, as the real collector pings
PING_WINDOW = 120  # 30 s of pings, as the real collector keeps
LOSS_BURST_S = (73.0, 76.0)  # pings to the internet sent in this part of the cycle may be lost
LOSS_CHANCE = 0.7  # the chance that such a ping is lost
ROUTER_IP = "192.0.2.1"  # a documentation address
CLOUDFLARE_IP = "1.1.1.1"  # the same targets as netmon.py
GOOGLE_IP = "8.8.8.8"
CPU_LOGICAL = 8
RAM_TOTAL_GB = 16.0
VRAM_TOTAL_MB = 8192
POWER_LIMIT_W = 130.0
HOT_C = 86  # from this temperature the demo GPU reports a software thermal limit
_SW_THERMAL_BIT = 0x20  # sw_thermal in the clocks-throttle mask
_SLOTS_PER_CYCLE = round(CYCLE_S / PING_SLOT_S)


def _closed(points: tuple) -> tuple:
    """A scenario path from (phase, value) points that start at phase 0. It wraps back to the first value."""
    return points + ((CYCLE_S, points[0][1]),)


# The episodes. Phases are seconds into the cycle, and values change linearly between the points.
_PING_SPIKE = _closed(((0.0, 0.0), (8.0, 0.0), (9.0, 1.0), (11.5, 1.0), (12.5, 0.0)))  # 0 to 1 of the spike
_GPU_UTIL = _closed(((0.0, 86.0), (29.0, 86.0), (30.0, 9.0), (33.0, 9.0), (33.8, 88.0)))  # percent
_GPU_TEMP = _closed(((0.0, 72.0), (76.0, 74.0), (80.0, 80.0), (84.0, 85.0), (88.0, 89.0), (92.0, 89.0),
                     (96.0, 78.0), (104.0, 74.0), (114.0, 73.0)))  # degrees C

# Ping model per target: (base ms, noise ms, spike ms at the full episode, lost in the packet-loss burst)
_ROUTER = (3.0, 1.2, 0.0, False)
_CLOUDFLARE = (21.0, 2.0, 100.0, True)
_GOOGLE = (23.0, 2.0, 98.0, True)
_GAME = (38.0, 2.0, 0.0, False)


def _path(phase: float, path: tuple) -> float:
    for (x0, y0), (x1, y1) in itertools.pairwise(path):
        if x0 <= phase < x1:
            return y0 + (y1 - y0) * (phase - x0) / (x1 - x0)
    return path[-1][1]  # not reached: phase is always in [0, CYCLE_S)


def _wave(phase: float, offset: float = 0.0) -> float:
    return math.sin(2 * math.pi * phase / CYCLE_S + offset)


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


def _loss_pct(lost: int, n: int):
    return None if n == 0 else round(lost * 100.0 / n, 1)


def _window_stats(values: list) -> dict:
    """The window figures of netmon's collector for a list of RTTs (float, or None for a lost ping)."""
    n = len(values)
    ok = [value for value in values if value is not None]
    lost = n - len(ok)
    last = values[-1] if values else None
    if not ok:
        return {"n": n, "last_ms": last, "avg_ms": None, "median_ms": None, "max_ms": None, "p95_ms": None,
                "jitter_ms": None, "loss_pct": _loss_pct(lost, n), "spikes": 0}
    k = len(ok)
    ordered = sorted(ok)
    median = statistics.median(ok)
    rank = (95 * k + 99) // 100  # ceil(0.95 * k) in integer arithmetic
    diffs = [abs(b - a) for a, b in itertools.pairwise(ok)]
    threshold = max(2 * median, median + 25)
    return {
        "n": n,
        "last_ms": last,
        "avg_ms": round(sum(ok) / k, 1),
        "median_ms": round(median, 1),
        "max_ms": round(ordered[-1], 1),
        "p95_ms": ordered[rank - 1],
        "jitter_ms": round(sum(diffs) / len(diffs), 1) if diffs else None,
        "loss_pct": _loss_pct(lost, n),
        "spikes": sum(1 for value in ok if value > threshold),
    }


class _Timeline:
    """Where the scenario is: the seconds since construction, read from the injected clock, and the seeded noise."""

    def __init__(self, seed: int, clock) -> None:
        self._seed = int(seed)
        self._clock = clock
        self._origin = clock()

    def elapsed(self) -> float:
        return self._clock() - self._origin

    def phase(self) -> float:
        return self.elapsed() % CYCLE_S

    def noise(self, channel: str, index: int) -> float:
        """A value in [-1, 1) that depends only on the seed, the channel and the index."""
        digest = hashlib.blake2b(f"{self._seed}|{channel}|{index}".encode("ascii"), digest_size=8).digest()
        return int.from_bytes(digest, "big") / 2 ** 63 - 1.0


class DemoCpuCollector:
    """Made-up CPU and RAM figures in the shape of cpu.CpuCollector."""

    def __init__(self, seed: int = SEED, clock=time.monotonic) -> None:
        self._time = _Timeline(seed, clock)

    def info(self) -> dict:
        return {"name": "Demo CPU", "logical": CPU_LOGICAL, "base_mhz": 3000}

    def sample(self) -> dict:
        phase = self._time.phase()
        step = int(phase * 2)  # a new value every half second
        total = _clamp(24.0 + 4.0 * _wave(phase) + 1.5 * self._time.noise("cpu.total", step), 0.0, 100.0)
        ram_used = 9.2 + 1.2 * _wave(phase, 1.5) + 0.1 * self._time.noise("cpu.ram", step)
        return {
            "total": round(total, 1),
            "cores": [round(_clamp(total + 6.0 * self._time.noise(f"cpu.core{i}", step), 0.0, 100.0), 1)
                      for i in range(CPU_LOGICAL)],
            "dpc_pct": round(_clamp(0.6 + 0.15 * _wave(phase, 1.0) + 0.05 * self._time.noise("cpu.dpc", step),
                                    0.0, 5.0), 2),
            "irq_pct": round(_clamp(0.3 + 0.05 * self._time.noise("cpu.irq", step), 0.0, 5.0), 2),
            "freq_mhz": round(2900.0 + 250.0 * _wave(phase, 2.0) + 30.0 * self._time.noise("cpu.freq", step)),
            "ram_used_gb": round(ram_used, 2),
            "ram_total_gb": RAM_TOTAL_GB,
            "ram_pct": round(ram_used * 100.0 / RAM_TOTAL_GB, 1),
        }

    def close(self) -> None:
        """Nothing to close."""


class DemoGpuCollector:
    """Made-up GPU figures in the shape of gpu.GpuCollector. The demo GPU is always available."""

    available = True

    def __init__(self, seed: int = SEED, clock=time.monotonic) -> None:
        self._time = _Timeline(seed, clock)

    def info(self) -> dict:
        return {"name": "Demo GPU", "driver": "demo"}

    def sample(self) -> dict:
        phase = self._time.phase()
        step = int(phase * 2)
        util = round(_clamp(_path(phase, _GPU_UTIL) + 2.0 * self._time.noise("gpu.util", step), 0.0, 100.0))
        temp_c = round(_path(phase, _GPU_TEMP) + 0.5 * self._time.noise("gpu.temp", step))
        hot = temp_c >= HOT_C
        return {
            "util_pct": util,
            "mem_util_pct": round(_clamp(30.0 + 0.3 * util + 3.0 * self._time.noise("gpu.mem", step), 0.0, 100.0)),
            "vram_used_mb": round(5200.0 + 300.0 * _wave(phase) + 60.0 * self._time.noise("gpu.vram", step)),
            "vram_total_mb": VRAM_TOTAL_MB,
            "temp_c": temp_c,
            "power_w": round(_clamp(60.0 + 0.6 * util + 5.0 * self._time.noise("gpu.power", step), 0.0, 400.0), 1),
            "power_limit_w": POWER_LIMIT_W,
            "clock_mhz": round(1400.0 + 6.0 * util + 20.0 * self._time.noise("gpu.clock", step)),
            "mem_clock_mhz": 6800,
            "pstate": 2,
            "throttle_raw": _SW_THERMAL_BIT if hot else 0,
            "throttle": ["sw_thermal"] if hot else [],
        }

    def close(self) -> None:
        """Nothing to close."""


class DemoNetworkCollector:
    """Made-up network figures in the shape of netmon.NetworkCollector. It sends no ping and runs no thread.

    Ping k is sent at k * PING_SLOT_S and completes one slot later, at (k + 1) * PING_SLOT_S. Its outcome depends
    only on k. A sample reports the pings completed since the previous sample: sent, lost, and rtt_ms (the worst
    answered one). The window figures cover the newest PING_WINDOW pings completed so far, from the same outcomes.
    """

    def __init__(self, game_server=None, seed: int = SEED, clock=time.monotonic) -> None:
        self._time = _Timeline(seed, clock)
        self._game_ip = None if game_server is None else validate_game_server(game_server)
        self._completed = 0  # the pings completed as of the previous sample()

    def start(self) -> None:
        """Nothing to start."""

    def close(self) -> None:
        """Nothing to close."""

    def info(self) -> dict:
        return {
            "adapter": "Demo Wi-Fi adapter",
            "gateway": ROUTER_IP,
            "link_mbps": 866.7,
            "targets": {"router": ROUTER_IP, "cloudflare": CLOUDFLARE_IP, "google": GOOGLE_IP,
                        "game": self._game_ip},
        }

    def set_game_server(self, ip) -> None:
        """Set or clear (None) the made-up game server. Invalid input raises ValueError and changes nothing."""
        self._game_ip = None if ip is None else validate_game_server(ip)

    def sample(self) -> dict:
        elapsed = self._time.elapsed()
        done = max(math.floor(elapsed / PING_SLOT_S), self._completed)  # the pings completed by now
        since, self._completed = self._completed, done
        phase = elapsed % CYCLE_S
        step = int(phase * 2)
        targets = {
            "router": self._target(ROUTER_IP, "router", done, since, _ROUTER),
            "cloudflare": self._target(CLOUDFLARE_IP, "cloudflare", done, since, _CLOUDFLARE),
            "google": self._target(GOOGLE_IP, "google", done, since, _GOOGLE),
            "game": None if self._game_ip is None else self._target(self._game_ip, "game", done, since, _GAME),
        }
        wifi = {
            "signal_pct": round(_clamp(78.0 + 2.0 * _wave(phase, 2.0) + self._time.noise("net.signal", step),
                                       0.0, 100.0)),
            "rssi_dbm": round(-56.0 + 2.0 * _wave(phase, 2.0) + self._time.noise("net.rssi", step)),
            "rx_mbps": round(430.0 + 30.0 * _wave(phase) + 10.0 * self._time.noise("net.rx", step), 1),
            "tx_mbps": round(260.0 + 20.0 * _wave(phase) + 10.0 * self._time.noise("net.tx", step), 1),
            "channel": 36,
        }
        return {
            "targets": targets,
            "down_mbps": round(max(0.0, 15.0 + 4.0 * _wave(phase) + 1.5 * self._time.noise("net.down", step)), 3),
            "up_mbps": round(max(0.0, 1.5 + 0.4 * _wave(phase, 1.0) + 0.2 * self._time.noise("net.up", step)), 3),
            "in_errors": 0,
            "in_discards": 0,
            "out_errors": 0,
            "out_discards": 0,
            "tcp_retrans_per_s": round(max(0.0, 0.8 + 0.4 * self._time.noise("net.tcp", step)), 2),
            "udp_in_errors_per_s": round(max(0.0, 0.1 + 0.05 * self._time.noise("net.udp", step)), 2),
            "wifi": wifi,
        }

    def _target(self, ip: str, name: str, done: int, since: int, spec: tuple) -> dict:
        """One ping target in the shape of netmon's target dict. sent, lost and rtt_ms cover the pings completed
        since the previous sample; the window figures cover the newest PING_WINDOW pings completed so far."""
        window = [self._outcome(name, slot, spec) for slot in range(max(0, done - PING_WINDOW), done)]
        recent = [self._outcome(name, slot, spec) for slot in range(since, done)]
        answered = [value for value in recent if value is not None]
        return {
            "ip": ip,
            "rtt_ms": max(answered) if answered else None,
            "sent": len(recent),
            "lost": len(recent) - len(answered),
            **_window_stats(window),
        }

    def _outcome(self, name: str, slot: int, spec: tuple):
        """The outcome of the ping with this slot number: None if it is lost, else its round-trip time in ms."""
        base, noise_ms, spike_ms, on_internet = spec
        index = slot % _SLOTS_PER_CYCLE
        sent_phase = (slot * PING_SLOT_S) % CYCLE_S
        if on_internet and LOSS_BURST_S[0] <= sent_phase < LOSS_BURST_S[1]:
            # both internet targets share this outcome: the burst is on the way to the internet, not to one server
            if (self._time.noise("lost.internet", index) + 1.0) / 2.0 < LOSS_CHANCE:
                return None
        value = base + noise_ms * self._time.noise(f"ping.{name}", index) + spike_ms * _path(sent_phase, _PING_SPIKE)
        return float(round(max(1.0, value)))
