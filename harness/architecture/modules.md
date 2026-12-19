# Modules

How they connect: [overview](overview.md). "Portable" means it imports and works without Windows.

## Dependency summary
- `live_resource_monitor/app.py` imports `addresses`, `demo`, `diagnosis`, `server`, `store` and `thresholds` at
  the top. It imports `cpu`, `gpu` and `netmon` only when it builds a real collector (`_real_cpu`, `_real_gpu`,
  `_real_net`). Keep it that way: it is what lets the core run on Linux.
- `demo.py` and `netmon.py` import `addresses`. `__main__.py` imports `app`. No other module imports a sibling.
- Layers and the imports each may use: [code structure](code-structure.md); `tests/test_architecture.py` checks them.

## `live_resource_monitor/__init__.py`
Empty package marker. Portable. No tests of its own. Change it: normally never.

## `live_resource_monitor/__main__.py`
Entry point of `python -m live_resource_monitor`: exits with `main()`. `DemoProcessTest` runs it. Change it:
normally never.

## `live_resource_monitor/app.py`
- Responsibility: command line and wiring. Sample loop, GPU off-loop reads, history, lag-check cache and limit
  findings, page messages, saving limits, replay, process priority, `SIGTERM`.
- Public: `MonitorApp` (`start`, `stop`, `port`, `interval_ms`, `demo`, `history`, `cpu`, `gpu`, `net`; its
  constructor also takes `config_path`, `demo`, `bind`, `stop_handler`), `main`.
- Central private names: `_tick`, `_gpu_reading`, `_hello`, `_on_message`, `_replay`, `_limit_finding`,
  `_LIMIT_AREA`, `_serve`, `_config_path_for`, `_stop_on_sigterm`.
- Depends on: see the summary; `ctypes` for the priority call.
- Portable. Real monitoring needs Windows: elsewhere `_serve` exits 1 unless `--demo` is given.
- Tests: `tests/test_server.py` (`AppTest`, `StopFromPageAppTest`, `HelperTest`, `ThresholdAppTest`, `ReplayTest`,
  `LimitFindingTest`, `ConfigOptionTest`), `tests/test_demo.py` (bind, `hello`, saved limits, portable core, process,
  stop from the page, `SIGTERM`),
  `GuardTest` in `tests/test_thresholds.py` (`_LIMIT_AREA`).
- Change it when: timing, wiring, a command-line option, a page message, or a new limit id's lag-check area.

## `live_resource_monitor/server.py`
- Responsibility: HTTP and WebSocket (RFC 6455) on `asyncio`; the page and the two library files; request checks;
  per-client queues; chunked history.
- Public: `MonitorServer(static_dir, hello, history, on_message, health, port=8765, extra=None, bind=HOST, on_stop=None)`
  with `start`, `stop`, `broadcast`, `client_count`, `port`; `accept_key`, `encode_frame`; `HOST`,
  `LISTEN_ADDRESSES`.
- Depends on: standard library only. Portable.
- Tests: `tests/test_server.py` (`FrameCodecTest`, `HttpRoutesTest`, `StopRouteTest`, `VendorRoutesTest`,
  `HandshakeTest`, `SessionTest`, `ClientQueueTest`, `ExtraTest`), `BindRuleTest` in `tests/test_demo.py`,
  `tests/test_policy.py` (imports; runs on all systems).
- Change it when: routes, headers, frame rules, back-pressure or the listen address change. Read
  [constraints](constraints.md) C4 and C5 first.

## `live_resource_monitor/store.py`
- Responsibility: time-bounded, size-bounded, thread-safe list.
- Public: `TtlStore(ttl_s=3600.0, max_items=14500, clock=time.monotonic)` with `append`, `items`, `recent`,
  `len()`. An item is live while its age is at most `ttl_s`.
- Depends on: standard library. Portable. Tests: `TtlStoreTests` in `tests/test_store_diagnosis.py`.
- Change it when: retention rules change.

## `live_resource_monitor/diagnosis.py`
- Responsibility: findings for the last 30 s of samples ([diagnosis](diagnosis.md)). Pure, never changes input.
- Public: `diagnose(samples)`; `BAD`, `WARN`, `OK`, `INFO`; rule constants such as `MIN_PING_N`.
- Depends on: standard library. Portable. Tests: `DiagnosisTests` in `tests/test_store_diagnosis.py`; one check
  on demo data in `DemoScenarioTest`.
- Change it when: a lag-check rule, threshold or wording changes.

## `live_resource_monitor/thresholds.py`
- Responsibility: limit ids and defaults, validation, load and save, sample-to-value mapping, event engine
  ([limits](limits.md)). Only `load_config` and `save_config` touch files.
- Public: `METRICS`, `default_config`, `apply_changes`, `load_config`, `save_config`, `metric_values`,
  `ThresholdEngine` (`feed`, `events`, `recent`), constants such as `MERGE_MS`.
- Depends on: standard library. Portable.
- Tests: `tests/test_thresholds.py` (compares with `tests/fixtures/approved_limits.json`; has `GuardTest`); app
  behaviour in `ThresholdAppTest`, `ReplayTest`; demo events in `DemoScenarioTest`.
