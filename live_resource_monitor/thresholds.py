"""Warning and critical limits for the Live Resource Monitor: settings, validation, storage and events.

Standard library only. Everything except load_config and save_config is pure. The engine never reads
the clock: every time it uses is a t_ms taken from a sample. The defaults are constants copied from
the approved limits, which this code never reads at run time.
"""

import collections
import copy
import json
import math
import os
import statistics
import tempfile
from typing import Any

VERSION = 1
MAX_FILE_BYTES = 64 * 1024
MERGE_MS = 3000  # an event closes only after its value has stayed cleared this long
GAP_RESET_MS = 10000  # a longer gap between feeds closes every open event
BACKWARD_RESET_MS = 5000  # time going back by more than this closes every open event
NULL_BREAK_MS = 2000  # a null value lasting longer than this breaks a pending for_s run
NULL_CLOSE_MS = 10000  # an open event closes after this long without a value
BUSY_WINDOW_MS = 5000  # how far back the GPU busy test looks
BUSY_MIN_VALUES = 4
BUSY_MEDIAN = 50
PEAK_PUSH_MS = 1000  # an open event sends a grown peak at most this often (event time)
MIN_JUDGED_PINGS = 20  # pings a target needs in its window before its jitter or loss is used
WARN = "warn"
CRIT = "crit"

# id, label, unit, direction, min, max, enabled, warn, crit, for_s, clear_margin
_SPEC = (
    ("ping_router", "Ping to router", "ms", "above", 0, 1000, True, 20, 50, 0, 5),
    ("ping_internet", "Ping to internet (1.1.1.1 and 8.8.8.8)", "ms", "above", 0, 1000, True, 40, 80, 0, 5),
    ("ping_game", "Ping to game server", "ms", "above", 0, 1000, True, 100, 150, 0, 10),
    ("jitter_internet", "Jitter (internet)", "ms", "above", 0, 500, True, 20, 30, 10, 3),
    ("loss_internet", "Packet loss (internet)", "%", "above", 0, 100, True, 1.5, 5, 0, 0.5),
    ("loss_game", "Packet loss (game server)", "%", "above", 0, 100, True, 1.5, 5, 0, 0.5),
    ("wifi_signal", "Wi-Fi signal quality", "%", "below", 0, 100, True, 66, 50, 10, 3),
    ("gpu_temp", "GPU temperature", "C", "above", 30, 110, True, 83, 87, 10, 3),
    ("vram_pct", "VRAM in use", "%", "above", 0, 100, True, 93, 97, 10, 3),
    ("gpu_drop", "GPU load drop", "%", "drop", 0, 100, True, 25, None, 0, 10),
    ("cpu_total", "CPU busy (all threads)", "%", "above", 0, 100, True, 80, 90, 10, 5),
    ("ram_pct", "RAM in use", "%", "above", 0, 100, True, 92, 96, 30, 3),
    ("dpc_pct", "DPC time", "%", "above", 0, 100, True, 2, 5, 10, 0.5),
    ("up_mbps", "Upload", "Mbps", "above", 0, 10000, False, 20, None, 10, 5),
    ("down_mbps", "Download", "Mbps", "above", 0, 10000, False, 100, None, 10, 10),
)

# id -> {"label", "unit", "direction", "min", "max"}, in the approved file's order
METRICS: dict[str, dict[str, Any]] = {}
_DEFAULT_LIMITS = {}  # id -> {"enabled", "warn", "crit", "for_s", "clear_margin"}
for _row in _SPEC:
    _mid, _label, _unit, _direction, _lo, _hi, _enabled, _warn, _crit, _for_s, _margin = _row
    METRICS[_mid] = {"label": _label, "unit": _unit, "direction": _direction, "min": _lo, "max": _hi}
    _DEFAULT_LIMITS[_mid] = {
        "enabled": _enabled, "warn": _warn, "crit": _crit, "for_s": _for_s, "clear_margin": _margin,
    }
del _row, _mid, _label, _unit, _direction, _lo, _hi, _enabled, _warn, _crit, _for_s, _margin

_LIMIT_KEYS = ("enabled", "warn", "crit", "for_s", "clear_margin")


# ------------------------------------------------------------------ settings


