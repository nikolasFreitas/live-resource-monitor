"""Live Resource Monitor: wires the collectors, the history and the diagnosis to the server.

    python -m live_resource_monitor [--port 8765] [--interval-ms 500] [--game-server IP] [--no-browser]
                                    [--config PATH] [--demo] [--bind 127.0.0.1]
"""

import argparse
import asyncio
import ctypes
import json
import logging
import math
import os
import signal
import sys
import time
import webbrowser
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, cast

from live_resource_monitor.addresses import validate_game_server
from live_resource_monitor.demo import DemoCpuCollector, DemoGpuCollector, DemoNetworkCollector
from live_resource_monitor.diagnosis import BAD, INFO, OK, WARN, diagnose
from live_resource_monitor.server import HOST, LISTEN_ADDRESSES, MonitorServer
from live_resource_monitor.store import TtlStore
from live_resource_monitor.thresholds import (
    METRICS,
    ThresholdEngine,
    apply_changes,
    default_config,
    load_config,
    metric_values,
    save_config,
)

log = logging.getLogger("live_resource_monitor.app")

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
MIN_INTERVAL_MS = 250
MAX_INTERVAL_MS = 1000
DEFAULT_INTERVAL_MS = 500
HISTORY_MAX_ITEMS = 14500
RECENT_WINDOW_S = 30
DIAGNOSIS_EVERY_S = 1.0
GPU_WAIT_S = 0.03  # the longest a tick waits for a GPU read
GPU_STALE_S = 2.0  # an older GPU reading is never reused
GPU_STOP_WAIT_S = 1.0  # stop() waits this long for a GPU read in flight
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
_JSON: dict[str, Any] = {"separators": (",", ":"), "allow_nan": False}
LAG_WINDOW_MS = 30000  # the lag check counts events open, or ended, within this long
REPLAY_CHUNK = 500  # stored samples fed between two awaits during a replay
REPLAY_SLICE_S = 0.010  # ...or after this much work, whichever comes first
DEFAULT_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "thresholds.json"
)
_METRIC_IDS = tuple(METRICS)
_LEVEL_ORDER = {BAD: 0, WARN: 1, OK: 2, INFO: 3}
_LIMIT_AREA = {  # ping_router is "wifi" or "link" depending on the latest sample
    "wifi_signal": "wifi",
    "ping_internet": "internet",
    "jitter_internet": "internet",
    "loss_internet": "internet",
    "ping_game": "server",
    "loss_game": "server",
    "up_mbps": "bandwidth",
    "down_mbps": "bandwidth",
    "gpu_temp": "pc_gpu",
    "vram_pct": "pc_gpu",
    "gpu_drop": "pc_gpu",
    "cpu_total": "pc_cpu",
    "dpc_pct": "pc_cpu",
    "ram_pct": "pc_memory",
}


def _items_after(items: list, last):
    """The items after `last` (matched by identity), all items when last is None, None if last expired."""
    if last is None:
        return items
    for index in range(len(items) - 1, -1, -1):
        if items[index] is last:
            return items[index + 1:]
    return None


async def _feed_replay(engine, pending: list):
    """Feed pending (t_ms, values) items into engine, yielding between slices. Returns the last item fed."""
    count = len(pending)
    index = 0
    while index < count:
        stop = min(index + REPLAY_CHUNK, count)
        began = time.perf_counter()
        while index < stop:
            t_ms, values = pending[index]
            engine.feed(t_ms, dict(zip(_METRIC_IDS, values, strict=True)))
            index += 1
            if time.perf_counter() - began >= REPLAY_SLICE_S:
                break
        await asyncio.sleep(0)
    return pending[-1]