- Change it when: a limit, default, range, event rule or file format changes.

## `live_resource_monitor/cpu.py`
- Responsibility: CPU load per logical processor, DPC and interrupt time, effective clock, RAM, CPU name.
- Public: `CpuCollector` (`info`, `sample`, `close`); pure `compute_load`, `effective_mhz`.
- Depends on: `ctypes` (ntdll, PDH, kernel32), `winreg`. Windows-only at import.
- Tests: `tests/test_cpu_gpu.py` (`ComputeLoadTests`, `EffectiveMhzTests`, `CpuCloseTests`, `LiveCpuTests`), all
  skipped off Windows. `tests/test_policy.py` (imports and environment reads) runs on all systems.
- Change it when: a CPU or RAM value changes ([data sources](data-sources.md)).

## `live_resource_monitor/gpu.py`
- Responsibility: NVIDIA GPU 0 through NVML.
- Public: `GpuCollector(library_path=None)` (`available`, `info`, `sample`, `close`); `decode_throttle`,
  `plausible_power`, `SAMPLE_KEYS`.
- Depends on: `ctypes`. Imports without Windows; NVML is looked for at the Windows path, so it reads only there.
- `sample()` returns `None` when NVML is unavailable.
- Tests: `tests/test_cpu_gpu.py`. `DecodeThrottleTests`, `PlausiblePowerTests`, `SampleRoutingTests` and
  `GpuBadLibraryTests` run everywhere; `LiveGpuTests` needs Windows and `nvml.dll`. `tests/test_policy.py`
  (imports and environment reads) runs on all systems.
- Change it when: a GPU value changes.

## `live_resource_monitor/netmon.py`
- Responsibility: route, adapter and TCP/UDP counters, Wi-Fi link, ICMP ping threads and 30 s ping statistics.
- Public: `NetworkCollector(game_server=None, ping_interval_s=0.25, window_s=30.0)` (`start`, `close`, `info`,
  `set_game_server`, `sample`); `PingWindow`, `IcmpEcho`, `find_route`, `read_adapter_counters`,
  `read_protocol_counters`, `counter_delta`. `validate_game_server` can still be imported from here.
- Depends on: `addresses`, `ctypes` (iphlpapi, wlanapi). Windows-only at import.
- Tests: `tests/test_netmon.py` (pure and mocked tests, plus `LiveNetmonTests`, which send pings). The whole
  module is skipped off Windows. `tests/test_policy.py` (imports and environment reads) runs on all systems.
- Change it when: a network value, ping target or timing changes. Read [constraints](constraints.md) C6, C7.

