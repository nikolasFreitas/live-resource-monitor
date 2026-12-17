# Rules that must never break

If a change needs to loosen a rule, stop and get the owner's explicit decision first.
Reasons in longer form: [decisions](decisions.md). Test classes live in `tests/` and `devtools/`. "No test" means
only review protects the rule.

## C1. Standard library only, nothing from the internet
- Rule: Python imports the standard library only. The monitor needs no `pip install`; developer tools, CI and tests
  may use pinned community libraries that are widely used and actively updated. The page loads nothing from the
  internet: besides itself, only the one bundled library, GridStack (MIT), served by the monitor from
  `live_resource_monitor/static/vendor/gridstack/`. Its three files are never edited. Any other third-party code
  needs the owner's decision.
- Why: it runs on a plain Python install and works offline, with one pinned piece of third-party code to trust
  ([D20](decisions.md#d20-bundle-the-layout-library-no-cdn)).
- Enforced: `_CSP` in `live_resource_monitor/server.py` (`default-src 'none'`; scripts and styles only `'self'`
  or inline); the two fixed routes in `_VENDOR_FILES`; `.gitattributes` marks the vendor folder `-text`, so Git
  never rewrites those bytes. Imports of `cpu.py`, `gpu.py`, `netmon.py` and `server.py`: `ImportPolicyTest`;
  the other modules wait for #57. `devtools/repo_guard.py` fails a top-level `project` key (table or inline value)
  in `pyproject.toml` at push and in its CI mode (`--ci`), so the monitor needs no install step.
- Test: `VendorFilesTest` (SHA-256 of the three files, no other file in the folder),
  `VendorRoutesTest.test_the_csp_allows_only_the_own_scripts_and_styles`,
  `HttpRoutesTest.test_page_is_served_with_security_headers`, `ImportPolicyTest`,
  `PagePolicyTest.test_the_page_has_no_outside_url` (addresses in the page), and `ProjectTableTests` in
  `devtools/test_repo_guard.py` (the `pyproject.toml` check).

## C2. No admin rights, never elevate
- Rule: the monitor runs as a normal user and never tries to elevate. Only the optional
  `tools/find_game_server.py` needs an administrator terminal, and it never raises its own rights.
- Why: a monitor beside a game must not need that much trust.
- Enforced: the monitor uses only calls that work unelevated. The tool's `is_elevated()` check exits with code 3.
- Test: `ScriptRunTests.test_not_elevated_exits_3_with_instructions` (tool). No test for the monitor.

## C3. Never touch the game process
- Rule: no handle to the game process, no injection or hooking, no reading its memory or files.
- Why: safety, and anti-cheat systems can treat such access as hostile.
- Enforced: the monitor opens no other process; `_lower_priority()` in `live_resource_monitor/app.py` uses only
  its own pseudo-handle. The tool uses a toolhelp snapshot (`find_pids`) and `GetExtendedUdpTable` (`udp_ports`).
- Test: `ScriptRunTests.test_help_states_the_rules` checks the help text only. No test of behaviour.

## C4. Listen on 127.0.0.1 only
- Rule: the server accepts connections from this PC only. The one exception is `--bind 0.0.0.0`, accepted only
  together with `--demo` (needed inside a container).
- Why: the stream and the settings messages have no login.
- Enforced: the default `bind` is `HOST` in `live_resource_monitor/server.py`; `MonitorServer.start()` listens on
  its `bind`.
- Guards: `--bind` takes only the two addresses; `_parse_args` exits 2 for `0.0.0.0` without `--demo`;
  `MonitorApp` raises `ValueError` for it without `demo`; `MonitorApp` and `MonitorServer` refuse other values.
  The page's stop is off unless the monitor listens on 127.0.0.1 (`MonitorApp._can_stop`).
- Tests assert: `BindRuleTest` and `DemoProcessTest.test_all_interfaces_without_demo_exits_with_code_2` cover the
  parser default and those guards, and that a server given `0.0.0.0` passes it to `asyncio.start_server`.
  `StopFromPageAppTest.test_a_demo_on_all_interfaces_cannot_be_stopped_from_the_page` covers the stop.
- **Not asserted:** the address a default server really listens on, and that `MonitorApp` hands its `bind` to
  the server. Review any change near `bind`.

## C5. Check every request
- Rule: `Host` must name `127.0.0.1` or `localhost` with the server's own port. A WebSocket also needs a matching
  `Origin`. Routes are fixed (library files included), no file path is built from a URL, and input sizes are
  limited. Only GET works, except POST /stop, which also needs an Origin of `http://127.0.0.1:<port>` or
  `http://localhost:<port>` (403 when missing or different) and an empty body. Demo mode and `--bind` change none of
  these checks; the stop also needs a handler (C4).
- Why: the `Host` check blocks DNS rebinding; the `Origin` check stops other websites using the local socket.
- Enforced: `_serve`, `_has_body`, `_answer_stop`, `_parse_head`, `_websocket_key`, `_FrameReader`, `_VENDOR_FILES`
  ([protocol](protocol.md)). The allowed names (`_host_names`, `_origins`) depend only on the port.
- Test: `HttpRoutesTest`, `VendorRoutesTest`, `HandshakeTest`, `StopRouteTest`,
  `SessionTest.test_protocol_violations_close_with_the_right_code`, all with the default bind.

## C6. Send only what monitoring needs
- Rule: real mode sends only ICMP echo to the router, `1.1.1.1`, `8.8.8.8` and the game server if one is set.
  No DNS lookups, TCP or UDP connections, telemetry or update checks. Demo mode sends nothing.
- Why: privacy that a user can check.
- Enforced: the targets in `NetworkCollector`; a game IP passes `validate_game_server`; `find_route()` only reads
  the routing table; the CSP `connect-src` limits the page to its own server. `live_resource_monitor/demo.py`
  imports nothing that can send.
- Test: `CollectorStateTests.test_targets_exist_before_any_ping`, `ValidateGameServerTests`. No test proves that
  real mode sends nothing else. For the demo, `DemoNoIoTest` checks that building and sampling it (app not
  started) creates no socket and loads none of `cpu`, `gpu`, `netmon`.

## C7. Collect no Wi-Fi identity or hardware address
- Rule: never read, keep or send an SSID, BSSID, MAC address or Wi-Fi profile name.
- Why: they identify a person or place, and nothing here needs them.
- Enforced: in `live_resource_monitor/netmon.py`, the fields in `_WlanConnectionAttributes` and `bPhysAddr` in
  `_MibIfRow` exist only for struct layout and are never read; `_WlanClient.read` returns five numeric fields.
- Test: `LiveNetmonTests.test_adapter_counters_have_documented_keys` and
  `LiveNetmonTests.test_sample_after_five_seconds_has_documented_keys` (exact key sets; Wi-Fi only if present).

## C8. Unknown is null, never a guess
- Rule: a value that cannot be read is `null`. Never invent it, report 0 or reuse stale data without a rule.
- Why: a false 0 or an old value looks like evidence and sends the user after the wrong cause.
- Enforced: collectors return `None`; `_collect`, `_finite` and `allow_nan=False` in `live_resource_monitor/app.py`;
  `metric_values`; `_num` in `live_resource_monitor/diagnosis.py`; the page shows `-` and breaks lines.
- Deliberate reuse, keep it this narrow: a GPU reading at most `GPU_STALE_S` old while the next read is still
  running; Wi-Fi values cached for `WIFI_QUERY_S`; a ping tile keeps showing the last successful round trip.
- Test: `AppTest.test_stream_has_samples_diagnosis_and_nan_as_null`,
  `AppTest.test_a_failing_gpu_read_is_null_not_an_older_reading`,
  `CollectorStateTests.test_unreadable_counters_give_none_not_zero`,
  `MetricValuesTest.test_empty_sample_gives_none_everywhere_never_zero`. Page: in `tests/page_logic.test.js`, the
  `numOrNull`, `fmt`, `fmtN`, `fmtV` and `bucketMax` null cases, `buildRuns` at a flagged null, and the
  `throttleChips` load unknown case.

## C9. Demo mode never changes real mode or real settings
- Rule: real-mode behaviour must not change for demo or container reasons. Without `--config PATH`, demo mode
  never reads or writes a limits file; edits stay in memory.
- Why: a demo must never alter a user's saved limits or what real monitoring reports.
- Enforced: `_config_path_for` in `live_resource_monitor/app.py`; demo collectors are used only with `demo`.
- Test: `DemoThresholdFileTest`; `DemoProcessTest.test_startup_line_endpoints_and_clean_stop` (the saved file is
  unchanged); `DemoProcessTest.test_stop_from_the_page_ends_the_process_cleanly` (the limits file is unchanged).
  Real mode is covered by the other tests.

## C10. Server data reaches the page only as text
- Rule: use `textContent` or `createTextNode`. Never `innerHTML`, `outerHTML`, `insertAdjacentHTML`,
  `document.write`, `eval` or `new Function`. Give the layout library no HTML: no `content`, no `renderCB`, no
  call to its `save()`.
- Why: device names and messages come from outside the page, and the CSP allows inline script.
- Enforced: the code in `live_resource_monitor/static/index.html`. `PagePolicyTest` checks the page and the other
  text files under `live_resource_monitor/static/`, outside `live_resource_monitor/static/vendor/`.
- Test: `PagePolicyTest` (`test_the_page_has_no_c10_pattern`, `test_the_page_has_no_outside_url`,
  `test_the_page_check_flags_each_pattern`). The `content` option given to the library is not checked.

## C11. Nothing slow blocks the event loop
- Rule: calls that can stall (GPU driver, pings) stay off the loop; long work is sliced or chunked; a slow client
  never delays others.
- Why: one stall delays every sample and client.
- Enforced: `_gpu_reading`, `_feed_replay` (app); `_Pinger` (netmon); `_send_stream`, `_queue` (server).
- Test: `test_gpu_stall_keeps_the_stream_on_time_and_reuses_the_last_reading`,
  `test_gpu_hang_keeps_the_stream_flowing_and_goes_null_after_about_two_seconds`,
  `test_full_hour_replay_never_blocks_the_loop_for_fifty_ms`, `ClientQueueTest`.

## C12. History is bounded and in memory; one file is written
- Rule: samples are kept for one hour and closed events for one hour after they end, in memory only. The monitor
  writes one file, the limits file, only when limits are changed or reset, and atomically. Loading never writes.
- Why: bounded memory, little disk load, nothing about a session left behind.
- Enforced: `TtlStore`, `ThresholdEngine` pruning, `save_config`, `load_config`; `ttlTrim`, `evTrim` in the page.
- Test: `TtlStoreTests`, `EngineRetentionTest`, `SaveConfigTest`,
  `LoadConfigTest.test_corrupt_file_gives_defaults_with_warning_and_is_not_overwritten`. Page: the `ttlTrim` and
  `evTrim` cases in `tests/page_logic.test.js`.

## C13. Never present a guess as a cause
- Rule: findings and info texts say "likely", "can" or "points to". A `null` metric never triggers a rule.
- Why: pings and counters are evidence, not proof.
- Enforced: wording in `live_resource_monitor/diagnosis.py`, `_limit_finding`, and `INFO` in the page.
- Test: `DiagnosisTests.test_missing_stats_never_trigger_a_rule`,
  `DiagnosisTests.test_P2_software_warning_does_not_claim_heat_cut_clocks`. Other wording: no test.

## C14. Nothing personal or specific to one PC in the repository
- Rule: no personal or account names, local absolute paths, one machine's hardware or real network addresses in
  code, tests, documents or page texts. Generic example addresses are fine.
- Why: the repository is public, and texts must be true on any PC.
- Enforced: the repository guard `devtools/repo_guard.py`, and review. The guard runs as the pre-commit hook
  `repo-guard` (commit: staged files), as `repo-guard-push` (push: the files and messages of the outgoing commits) and
  with `--ci`, the mode for CI (tree of HEAD, reduced rules; CI's `checks` job runs it through `repo-guard-push`, in
  CI mode because `GITHUB_ACTIONS` is set). It checks: an optional list of personal patterns in `.lrm-denylist.txt` in
  the home folder, outside the repository (local only; without it that check is off and a warning prints); local
  user-folder paths; the local account and PC name (local only); tracked files that the ignore rules match; and, for
  outgoing commits (push, `--range`, `--all-history`), that their identities are GitHub no-reply addresses. Findings
  never print the matched text. Review covers the rest, such as hardware and network addresses.
- Test: `HelloAndPageTest.test_the_info_texts_no_longer_describe_one_computer`, which keeps eight old one-PC
  phrases out of the page; and in `devtools/test_repo_guard.py` `RuleTests` (the rules on plain values),
  `ListFileTests`, `StagedCliTests` and `HistoryCliTests` (the command line on temporary repositories; output never
  shows the matched text), `TrackedIgnoredFileTests` and `OutgoingIdentityTests`.