def _finite(value):
    """Copy of value with every non-finite float replaced by None (JSON has no NaN or Infinity)."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: _finite(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(item) for item in value]
    return value


def _check_interval(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"interval must be an integer from {MIN_INTERVAL_MS} to {MAX_INTERVAL_MS} ms")
    if not MIN_INTERVAL_MS <= value <= MAX_INTERVAL_MS:
        raise ValueError(f"interval must be an integer from {MIN_INTERVAL_MS} to {MAX_INTERVAL_MS} ms")
    return value


def _real_cpu():
    from live_resource_monitor.cpu import CpuCollector  # Windows only: imported when a real monitor needs it
    return CpuCollector()


def _real_gpu():
    from live_resource_monitor.gpu import GpuCollector  # Windows only: imported when a real monitor needs it
    return GpuCollector()


def _real_net(game_server):
    from live_resource_monitor.netmon import NetworkCollector  # Windows only: imported when a real monitor needs it
    return NetworkCollector(game_server=game_server)


class MonitorApp:
    """Samples every interval, keeps the history, broadcasts to the page and applies page settings.

    demo=True uses the made-up collectors. bind is HOST unless demo is set: 0.0.0.0 is for the demo in a container.
    stop_handler, () -> None, is called when the page asks the monitor to stop. It is used only on HOST (can_stop).
    """

    def __init__(
        self,
        port=8765,
        interval_ms=DEFAULT_INTERVAL_MS,
        game_server=None,
        ttl_s=3600.0,
        cpu=None,
        gpu=None,
        net=None,
        config_path=None,
        demo=False,
        bind=HOST,
        stop_handler=None,
    ) -> None:
        if bind not in LISTEN_ADDRESSES:
            raise ValueError(f"bind must be one of {', '.join(LISTEN_ADDRESSES)}")
        if bind != HOST and not demo:
            raise ValueError(f"binding to {bind} is only allowed with demo")
        self.demo = bool(demo)
        self._bind = bind
        self._stop_handler = stop_handler
        self._can_stop = stop_handler is not None and bind == HOST  # a container's 0.0.0.0 demo cannot be stopped
        self.port = int(port)  # becomes the actual port after start()
        self.interval_ms = _check_interval(interval_ms)
        self._interval_s = self.interval_ms / 1000.0
        self._ttl_s = float(ttl_s)
        self._game_server = None if game_server in (None, "") else validate_game_server(game_server)
        make_cpu: Callable[[], Any]
        make_gpu: Callable[[], Any]
        make_net: Callable[[Any], Any]
        if self.demo:
            make_cpu, make_gpu, make_net = DemoCpuCollector, DemoGpuCollector, DemoNetworkCollector
        else:
            make_cpu, make_gpu, make_net = _real_cpu, _real_gpu, _real_net
        self.cpu = make_cpu() if cpu is None else cpu
        self.gpu = make_gpu() if gpu is None else gpu
        if net is None:
            self.net = make_net(self._game_server)
        else:
            self.net = net
            if self._game_server is not None:
                net.set_game_server(self._game_server)
        self.history = TtlStore(ttl_s=ttl_s, max_items=HISTORY_MAX_ITEMS)
        self._recent = TtlStore(ttl_s=RECENT_WINDOW_S)
        self._server: MonitorServer | None = None
        self._sample_task: asyncio.Task[None] | None = None
        self._changed = asyncio.Event()
        self._diagnosis_json = "[]"
        self._diagnosis_due = 0.0
        self._logged: dict[str, type[BaseException]] = {}
        self._gpu_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lrm-gpu")
        self._gpu_future: asyncio.Future[Any] | None = None  # the GPU read in flight, if any
        # (reading, monotonic time it was read) of the last good read
        self._gpu_last: tuple[Any, float] | None = None
        self._started = False
        self._stopped = False
        if config_path is None:  # defaults only: nothing is ever written (tests)
            self._config_path = None
            self._config, self._config_warning = default_config(), None
        else:
            self._config_path = os.fspath(config_path)
            self._config, self._config_warning = load_config(self._config_path)
        if self._config_warning is not None:
            log.warning("thresholds: %s", self._config_warning)
        self._engine = ThresholdEngine(self._config, ttl_s=self._ttl_s)  # the live engine
        self._values = TtlStore(ttl_s=ttl_s, max_items=HISTORY_MAX_ITEMS)  # (t_ms, values) per sample
        self._replay_task: asyncio.Task[None] | None = None
        self._latest_t: int | None = None
        self._latest_wifi = False

    # -- lifecycle -------------------------------------------------------

    async def start(self) -> None:
        """Start the network collector, the server and the sample loop. OSError if the port is taken."""
        if self._stopped:
            raise RuntimeError("a stopped MonitorApp cannot be started again")
        if self._started:
            return
        self._started = True
        self._server = MonitorServer(
            static_dir=STATIC_DIR,
            hello=self._hello,
            history=self.history.items,
            on_message=self._on_message,
            health=self._health,
            port=self.port,
            extra=self._connect_extra,
            bind=self._bind,
            on_stop=self._stop_handler if self._can_stop else None,
        )
        try:
            self.net.start()
            await self._server.start()
        except BaseException:
            await self.stop()
            raise
        self.port = self._server.port
        self._sample_task = asyncio.create_task(self._sample_loop())

    async def stop(self) -> None:
        """Stop sampling, the server and the collectors. Safe to call twice."""
        if self._stopped:
            return
        self._stopped = True
        task, self._sample_task = self._sample_task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        replay, self._replay_task = self._replay_task, None
        if replay is not None:
            replay.cancel()
            await asyncio.gather(replay, return_exceptions=True)
        await asyncio.gather(self._stop_gpu(), self._stop_server())
        for collector in (self.net, self.cpu):
            try:
                collector.close()
            except Exception:
                log.exception("closing a collector failed")

    async def _stop_server(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            await server.stop()

    async def _stop_gpu(self) -> None:
        """Give a GPU read in flight GPU_STOP_WAIT_S to finish. The collector is closed only when idle."""
        future, self._gpu_future = self._gpu_future, None
        if future is not None and not future.done():
            await asyncio.wait({future}, timeout=GPU_STOP_WAIT_S)
        busy = future is not None and not future.done()
        self._gpu_pool.shutdown(wait=False, cancel_futures=True)
        if busy:
            log.warning("a GPU read is still running; the GPU collector is left open")
            return
        if future is not None and not future.cancelled():
            future.exception()  # a finished read's error is not used any more; mark it retrieved
        try:
            self.gpu.close()
        except Exception:
            log.exception("closing the GPU collector failed")

    # -- sampling --------------------------------------------------------

    async def _sample_loop(self) -> None:
        loop = asyncio.get_running_loop()
        next_at = loop.time()
        last_tick = next_at
        while True:
            last_tick = loop.time()
            try:
                await self._tick()
            except Exception as exc:
                self._log_once("tick", exc)
            next_at += self._interval_s
            now = loop.time()
            if now - next_at > self._interval_s:  # more than one interval late: restart from now
                next_at = now
            while True:
                delay = next_at - loop.time()
                if delay <= 0:
                    break
                try:
                    async with asyncio.timeout(delay):
                        await self._changed.wait()
                except TimeoutError:
                    break
                # An interval change woke us (it may also have happened during the tick):
                # reschedule from the last tick at the new rate.
                self._changed.clear()
                next_at = last_tick + self._interval_s

    async def _tick(self) -> None:
        sample = {
            "t": int(time.time() * 1000),
            "cpu": self._collect("cpu", self.cpu.sample),
            "gpu": await self._gpu_section(),
            "net": self._collect("net", self.net.sample),
        }
        try:
            text = json.dumps(sample, **_JSON)
        except (TypeError, ValueError) as exc:
            self._log_once("sample", exc)
            return
        self.history.append(text)
        self._recent.append(sample)
        events = self._feed_thresholds(sample)
        if self._server is not None:
            if events:  # the changed events go out before the sample that changed them
                self._server.broadcast(
                    '{"type":"events","reset":false,"events":' + json.dumps(events, **_JSON) + "}"
                )
            self._server.broadcast(
                '{"type":"sample","sample":' + text + ',"diagnosis":' + self._diagnosis() + "}"
            )

    def _collect(self, name: str, read):
        try:
            return _finite(read())
        except Exception as exc:
            self._log_once(name, exc)
            return None

    # -- GPU: read on a worker thread so a slow driver call never stalls the loop --------

    async def _gpu_section(self):
        try:
            return await self._gpu_reading()
        except Exception as exc:
            self._log_once("gpu", exc)
            return None

    async def _gpu_reading(self):
        """This tick's GPU section. A finished read is used at once; otherwise wait GPU_WAIT_S,
        then fall back to the last good reading if it is recent enough. Never two reads at once."""
        future = self._gpu_future
        if future is not None and future.done():
            return self._take_gpu()
        if future is None:
            future = self._gpu_future = asyncio.get_running_loop().run_in_executor(
                self._gpu_pool, self.gpu.sample
            )
        await asyncio.wait({future}, timeout=GPU_WAIT_S)
        if future.done():
            return self._take_gpu()
        return self._stale_gpu()

    def _take_gpu(self):
        future, self._gpu_future = self._gpu_future, None
        try:
            # Called only while the read is still set in self._gpu_future;
            # stop() clears it only after the sample loop has ended.
            reading = _finite(cast("asyncio.Future[Any]", future).result())
        except Exception as exc:
            # A failed read is null for this tick, never the older good reading.
            self._log_once("gpu", exc)
            return None
        self._gpu_last = (reading, time.monotonic())
        return reading

    def _stale_gpu(self):
        if self._gpu_last is None:
            return None
        reading, read_at = self._gpu_last
        return reading if time.monotonic() - read_at <= GPU_STALE_S else None

    # -- diagnosis and logging -----------------------------------------------

    def _diagnosis(self) -> str:
        """Serialised findings for the last 30 s, recomputed at most once per second."""
        now = time.monotonic()
        if now >= self._diagnosis_due:
            self._diagnosis_due = now + DIAGNOSIS_EVERY_S
            try:
                findings = self._with_limit_findings(diagnose(self._recent.items()))
                self._diagnosis_json = json.dumps(findings, **_JSON)
            except Exception as exc:
                self._log_once("diagnosis", exc)
                self._diagnosis_json = "[]"
        return self._diagnosis_json

    def _log_once(self, key: str, exc: BaseException) -> None:
        """Log an error once; again only when its type changes."""
        kind = type(exc)
        if self._logged.get(key) is not kind:
            self._logged[key] = kind
            log.warning("%s failed (%s): %s", key, kind.__name__, exc, exc_info=exc)

    # -- thresholds: feed, settings, replay ----------------------------------

    def _feed_thresholds(self, sample: dict) -> list:
        """Store the sample's limit values and feed the live engine. Returns the events it changed."""
        try:
            values = metric_values(sample)
            self._values.append((sample["t"], tuple(values[mid] for mid in _METRIC_IDS)))
            self._latest_t = sample["t"]
            net = sample.get("net")
            self._latest_wifi = isinstance(net, dict) and net.get("wifi") is not None
            return self._engine.feed(sample["t"], values)
        except Exception as exc:
            self._log_once("thresholds", exc)
            return []

    def _connect_extra(self) -> list:
        """Queued on connect right after the history: the events kept, as one reset."""
        return [{"type": "events", "reset": True, "events": self._engine.events()}]

    def _adopt_thresholds(self, config: dict):
        """Make config the live settings, save it, then replay the stored hour into a new engine.

        Returns the error reply for the sender when saving failed, else None.
        """
        self._config = config
        reply = None
        if self._config_path is not None:
            try:
                save_config(self._config_path, config)
            except Exception as exc:
                log.warning("saving the thresholds failed (%s): %s", type(exc).__name__, exc)
                reply = {"type": "error", "message": (
                    f"The thresholds could not be saved ({type(exc).__name__}). The new limits are in "
                    "use, but they will be lost when the monitor restarts."
                )}
        self._start_replay()
        return reply

    def _start_replay(self) -> None:
        if self._replay_task is not None:
            self._replay_task.cancel()  # a newer change replaces a replay that is still running
        self._replay_task = asyncio.get_running_loop().create_task(self._replay(self._config))

    async def _replay(self, config: dict) -> None:
        """Feed the stored samples into a new engine, catch up with arrivals, swap, tell every client."""
        try:
            engine = ThresholdEngine(config, ttl_s=self._ttl_s)
            last = None
            while True:
                pending = _items_after(self._values.items(), last)
                if pending is None:  # the last sample fed has expired from the store: start again
                    engine = ThresholdEngine(config, ttl_s=self._ttl_s)
                    last = None
                elif not pending:
                    break  # caught up; there is no await between this check and the swap below
                else:
                    last = await _feed_replay(engine, pending)
            self._engine = engine
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._log_once("replay", exc)
            return
        if self._server is not None:
            self._server.broadcast(json.dumps({"type": "thresholds", "config": config}, **_JSON))
            self._server.broadcast(json.dumps(
                {"type": "events", "reset": True, "events": engine.events()}, **_JSON
            ))

    # -- lag check: limit findings added to the diagnosis ----------------------

    def _with_limit_findings(self, findings: list) -> list:
        """The diagnosis with a finding per metric that crossed a limit. Any added: the ok finding goes."""
        try:
            extra = self._limit_findings()
        except Exception as exc:
            self._log_once("limits", exc)
            return findings
        if not extra:
            return findings
        merged = [finding for finding in findings if finding["level"] != OK] + extra
        merged.sort(key=lambda finding: _LEVEL_ORDER[finding["level"]])  # stable
        return merged

    def _limit_findings(self) -> list:
        """One finding per metric with an event open, or ended within the last 30 s."""
        if self._latest_t is None:
            return []
        by_metric: dict[str, list[dict[str, Any]]] = {}
        for event in self._engine.recent(self._latest_t - LAG_WINDOW_MS):
            by_metric.setdefault(event["metric"], []).append(event)
        return [self._limit_finding(mid, by_metric[mid]) for mid in METRICS if mid in by_metric]

    def _limit_finding(self, mid: str, events: list) -> dict:
        meta = METRICS[mid]
        crossed = [event for event in events if event["level"] == "crit"]
        worst = max if meta["direction"] == "above" else min
        peak = worst(event["peak"] for event in events)
        limit = (crossed or events)[-1]["limit"]  # events are oldest first
        latest = max(events, key=lambda event: (event["start"], event["id"]))
        when = time.strftime("%H:%M:%S", time.localtime(latest["start"] / 1000.0))
        count = len(events)
        detail = (f"Peak {peak:g} {meta['unit']} against a limit of {limit:g} {meta['unit']}. "
                  f"{count} event{'' if count == 1 else 's'} in the last 30 s, latest at {when}.")
        if mid == "gpu_drop":
            detail += " Menus, loading screens and Alt-Tab can also cause a drop."
        if mid == "ping_router":
            area = "wifi" if self._latest_wifi else "link"
        else:
            area = _LIMIT_AREA[mid]
        return {
            "level": BAD if crossed else WARN,
            "area": area,
            "title": f"Limit crossed: {meta['label']}",
            "detail": detail,
            "action": "",
        }

    # -- server callbacks -------------------------------------------------

    def _hello(self) -> dict:
        return _finite({
            "type": "hello",
            "demo": self.demo,
            "can_stop": self._can_stop,
            "interval_ms": self.interval_ms,
            "ttl_s": self._ttl_s,
            "cpu": self.cpu.info(),
            "gpu": self.gpu.info(),
            "net": self.net.info(),
            "thresholds": {
                "config": self._config,
                "defaults": default_config(),
                "metrics": METRICS,
                "warning": self._config_warning,
            },
        })

    def _health(self) -> dict:
        clients = self._server.client_count if self._server is not None else 0
        return {"ok": True, "samples": len(self.history), "clients": clients, "interval_ms": self.interval_ms}

    def _on_message(self, message: dict) -> None:
        kind = message.get("type")
        if kind == "set_interval":
            interval_ms = _check_interval(message.get("interval_ms"))
            self.interval_ms = interval_ms
            self._interval_s = interval_ms / 1000.0
            self._changed.set()
        elif kind == "set_game_server":
            ip = message.get("ip")
            if ip == "":
                ip = None
            if ip is not None and not isinstance(ip, str):
                raise ValueError("ip must be a string or null")
            game = None if ip is None else validate_game_server(ip)
            self.net.set_game_server(game)  # refuses bad input before changing anything
            self._game_server = game
        elif kind == "set_thresholds":
            config = apply_changes(self._config, message.get("changes"))  # ValueError: nothing changes
            return self._adopt_thresholds(config)
        elif kind == "reset_thresholds":
            return self._adopt_thresholds(default_config())
        else:
            raise ValueError("unknown message type")
        if self._server is not None:
            self._server.broadcast(json.dumps(
                {"type": "config", "interval_ms": self.interval_ms, "game_server": self._game_server},
                **_JSON,
            ))
        return None