def default_config() -> dict:
    """The built-in settings: {"version": 1, "metrics": {id: {enabled, warn, crit, for_s, clear_margin}}}."""
    return {"version": VERSION, "metrics": copy.deepcopy(_DEFAULT_LIMITS)}


def _number(value):
    """The value as a float if it is a finite number (bool excluded), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _check_setting(mid: str, key: str, value) -> None:
    meta = METRICS[mid]
    if key not in _LIMIT_KEYS:
        raise ValueError(f"{mid}: unknown setting {key!r}")
    if key == "enabled":
        if not isinstance(value, bool):
            raise ValueError(f"{mid}: enabled must be true or false")
        return
    if key == "crit" and value is None:
        return
    if _number(value) is None:
        need = "a number or null" if key == "crit" else "a number"
        raise ValueError(f"{mid}: {key} must be {need}")
    if key in ("warn", "crit"):
        if not meta["min"] <= value <= meta["max"]:
            raise ValueError(f"{mid}: {key} must be from {meta['min']} to {meta['max']} {meta['unit']}")
    elif key == "for_s":
        if not 0 <= value <= 60:
            raise ValueError(f"{mid}: for_s must be from 0 to 60 seconds")
    else:  # clear_margin
        span = meta["max"] - meta["min"]
        if not 0 <= value <= span:
            raise ValueError(f"{mid}: clear_margin must be from 0 to {span} {meta['unit']}")


def _check_order(mid: str, merged: dict) -> None:
    direction = METRICS[mid]["direction"]
    warn, crit = merged["warn"], merged["crit"]
    if direction == "drop":
        if crit is not None:
            raise ValueError(f"{mid}: a drop limit has no critical value, so crit must be null")
    elif crit is not None:
        if direction == "above" and not crit > warn:
            raise ValueError(f"{mid}: for an above limit crit must be greater than warn, or null")
        if direction == "below" and not crit < warn:
            raise ValueError(f"{mid}: for a below limit crit must be less than warn, or null")


def apply_changes(config: dict, changes: object) -> dict:
    """A new config with the changes applied; the input is not changed.

    changes is {id: {key: value}} with any subset of metrics and keys; anything that is not a dict of
    that shape raises ValueError. Everything is checked first: one bad change raises ValueError (naming
    the metric and the rule) and nothing is applied.
    """
    if not isinstance(changes, dict):
        raise ValueError("changes must be an object of metric id to settings")
    result = copy.deepcopy(config)
    metrics = result["metrics"]
    for mid, fields in changes.items():
        if mid not in METRICS:
            raise ValueError(f"unknown metric {mid!r}")
        if not isinstance(fields, dict):
            raise ValueError(f"{mid}: settings must be an object")
        for key, value in fields.items():
            _check_setting(mid, key, value)
        current = metrics[mid] if mid in metrics else _DEFAULT_LIMITS[mid]
        merged = {**current, **fields}
        _check_order(mid, merged)
        metrics[mid] = merged
    return result


def _reject_constant(name):
    raise ValueError(f"invalid JSON constant {name}")


def load_config(path) -> tuple:
    """(config, warning). A missing file gives the defaults with no warning. Anything unusable gives the
    defaults and a warning. A valid file is merged over the defaults metric by metric; an unknown or
    invalid metric entry keeps that metric's default and is named in the warning. Never raises, never writes.
    """
    name = os.fspath(path)
    defaults = default_config()
    try:
        with open(name, "rb") as handle:
            raw = handle.read(MAX_FILE_BYTES + 1)
    except FileNotFoundError:
        return defaults, None
    except OSError as exc:
        return defaults, f"{name} cannot be read ({type(exc).__name__}); defaults used"
    if len(raw) > MAX_FILE_BYTES:
        return defaults, f"{name} is larger than 64 KiB; defaults used"
    try:
        data = json.loads(raw.decode("utf-8-sig"), parse_constant=_reject_constant)
    except Exception:
        return defaults, f"{name} is not valid JSON; defaults used"
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != VERSION:
        return defaults, f"{name} is not a version {VERSION} thresholds file; defaults used"
    metrics = data.get("metrics")
    if not isinstance(metrics, dict):
        return defaults, f"{name} has no metrics object; defaults used"
    config = defaults
    problems = []
    for mid, entry in metrics.items():
        if mid not in METRICS:
            problems.append(f"unknown metric {mid!r} ignored")
            continue
        try:
            config = apply_changes(config, {mid: entry})
        except ValueError as exc:
            problems.append(f"{exc}; default kept")
    warning = f"{name}: " + "; ".join(problems) if problems else None
    return config, warning


def save_config(path, config: dict) -> None:
    """Write the config atomically: a temp file in the same folder, then os.replace. Raises OSError on failure.

    No fsync: a disk flush can stall the event loop for a long time on a busy disk.
    """
    name = os.fspath(path)
    text = json.dumps(config, indent=2, allow_nan=False) + "\n"
    folder = os.path.dirname(os.path.abspath(name))
    fd, temp = tempfile.mkstemp(prefix=".thresholds-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(temp, name)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


# ------------------------------------------------------------------ sample values


def _dict_of(value) -> dict:
    return value if isinstance(value, dict) else {}


def _judged(target: dict) -> bool:
    n = _number(target.get("n"))
    return n is not None and n >= MIN_JUDGED_PINGS


def _lowest(values):
    present = [value for value in values if value is not None]
    return min(present) if present else None


def metric_values(sample: dict) -> dict:
    """{id: float or None} for every metric in METRICS. Any section may be None; null is never 0."""
    sample = _dict_of(sample)
    net = _dict_of(sample.get("net"))
    targets = _dict_of(net.get("targets"))
    router = _dict_of(targets.get("router"))
    cloudflare = _dict_of(targets.get("cloudflare"))
    google = _dict_of(targets.get("google"))
    game = _dict_of(targets.get("game"))
    gpu = _dict_of(sample.get("gpu"))
    cpu = _dict_of(sample.get("cpu"))
    wifi = _dict_of(net.get("wifi"))
    anchors = [target for target in (cloudflare, google) if _judged(target)]

    vram_total = _number(gpu.get("vram_total_mb"))
    vram_used = _number(gpu.get("vram_used_mb"))
    vram = None
    if vram_total is not None and vram_used is not None and vram_total > 0:
        vram = vram_used / vram_total * 100.0

    game_loss = _number(game.get("loss_pct")) if _judged(game) else None
    if game_loss is not None and game_loss >= 100:
        game_loss = None  # the server does not answer ping: no loss figure to judge

    return {
        "ping_router": _number(router.get("rtt_ms")),
        "ping_internet": _lowest([_number(t.get("rtt_ms")) for t in (cloudflare, google)]),
        "ping_game": _number(game.get("rtt_ms")),
        "jitter_internet": _lowest([_number(t.get("jitter_ms")) for t in anchors]),
        "loss_internet": _lowest([_number(t.get("loss_pct")) for t in anchors]),
        "loss_game": game_loss,
        "wifi_signal": _number(wifi.get("signal_pct")),
        "gpu_temp": _number(gpu.get("temp_c")),
        "vram_pct": vram,
        "gpu_drop": _number(gpu.get("util_pct")),
        "cpu_total": _number(cpu.get("total")),
        "ram_pct": _number(cpu.get("ram_pct")),
        "dpc_pct": _number(cpu.get("dpc_pct")),
        "up_mbps": _number(net.get("up_mbps")),
        "down_mbps": _number(net.get("down_mbps")),
    }


# ------------------------------------------------------------------ engine


def _worse(direction: str, value: float, peak: float) -> bool:
    return value > peak if direction == "above" else value < peak


def _gpu_busy(window) -> bool:
    """The GPU was busy just before: at least BUSY_MIN_VALUES values in the window, median >= BUSY_MEDIAN."""
    values = [value for _, value in window]
    return len(values) >= BUSY_MIN_VALUES and statistics.median(values) >= BUSY_MEDIAN


def _start_key(event: dict):
    return event["start"], event["id"]


class _Track:
    """Per-metric state. The engine's rules say what each field means."""

    __slots__ = ("event", "run_start", "run_level", "run_peak", "run_peak_t", "last_past",
                 "clear_since", "last_value_t", "window", "pushed_t", "peak_dirty")

    def __init__(self) -> None:
        self.event: dict[str, Any] | None = None  # the open event dict, or None
        self.run_start = None  # first past-limit time of the pending for_s run
        self.run_level = None
        self.run_peak = None
        self.run_peak_t = None
        self.last_past = None  # last time the value was past the limit
        self.clear_since = None  # since when the value has been cleared while an event is open
        self.last_value_t = None  # last time a non-null value arrived
        # (t, value) of recent non-null values (gpu_drop busy test)
        self.window: collections.deque[tuple[int, float]] = collections.deque()
        self.pushed_t: int | None = None  # event time of the last copy of the open event sent to the page
        self.peak_dirty = False  # the open event's peak grew since that copy


