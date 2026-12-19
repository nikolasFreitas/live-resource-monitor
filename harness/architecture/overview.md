# Overview

## Components
```mermaid
flowchart LR
  CPU["cpu.py: CpuCollector"] --> APP["app.py: MonitorApp (asyncio loop)"]
  GPU["gpu.py: GpuCollector (worker thread)"] --> APP
  NET["netmon.py: NetworkCollector (ping threads)"] --> APP
  DEMO["demo.py: three demo collectors (with --demo, instead)"] -.-> APP
  ADDR["addresses.py: validate_game_server"] --> APP
  ADDR --> NET
  ADDR --> DEMO
  APP --> STORE["store.py: TtlStore (history)"]
  APP --> ENGINE["thresholds.py: ThresholdEngine"]
  APP --> DIAG["diagnosis.py: diagnose()"]
  APP <--> FILE[("thresholds.json")]
  APP --> SERVER["server.py: MonitorServer"]
  VENDOR["static/vendor/gridstack: bundled layout library"] --> SERVER
  SERVER -- "HTTP page, library files and WebSocket stream" --> PAGE["static/index.html (browser)"]
  PAGE -- "settings messages and POST /stop" --> SERVER
  FINDER["tools/find_game_server.py (separate, admin)"] -. "user types the IP into the page" .-> PAGE
```

- The real collectors read Windows. With `--demo`, demo collectors replace them and make the data up.
- Every collector, real or demo, has `info()` (static facts), `sample()` (one reading) and `close()`. The network
  ones also have `start()` and `set_game_server()`.
- `MonitorApp` owns everything else: schedule, history, limit engine, lag check and the page's messages. It gives
  `MonitorServer` callbacks (`hello`, `history`, `on_message`, `health`, `extra`, `on_stop`).