# ------------------------------------------------------------------ command line


def _port_arg(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a port number: {text!r}") from None
    if not 0 <= value <= 65535:
        raise argparse.ArgumentTypeError(f"port must be 0 to 65535, got {value}")
    return value


def _interval_arg(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not an integer: {text!r}") from None
    try:
        return _check_interval(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _game_arg(text: str) -> str:
    try:
        return validate_game_server(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _config_arg(text: str) -> str:
    if not text:
        raise argparse.ArgumentTypeError("the thresholds file name must not be empty")
    return text


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="python -m live_resource_monitor",
        description="live-resource-monitor: live CPU, GPU and game network monitor. Listens on 127.0.0.1 only; "
                    "only --demo may use --bind 0.0.0.0 (for containers).",
    )
    parser.add_argument("--port", type=_port_arg, default=8765, help="port to listen on (default 8765)")
    parser.add_argument("--interval-ms", type=_interval_arg, default=DEFAULT_INTERVAL_MS,
                        help="sample interval in ms, 250 to 1000 (default 500)")
    parser.add_argument("--game-server", type=_game_arg, default=None, metavar="IP",
                        help="match server IPv4 address to ping")
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    parser.add_argument("--config", type=_config_arg, default=None, metavar="PATH",
                        help="thresholds file (default: thresholds.json in the project folder)")
    parser.add_argument("--demo", action="store_true",
                        help="show made-up data instead of this PC's, and send nothing (for trying the dashboard)")
    parser.add_argument("--bind", choices=LISTEN_ADDRESSES, default=HOST,
                        help="address to listen on: 127.0.0.1 (default), or 0.0.0.0 only together with --demo")
    args = parser.parse_args(argv)
    if args.bind != HOST and not args.demo:
        parser.error(f"--bind {args.bind} is only allowed with --demo")
    return args


def _lower_priority() -> None:
    """Run below normal priority so the monitor does not compete with a game. Best effort.

    Windows only: elsewhere ctypes has no WinDLL, and this does nothing.
    """
    try:
        from ctypes import wintypes  # Windows types, used only by the Windows call below

        kernel32 = ctypes.WinDLL(
            os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "kernel32.dll"),
            use_last_error=True,
        )
        get_current_process = kernel32.GetCurrentProcess
        get_current_process.argtypes = []
        get_current_process.restype = wintypes.HANDLE
        set_priority_class = kernel32.SetPriorityClass
        set_priority_class.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        set_priority_class.restype = wintypes.BOOL
        set_priority_class(get_current_process(), BELOW_NORMAL_PRIORITY_CLASS)
    except (ImportError, OSError, AttributeError):
        pass


def _config_path_for(args: argparse.Namespace):
    """The thresholds file: --config if given. Otherwise the project's file, except in demo mode, where the
    limits stay in memory and no file is read or written."""
    if args.config is not None:
        return args.config
    return None if args.demo else DEFAULT_CONFIG_PATH


def _stop_on_sigterm(loop, stop: asyncio.Event) -> bool:
    """Make SIGTERM (what docker stop sends) end the run the way Ctrl+C does. Returns False where the event loop
    cannot take signal handlers (Windows); nothing is changed there."""
    try:
        loop.add_signal_handler(signal.SIGTERM, stop.set)
    except (NotImplementedError, RuntimeError, ValueError):
        return False
    return True


async def _run(args: argparse.Namespace) -> int:
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    handled = _stop_on_sigterm(loop, stop)
    try:
        return await _serve(args, stop)
    finally:
        if handled:
            loop.remove_signal_handler(signal.SIGTERM)


async def _serve(args: argparse.Namespace, stop: asyncio.Event) -> int:
    if not args.demo and sys.platform != "win32":
        print("Real monitoring needs Windows. Use --demo to see the dashboard with made-up data.",
              file=sys.stderr, flush=True)
        return 1
    stopped_from_page = False

    def stop_from_page() -> None:
        nonlocal stopped_from_page
        stopped_from_page = True
        stop.set()

    app = MonitorApp(port=args.port, interval_ms=args.interval_ms, game_server=args.game_server,
                     config_path=_config_path_for(args), demo=args.demo, bind=args.bind,
                     stop_handler=stop_from_page)
    try:
        await app.start()
    except OSError as exc:
        print(f"Cannot listen on {args.bind}:{args.port}: {exc.strerror or exc}. "
              "Use --port to pick another port.", file=sys.stderr, flush=True)
        return 1
    try:
        url = f"http://127.0.0.1:{app.port}"
        title = "Live Resource Monitor (DEMO DATA)" if args.demo else "Live Resource Monitor"
        print(f"{title}: {url}  (Ctrl+C to stop)", flush=True)
        if not args.no_browser:
            try:
                webbrowser.open(url)
            except Exception:
                log.warning("could not open the browser; open %s yourself", url)
        await stop.wait()  # Ctrl+C cancels this task; SIGTERM or the page's POST /stop sets stop
        if stopped_from_page:
            print("Stopped from the page.", flush=True)
    finally:
        await app.stop()
    return 0


def main(argv=None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    _lower_priority()
    try:
        return asyncio.run(_run(args))
    except KeyboardInterrupt:
        return 0