class ThresholdEngine:
    """Turns time-ordered samples into limit events. One engine per config; feed() on every sample.

    Event: {"id", "metric", "label", "unit", "direction", "level": "warn"|"crit", "limit", "start",
    "end": ms or None while open, "peak", "peak_t"}.
    """

    def __init__(self, config: dict, ttl_s: float = 3600.0, max_events: int = 1000) -> None:
        if not ttl_s > 0:  # also rejects NaN
            raise ValueError("ttl_s must be positive")
        if isinstance(max_events, bool) or not isinstance(max_events, int) or max_events < 1:
            raise ValueError("max_events must be a positive int")
        self._ttl_ms = float(ttl_s) * 1000.0
        self._max_events = max_events
        self._limits = {mid: dict(config["metrics"][mid]) for mid in METRICS}
        self._tracks = {mid: _Track() for mid in METRICS}
        self._events: list[dict[str, Any]] = []
        self._next_id = 1
        self._last_t: int | None = None
        self._pruned_at: int | None = None

    def feed(self, t_ms: int, values: dict) -> list:
        """Apply one sample. Returns copies of the events this call opened, escalated or closed, and of
        open events whose peak grew (at most once per PEAK_PUSH_MS of event time per event)."""
        t = int(t_ms)
        changed: dict[int, dict[str, Any]] = {}
        if self._last_t is not None:
            step = t - self._last_t
            if step < -BACKWARD_RESET_MS or step > GAP_RESET_MS:
                self._close_all(changed)
                self._forget()
            elif step < 0:
                t = self._last_t  # a small step back is ignored: this sample is taken at the last time
        self._last_t = t
        values = values or {}
        for mid in METRICS:
            limit = self._limits[mid]
            if limit["enabled"]:
                self._step(mid, limit, self._tracks[mid], t, _number(values.get(mid)), changed)
        for track in self._tracks.values():  # open events whose peak grew, at most once per PEAK_PUSH_MS
            event = track.event
            if event is None:
                continue
            if event["id"] in changed:
                track.pushed_t, track.peak_dirty = t, False
            elif track.peak_dirty and track.pushed_t is not None and t - track.pushed_t >= PEAK_PUSH_MS:
                changed[event["id"]] = event
                track.pushed_t, track.peak_dirty = t, False
        if changed or self._pruned_at is None or abs(t - self._pruned_at) >= 1000:
            self._prune(t)
        return [dict(event) for event in changed.values()]

    def events(self) -> list:
        """Copies of all events kept, oldest start first."""
        return [dict(event) for event in sorted(self._kept(), key=_start_key)]

    def recent(self, since_ms: int) -> list:
        """Copies of the events still open, or whose end is at or after since_ms; oldest start first."""
        return [dict(event) for event in sorted(self._kept(), key=_start_key)
                if event["end"] is None or event["end"] >= since_ms]

    def _kept(self) -> list:
        """Events not older than the TTL (by end, from the newest time). Pruning removes them for good."""
        if self._last_t is None:
            return list(self._events)
        now = self._last_t
        return [event for event in self._events
                if event["end"] is None or abs(now - event["end"]) <= self._ttl_ms]

    # -- one metric, one sample ------------------------------------------------

    def _step(self, mid, limit, track, t, v, changed) -> None:
        if v is None:
            if track.last_value_t is not None:
                gap = t - track.last_value_t
                if gap > NULL_BREAK_MS:
                    track.run_start = None
                if gap > NULL_CLOSE_MS and track.event is not None:
                    self._close(track, changed)
            return
        track.last_value_t = t
        direction = METRICS[mid]["direction"]
        warn, crit, margin = limit["warn"], limit["crit"], limit["clear_margin"]
        if direction == "drop":
            window = track.window
            while window and window[0][0] < t - BUSY_WINDOW_MS:
                window.popleft()
            level = WARN if v < warn else None
            cleared = v >= warn + margin
        elif direction == "above":
            if crit is not None and v >= crit:
                level = CRIT
            elif v >= warn:
                level = WARN
            else:
                level = None
            cleared = v <= warn - margin
        else:  # below
            if crit is not None and v <= crit:
                level = CRIT
            elif v <= warn:
                level = WARN
            else:
                level = None
            cleared = v >= warn + margin

        if track.event is not None:
            self._update_open(mid, limit, track, t, v, level, cleared, changed)
        # The GPU busy test is applied only when a run starts. A pending run is not re-tested, so a
        # dip cannot break its own run by pulling the median down while it lasts.
        elif level is not None and (direction != "drop" or track.run_start is not None
                                    or _gpu_busy(track.window)):
            self._run(mid, limit, track, t, v, level, changed)
        else:
            track.run_start = None  # not past the limit, or the GPU was not busy: the run is broken
        if direction == "drop":
            track.window.append((t, v))

    def _update_open(self, mid, limit, track, t, v, level, cleared, changed) -> None:
        event = track.event
        if level is not None:
            track.last_past = t
            track.clear_since = None
            if level == CRIT and event["level"] != CRIT:
                event["level"] = CRIT
                event["limit"] = limit["crit"]
                changed[event["id"]] = event
            if _worse(METRICS[mid]["direction"], v, event["peak"]):
                event["peak"] = v
                event["peak_t"] = t
                track.peak_dirty = True
        elif cleared:
            if track.clear_since is None:
                track.clear_since = t
            if t - track.clear_since >= MERGE_MS:
                self._close(track, changed)
        else:
            track.clear_since = None  # inside the hysteresis band: the event stays open

    def _run(self, mid, limit, track, t, v, level, changed) -> None:
        track.last_past = t
        if track.run_start is None:
            track.run_start = t
            track.run_level = level
            track.run_peak = v
            track.run_peak_t = t
        else:
            if level == CRIT:
                track.run_level = CRIT
            if _worse(METRICS[mid]["direction"], v, track.run_peak):
                track.run_peak = v
                track.run_peak_t = t
        if t - track.run_start >= limit["for_s"] * 1000:
            self._open(mid, limit, track, changed)

    def _open(self, mid, limit, track, changed) -> None:
        meta = METRICS[mid]
        level = track.run_level
        event = {
            "id": self._next_id,
            "metric": mid,
            "label": meta["label"],
            "unit": meta["unit"],
            "direction": meta["direction"],
            "level": level,
            "limit": limit["crit"] if level == CRIT else limit["warn"],
            "start": track.run_start,
            "end": None,
            "peak": track.run_peak,
            "peak_t": track.run_peak_t,
        }
        self._next_id += 1
        self._events.append(event)
        track.event = event
        track.run_start = None
        track.run_level = None
        track.run_peak = None
        track.run_peak_t = None
        track.clear_since = None
        changed[event["id"]] = event

    def _close(self, track, changed) -> None:
        event = track.event
        event["end"] = track.last_past
        track.event = None
        track.clear_since = None
        track.peak_dirty = False  # the closing copy carries the final peak
        changed[event["id"]] = event

    # -- whole-engine rules ----------------------------------------------------

    def _close_all(self, changed) -> None:
        for track in self._tracks.values():
            if track.event is not None:
                self._close(track, changed)

    def _forget(self) -> None:
        for track in self._tracks.values():
            track.run_start = None
            track.run_level = None
            track.run_peak = None
            track.run_peak_t = None
            track.clear_since = None
            track.last_value_t = None
            track.window.clear()

    def _prune(self, now: int) -> None:
        """Drop closed events older than the TTL (by end), then the oldest closed ones above max_events."""
        self._pruned_at = now
        kept = self._kept()
        overflow = len(kept) - self._max_events
        if overflow > 0:
            closed = sorted((event for event in kept if event["end"] is not None), key=_start_key)
            doomed = {event["id"] for event in closed[:overflow]}
            kept = [event for event in kept if event["id"] not in doomed]
        self._events = kept