- `MonitorServer` knows HTTP and WebSocket, not monitoring. History is a list of JSON strings to it.
- The page's own code is one file. It keeps its own copy of the hour and draws it. It loads the bundled
  [layout library](dashboard.md#layout-editing) from the same server; without it the dashboard still works.
- The finder tool is never imported by the monitor.

Per-module detail: [modules](modules.md). Field-level data: [data sources](data-sources.md).

## Startup and command line
`python -m live_resource_monitor` runs `main()` in `live_resource_monitor/app.py`.

| Option | Default | Meaning |
|---|---|---|
| `--port` | 8765 | 0 picks a free port; the printed URL shows it |
| `--interval-ms` | 500 | 250 to 1000 |
| `--game-server IP` | none | IPv4 address to ping |
| `--no-browser` | off | Do not open the page |
| `--config PATH` | `thresholds.json` in the project folder; none with `--demo` | Saved limits |
| `--demo` | off | Made-up data; sends nothing |
| `--bind` | `127.0.0.1` | `127.0.0.1` or `0.0.0.0`; the second only with `--demo`, else exit code 2 |

`main()` parses the options and lowers the process to below-normal priority (Windows only, best effort). Real
mode on another system prints that it needs Windows and exits 1. Otherwise it builds `MonitorApp`, starts the
network collector, the server and the sample loop, prints one line and opens the browser. The line is
`Live Resource Monitor: <url>  (Ctrl+C to stop)`; in demo mode the name is followed by `(DEMO DATA)`. The URL
always says `127.0.0.1`. A port that cannot be opened gives one message and exit code 1.

`main()` gives `MonitorApp` a `stop_handler` for the page's stop, and `MonitorApp` passes it to the server only on
`127.0.0.1`. A stop from the page prints `Stopped from the page.` and exits with code 0.

Tests pass fake collectors to `MonitorApp(cpu=..., gpu=..., net=...)`. With `config_path=None` the app uses the
defaults and writes nothing.

It is developed on Python 3.15, and the Docker image uses 3.15. It cannot run below 3.11 (`asyncio.timeout`).
Versions 3.11 to 3.14 have not been checked.

## Runtime model
| Runs on | What | Notes |
|---|---|---|
| The one asyncio loop | Sample loop, connections, one sender task per client, replay, lag check, saving limits | `cpu.sample()` and `net.sample()` are synchronous calls here, so they must stay fast |
| One GPU worker thread (`lrm-gpu`) | `gpu.sample()` | Never two reads at once. The demo GPU takes the same path |
| One daemon thread per ping target (`netmon-ping`), real mode only | `IcmpEcho.ping()` into a `PingWindow` | Own ICMP handle; one ping per 0.25 s, slower while pings time out (1 s) |

- Shared state is locked in `NetworkCollector`, `PingWindow` and `TtlStore`. The Wi-Fi query runs inside
  `net.sample()`, at most once per second, so it is on the loop.
- Schedule: `_sample_loop` keeps a fixed rate on the loop clock. If it is more than one interval late it restarts
  from now. `set_interval` wakes the sleep and reschedules from the last tick.
- GPU: a tick uses a finished read at once. Otherwise it starts a read if none is running, waits up to 30 ms,
  then falls back to the last good reading if it is at most 2 s old, else `null`. A failed read gives `null`.
- Ending: Ctrl+C cancels the run. Where the loop accepts signal handlers (not on Windows), `SIGTERM`, which
  `docker stop` sends, ends it the same way (`_stop_on_sigterm`). The page's `POST /stop` sets the same stop event,
  also on Windows ([security checks](protocol.md#security-checks-in-order)).
- `MonitorApp.stop`: cancel sampling and replay; give a running GPU read 1 s; close clients with code 1001; close
  the network and CPU collectors. A busy GPU collector is left open. A driver call that never returned would
  probably delay process exit; this was never tried with a real hung driver.

## Life of one sample
1. `_tick` takes `t` from the wall clock and reads `cpu`, `gpu` and `net`. A collector that raises makes its
   section `null`; each error type is logged once until it changes.
2. `_finite` turns NaN and infinity into `null`. The sample is serialized to JSON once.
3. The text goes into `history`; the dictionary goes into the 30 s store for the lag check.
4. `_feed_thresholds` extracts one value per limit id (`metric_values`), stores the tuple for replay and feeds
   the live `ThresholdEngine`.
5. Changed events are broadcast first (`events`, `reset: false`).
6. Then `sample` is broadcast with `diagnosis`, which is recomputed at most once per second.
7. `MonitorServer.broadcast` queues the same bytes for every client and never waits.
8. In the page, `handleMessage` calls `ingest` and marks the view dirty; the next animation frame draws it.

Connection order and message formats: [protocol](protocol.md).

## History and replay
| Store (in `MonitorApp` unless noted) | Holds | Kept | Used for |
|---|---|---|---|
| `history` | JSON text per sample | 3600 s, at most 14500 items | `history` message on connect, `/healthz` count |
| `_recent` | Sample dictionaries | 30 s | `diagnose()` |
| `_values` | `(t, values)` per sample, in `METRICS` order | 3600 s, at most 14500 | Replay after a limit change |
| The engine's events | Event dictionaries | An hour after they end, soft cap 1000 | `events` messages, lag check |
| The page's `S.samples` | Sample objects | `ttl_s` by sample time | Charts |

- `TtlStore` ages items on a monotonic clock. The engine and the page use the sample time `t`.
- Everything is in memory. A restart clears it.
- A limit change does not edit old events. A new engine replays `_values` and replaces the old one
  ([limits](limits.md#replay-after-a-change)).

## Demo mode
`--demo` runs the same server, history, limits, lag check and page on made-up data, on Windows and on Linux.

- `DemoCpuCollector`, `DemoGpuCollector` and `DemoNetworkCollector` in `live_resource_monitor/demo.py` give the
  real sample shape. Names are generic (`Demo CPU`, 8 logical processors, `Demo GPU`, `Demo Wi-Fi adapter`). The
  router is `192.0.2.1`; the two anchor addresses appear as labels only.
- They use the standard library and `addresses` only: no sockets, `ctypes`, files, subprocesses or threads.
- Values are repeatable: the same seed, clock and sequence of `sample()` calls give the same output.
- Pings behave like the real ones in what a sample reports: each ping has one fixed outcome; `sent`, `lost` and
  `rtt_ms` cover the pings completed since the previous sample; the 30 s figures use the same outcomes
  (`DemoPingTest`).
- The scenario repeats every 120 s (`CYCLE_S`):
  - an internet ping spike at about 8 to 12 s;
  - a GPU load dip while busy at about 30 to 33 s;
  - internet packet loss: each ping sent at 73 to 76 s (`LOSS_BURST_S`) is lost with a fixed chance of 0.7, for
    both anchors alike, so lost-ping marks and, in some samples, a `lost` tile appear;
  - a GPU temperature rise from about 76 to 96 s, peaking near 89 C at about 88 to 92 s, with `sw_thermal` from
    86 C.
- With the default limits these open events for `ping_internet`, `gpu_drop`, `loss_internet` and `gpu_temp`
  (`DemoScenarioTest`). The loss event stays open to about 105 s, while the lost pings are in the 30 s window.
  The temperature event runs from about 82 to 94 s.
- Without `--config`, limits live in memory only. `hello` has `demo: true`, and the page says so
  ([dashboard](dashboard.md#demo-badge)).
- As a test double it is limited. A lost demo ping completes after 0.25 s like an answered one; a real one holds
  its thread for up to 1 s, so fewer pings go out. CPU, GPU, Wi-Fi and counter values are never `null`. Only ping
  figures can be: no game server, too few completed pings yet (the first samples) or none answered since the
  last sample.

## Docker shape
The image is for the demo and the tests only ([why](decisions.md#d17-docker-is-for-the-demo-and-tests-only)).

- `Dockerfile`: `python:3.15-slim`, only pytest added, to run the tests, user `10001:10001`, `WORKDIR /app`, bytecode writing off
  and unbuffered output. It copies only `live_resource_monitor/`, `tests/` and `tools/`; `.dockerignore` denies
  everything else and bytecode. So tests must not need files outside those folders.
- Command: `python -m live_resource_monitor --demo --bind 0.0.0.0 --port 8780 --no-browser`, with `EXPOSE 8780`.
- `HEALTHCHECK` fetches `http://127.0.0.1:8780/healthz` with the standard library every 10 s (timeout 3 s, start
  period 5 s, 3 retries). Its port is hard-coded: change it together with the command's.
- Run: `docker run --rm -p 127.0.0.1:8780:8780 live-resource-monitor`. Host and container port numbers must
  match, because the `Host` and `Origin` checks use the server's own port.
- **Keep the `127.0.0.1:` in `-p`.** Inside the container the server listens on all interfaces. The `Host` check
  is not a login: another machine could send any `Host`. The publish address is what keeps others out.