## `live_resource_monitor/demo.py`
- Responsibility: made-up collectors with the real shape and a repeating scenario
  ([overview](overview.md#demo-mode)).
- Public: `DemoCpuCollector(seed, clock)`, `DemoGpuCollector(seed, clock)`,
  `DemoNetworkCollector(game_server, seed, clock)`; `CYCLE_S`, `LOSS_BURST_S`, `LOSS_CHANCE`.
- Depends on: `addresses` and the standard library. Portable.
- It repeats some of `netmon`'s logic: its own `_window_stats`, anchor addresses, ping spacing, window, and which
  pings a sample reports.
- Tests: `tests/test_demo.py` (`DemoShapeTest`, `DemoDeterminismTest`, `DemoScenarioTest`, `DemoPingTest`,
  `DemoNoIoTest`).
- Change it when: a sample or `info()` field changes, ping behaviour or statistics change, or the demo episodes.

## `live_resource_monitor/addresses.py`
- Responsibility: the one rule for an acceptable game server address.
- Public: `validate_game_server` (returns the normalised address or raises `ValueError`).
- Depends on: standard library (`ipaddress`). Portable. Used by `app`, `demo` and `netmon`.
- Tests: `ValidateGameServerTests` in `tests/test_server.py`;
  `PortableCoreTest.test_the_game_server_check_is_the_same_in_both_places`.
- Change it when: the rules for an acceptable address change.

## `live_resource_monitor/static/index.html` (the page)
- Responsibility: the dashboard's own HTML, CSS and JavaScript in one file ([dashboard](dashboard.md)).
- Public: test hooks in `window.liveResourceMonitor`.
- Depends on: the [protocol](protocol.md), and the bundled library for layout editing only. Runs in a browser,
  from any server operating system.
- Tests: `HelloAndPageTest` checks some text in the file; `StopControlsTest` (`tests/test_page_logic.py`) checks the
  stop controls. `tests/test_policy.py` (`PagePolicyTest`) scans it for C10
  patterns and outside URLs. In `tests/test_layout_script.py`, `LayoutRegistryTest`
  compares the layout block lists with the markup, and `LayoutScriptTest` runs the layout part of the script in
  node (`tests/layout_script_check.js`). Apart from the layout part, node runs the six chart, state and helper regions,
  the limits region and the throttle chips region, through `tests/page_logic.test.js`, whose 15 suites are eight for
  the chart and state regions (`helpers`, `format interval`, `state`, `stop: closed socket and status`, `bucketing`,
  `axes`, `line runs` and `sample lookup`) and seven (`limits: ...` and `throttle chips`) for the limits and throttle regions. The page's syntax
  check and its browser checks stay manual ([testing](testing.md)).
- Change it when: anything the user sees changes, or a message or sample field it uses.

## `live_resource_monitor/static/vendor/gridstack/` (bundled library)
- Responsibility: third-party code that moves and resizes blocks: GridStack 14.1.0, MIT.
- Files: `gridstack-all.js`, `gridstack.min.css`, `LICENSE`. Never edit them. `README.md` records their origin.
- Used by: the page only. Served by two fixed routes; `LICENSE` is not served. Portable.
- Tests: `VendorFilesTest` in `tests/test_vendor.py` (hashes, exact file list).
- Change it: only to update the library ([recipe](change-guide.md#recipe-update-the-bundled-library)).

## `monitor.cmd`
- Responsibility: starts the package from any folder and passes every option on, with no logic or option of its
  own. It runs `py -3` when `py` is on PATH, otherwise `python`, with `-P`.
- Depends on: an installed Python 3.11 or newer. It puts the project folder first in `PYTHONPATH`, leaves no empty
  entry there, and stops `cmd` from running commands from the current folder. It turns delayed expansion off
  (`setlocal DisableDelayedExpansion`), so a `!` in the folder path is kept. Windows only.
- Tests: `tests/test_launcher.py`, skipped off Windows. One test starts the demo server on a free port and stops it;
  one runs a copy in a folder with `!` under `cmd /v:on`; the others use `--help` or an unknown option.
- Change it when: the way Python is found or the package is started changes. Keep it free of `goto`, labels and
  parenthesised blocks, so that LF line endings work.

## `install.cmd`
- Responsibility: makes or removes the shortcut that starts `monitor.cmd` in the Start menu, and on the Desktop with
  `/desktop`; `/?` shows the options. It also registers the link type `live-resource-monitor:start` under
  `HKCU\Software\Classes` (`/remove` deletes it only when it starts this copy's `monitor.cmd`; `/dir` never
  changes it), which the page's Start link uses
  ([D35](decisions-2.md#d35-the-page-can-stop-the-monitor-through-post-stop)). Per user, no administrator rights.
  Besides the shortcuts it writes only the per-user link type; it installs nothing else.
- Depends on: `monitor.cmd`, Windows PowerShell, the WScript.Shell object and the per-user registry. Windows only.
- Tests: `tests/test_installer.py` runs copies whose Start menu and Desktop lookups point at temporary folders, and a
  throwaway registry key for the link type. `tests/test_installer_e2e.py` runs the real file only on the GitHub-hosted
  Windows runner, where it also registers the real link type and starts the monitor from it.
- Change it when: an option, a shortcut location, the link type or an exit code changes.

## `tools/find_game_server.py`
- Responsibility: optional, separate script. From an administrator terminal it captures IPv4 traffic, uses only
  the IPv4 and UDP header fields (no payload is kept) and reports the address the game process's UDP ports
  exchange most packets with. Sends no packets, writes nothing to disk.
- Options: `--process NAME` (default: `DEFAULT_PROCESS` in the file), `--seconds` 3 to 120 (default 10).
- Exit codes: 0 found; 1 not enough traffic; 2 process not running (also argparse usage errors); 3 not
  administrator; 4 operating-system error; 130 Ctrl+C outside the capture.
- Public: `main`, `find_pids`, `udp_ports`, `local_ipv4`, `parse_udp`, `classify`, `add_packet`, `rank`,
  `capture`, `report`, `is_elevated`.
- Depends on: standard library. A Windows tool: it imports anywhere, but off Windows it only prints an error.
- Tests: `tests/test_find_game_server.py`. Off Windows `LiveWin32Tests`, `CaptureTests` and the not-elevated test
  are skipped; the rest runs. Live capture is unverified.
- Change it when: detection or its output changes. Keep [constraints](constraints.md) C2 and C3.

## `tests/test_page_logic.py` and `tests/page_logic.test.js`
- Responsibility: runs the marked pure regions of the page script that node reads: the six chart, state and helper
  regions, the limits region and the throttle chips region (`// ---- <name> BEGIN` to `// ---- <name> END`), in a `vm`
  context, with Node's built-in test runner. `cutRegion` cuts a region out of the page; `plain` gives a copy of a
  `vm` value that compares with a literal.
- Public: `cutRegion(page, name)`, `plain(value)` and `readPage()` exported by the JS file; the two Python classes below.
- Depends on: standard library only, in both files; no package file. Node.js is optional: a development aid, and the
  monitor does not need it. Without Node `PageLogicTest` is skipped.
- Tests: `PageLogicTest` in `tests/test_page_logic.py` runs the JS file in node, with the output's `pass` count checked;
  `PageLogicMarkerTest` there checks that each limits marker of the page is present once, BEGIN before END, and that
  the page does not claim a node check ("unit-checked"); it runs everywhere.
- Change it when: a marked region is added or moved, or a page logic case is added.

## Developer tools
The checks in `devtools/` have their own page: [developer tools](devtools.md).
