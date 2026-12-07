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
  constructor also takes `config_path`, `demo`, `bind`), `main`.
- Central private names: `_tick`, `_gpu_reading`, `_hello`, `_on_message`, `_replay`, `_limit_finding`,
  `_LIMIT_AREA`, `_serve`, `_config_path_for`, `_stop_on_sigterm`.
- Depends on: see the summary; `ctypes` for the priority call.
- Portable. Real monitoring needs Windows: elsewhere `_serve` exits 1 unless `--demo` is given.
- Tests: `tests/test_server.py` (`AppTest`, `HelperTest`, `ThresholdAppTest`, `ReplayTest`, `LimitFindingTest`,
  `ConfigOptionTest`), `tests/test_demo.py` (bind, `hello`, saved limits, portable core, process, `SIGTERM`),
  `GuardTest` in `tests/test_thresholds.py` (`_LIMIT_AREA`).
- Change it when: timing, wiring, a command-line option, a page message, or a new limit id's lag-check area.

## `live_resource_monitor/server.py`
- Responsibility: HTTP and WebSocket (RFC 6455) on `asyncio`; the page and the two library files; request checks;
  per-client queues; chunked history.
- Public: `MonitorServer(static_dir, hello, history, on_message, health, port=8765, extra=None, bind=HOST)` with
  `start`, `stop`, `broadcast`, `client_count`, `port`; `accept_key`, `encode_frame`; `HOST`,
  `LISTEN_ADDRESSES`.
- Depends on: standard library only. Portable.
- Tests: `tests/test_server.py` (`FrameCodecTest`, `HttpRoutesTest`, `VendorRoutesTest`, `HandshakeTest`,
  `SessionTest`, `ClientQueueTest`, `ExtraTest`), `BindRuleTest` in `tests/test_demo.py`,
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
- Tests: `HelloAndPageTest` checks some text in the file. `tests/test_policy.py` (`PagePolicyTest`) scans it for C10
  patterns and outside URLs. In `tests/test_layout_script.py`, `LayoutRegistryTest`
  compares the layout block lists with the markup, and `LayoutScriptTest` runs the layout part of the script in
  node (`tests/layout_script_check.js`). Nothing in `tests/` runs the rest: check its syntax and use a browser
  ([testing](testing.md)).
- Change it when: anything the user sees changes, or a message or sample field it uses.

## `live_resource_monitor/static/vendor/gridstack/` (bundled library)
- Responsibility: third-party code that moves and resizes blocks: GridStack 14.1.0, MIT.
- Files: `gridstack-all.js`, `gridstack.min.css`, `LICENSE`. Never edit them. `README.md` records their origin.
- Used by: the page only. Served by two fixed routes; `LICENSE` is not served. Portable.
- Tests: `VendorFilesTest` in `tests/test_vendor.py` (hashes, exact file list).
- Change it: only to update the library ([recipe](change-guide.md#recipe-update-the-bundled-library)).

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

## `devtools/repo_guard.py`
- Responsibility: keeps personal, PC-specific and local-only text out of commits and pushes
  ([constraints](constraints.md) C14). A developer check: the monitor never runs it, and the image does not get
  `devtools/` (`.dockerignore`).
- Public: `main`; the rules (`judge_denylist`, `line_rules`, `name_rules`, `judge_file`, `blob_findings`,
  `added_lines`, `judge_project_table`, `judge_identity`); the choices (`choose_mode`, `choose_range`); `run_mode`;
  `read_denylist`; `report`; `make_git_runner`.
- Depends on: standard library and `git`. Portable: runs on Windows and Linux.
- Hooks: `repo-guard` (pre-commit, `--staged`) and `repo-guard-push` (pre-push, `--push`), in
  `.pre-commit-config.yaml` between `mypy` and `unit-tests`. Both: `pass_filenames: false`, `always_run: true`, no
  dependencies. CI's `checks` job runs `repo-guard-push`, and `GITHUB_ACTIONS` puts the guard in CI mode.
- Rules. A finding names the file (or short commit hash), the line and the rule. Output and notes never show matched
  text, a list entry, an address, an account or PC name, or a file name matching rule 1 or 3: such a file shows only
  `<path withheld, blob <12 hex>>` or `<short hash> <path withheld>`, and its name finding has no line.
  1. Local list: `.lrm-denylist.txt` in the home folder (`Path.home()`: `USERPROFILE` on Windows, `HOME` elsewhere).
     One regular expression per line, matched case-insensitively, so a plain word works. A `#` starts a comment
     anywhere on a line, so a pattern cannot contain `#`. Blank lines are ignored. A line that does not compile is a
     finding. A list that cannot be read, or is not UTF-8, is a finding on line 1. The repository never writes the
     list, and the list lies outside the repository. The root `.gitignore` is exempt from rule 1, name and content.
     No list: the warning `no .lrm-denylist.txt in the home folder: the owner-specific checks are off` goes to stderr.
     It alone does not fail; rules 2 to 4 still run. CI reads the list too, if it exists (CI never has it).
  2. Absolute user-folder path: `[A-Za-z]:[\\/]+Users[\\/]`, matched case-insensitively, so the backslash, escaped and
     forward-slash forms are found, and so are lower-case folder names. `C:\Windows` does not match.
  3. Account and PC name: the values of `USERNAME` and `COMPUTERNAME` read at run time, as whole words,
     case-insensitively, with regex characters escaped. Local runs only. An unset or empty value skips that name.
  4. Repository address: every `github\.com/[A-Za-z0-9-]+/live-resource-monitor` not followed by a letter, digit, `_`
     or `-` is removed before rules 1 and 3 run; `.git` and `/` still match, `-mirror` does not. Rule 2 reads the text.
  5. Messages: rules 1 to 4 apply to commit messages in local `--push`, `--range` and `--all-history` runs. CI reads
     no message.
  Binary blobs (a NUL byte in the first 8000 bytes) have no lines read; their name is still judged. Deleted staged
  files and submodule entries have no blob to read, so they are skipped.
- Git-state checks, one finding per line:
  | Check | Modes | Finding |
  |---|---|---|
  | tracked ignored files, `ls-files -ci` | staged, push, CI | `<path>: tracked file matches the ignore rules` |
  | project table, `pyproject.toml` of HEAD or the push tip | push, CI | top-level `project`, or a parse error |
  | outgoing identity, author and committer e-mail | push, `--range`, `--all-history` | `<hash>: identity: <field>` |
- Modes. `--staged`: the blobs of `git diff --cached` (the index, never the working tree); rules 1 to 4, and the
  tracked-file check on the index.
  `--push`: every blob of the tree of the pushed commit, and the messages of the outgoing commits. Refs: `--from-ref`
  and `--to-ref` win over `PRE_COMMIT_FROM_REF` and `PRE_COMMIT_TO_REF`, and both must exist to be used. Otherwise the
  first of `@{upstream}..HEAD`, `origin/main..HEAD`, then every commit reachable from HEAD. A missing ref is not an
  error and never selects CI. `--range A..B`: the added lines and message of each commit `git rev-list A..B` lists;
  a root commit is compared with the empty tree `4b825dc642cb6eb9a060e54bf8d69288fbee4904`. `--all-history`: the same
  for `git rev-list --all`. CI (`--ci`, or `GITHUB_ACTIONS` set and not empty): the tree of HEAD, rules 1, 2 and 4 only.
  CI wins over one mode flag; outside CI exactly one is needed. Two mode flags are a usage error in every case.
- Exit codes: 0 nothing found; 1 at least one finding; 2 a usage error, git cannot be started or fails, or an
  unexpected error (one line, no traceback; the message says nothing was checked). Findings go to stdout as
  `<file>:<line>: <rule>`; a file-name finding as `<label>: <rule>`; an added line of a commit as
  `<short hash> <file>:<line>: <rule>`; a message as `<short hash>:<line>: <rule>`. Notes go to stderr: the warning,
  a line with the mode, the file and commit counts, and the scanned scope (short hashes for refs and commits; the fixed
  names `@{upstream}..HEAD`, `origin/main..HEAD` or `all commits` for a fallback; `every commit of every ref`).
  Printable text (non-ASCII included) prints as written; anything else is backslash-escaped, so one finding stays one
  line.
- Change it when: a rule, mode, ref rule, output line or exit code changes. Keep [constraints](constraints.md) C14 and
  [code structure](code-structure.md) in step.

## `devtools/test_repo_guard.py`
- Responsibility: tests of `devtools/repo_guard.py`: each rule on plain values, mode and ref choices with a fake git,
  the command line on temporary repositories, and the hook, mypy and standard-library checks.
- Tests: `RuleTests`, `ListFileTests`, `ModeAndRefTests`, `ModeWithFakeGitTests`, `StagedCliTests`,
  `HistoryCliTests`, `UsageAndFailureCliTests`, `InternalErrorTests`, `TrackedIgnoredFileTests`, `ProjectTableTests`,
  `OutgoingIdentityTests`, `GitMissingTests`, `ConfigTests`.
- Depends on: `devtools/repo_guard.py` and `git`. Each git test has its own repository and a temporary home folder with
  placeholder names and identity. No test reads the owner's list or changes the real repository. A user-folder path is
  built at run time, so the file holds none.
- Run: `python -m unittest discover -s devtools -v` (pytest works too). The pre-push `unit-tests` hook runs `tests/`
  only, so run these by hand.
- Change it when: `repo_guard.py` changes. Every new rule or mode gets a test here.
