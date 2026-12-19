# Requirements

Each requirement has one row. A row states the rule itself, or it is a pointer to the document that states it. Reasons live in the decision records. Changed rows are logged in [requirement history](requirements-history.md).

## Format
- Ids: `C1` to `C14`, `G1` to `G11`, `NG1` to `NG11`, and `RQ-<AREA>-<nn>`, where AREA is one of DATA, LIM, LAG, DASH, PROTO, DEMO, MCP, OPS.
- Ids are never reused and no row is deleted. A removed requirement becomes `superseded by <id>` (its replacement) or `retired`.
- Status is one of `proposed` (stated in a spec, not yet decided), `decided` (a decision exists and the code or a document does not match it yet), `built`, `superseded by <id>` or `retired`.
- Each area has its own table with this header: `| Id | Statement or pointer | Status | Source | Verified by |`.

## Entry rules
1. A statement appears once. If another document states the outcome, the row is a pointer. Its cell holds that document's title for the id, or `Pointer: <document> <id>` when the title has a number. A pointer row has no statement of its own.
2. No numbers in statements or titles. Thresholds, durations and sizes live in the code, `limits.md` and `dashboard.md`.
3. Verified by holds entries separated by semicolons. Each entry is one of: (a) `Class` or `Class.method`, a test in the `tests`, `devtools`, `e2e` or `lrm_mcp/tests` folder; (b) `planned: <path>`, a path in one of those folders where the test is still to be written (the file may already exist); (c) `by hand (testing.md, <heading>)`, where the heading is a `##` heading of `testing.md`; (d) `review`; (e) ids, such as `C8, C13`, which count only with an entry of kind a, c or d. Text in parentheses is a note, except in kind c.
4. A `built` row has an entry of kind a, c or d, and no `planned:` entry.
5. Published rows carry no internal ids. A planned change is named by the file it changes. Once its issue exists, the row cites `#<number>`.
6. Every Source names a published document or a decision record: a `D<n>` heading in `decisions.md` or `decisions-2.md`.
7. A statement or title cell has no local reference and no number.

## Change protocol
1. A history entry is needed when a statement or pointer cell changes, or a row becomes `superseded by <id>` or `retired`. A move from `proposed` to `decided` to `built` changes the row only. The author writes the entry by hand: date, decision id, issue number (once it exists) and one neutral sentence of reason. A long old statement is quoted verbatim in a sub-list under the entry.
2. The same change fixes every document that the change makes wrong.
3. A decision that is not built keeps the old text in its home document. The row says `decided`, and the decision record says `Status: decided, not built`.
4. A change to a home document alone does not change its row, so no entry is needed. The spec names the row, and a reviewer checks it. A changed title is a row change under rule 1.
5. The harness check runs these rules on every run. On a pull request it also compares with the base branch: each id that rule 1 requires an entry for must have more dated bullets under its `## <id>` heading than in the base file, and no id may disappear. Local runs skip the comparison and print why.

## Constraints
| Id | Statement or pointer | Status | Source | Verified by |
|---|---|---|---|---|
| C1 | Standard library only, nothing from the internet | decided | constraints.md C1; D26 | HttpRoutesTest.test_page_is_served_with_security_headers; planned: tests/test_policy.py |
| C2 | No admin rights, never elevate | built | constraints.md C2 | ScriptRunTests.test_not_elevated_exits_3_with_instructions |
| C3 | Never touch the game process | built | constraints.md C3 | ScriptRunTests.test_help_states_the_rules; review (note: help text only) |
| C4 | Pointer: constraints.md C4 | built | constraints.md C4 | BindRuleTest; DemoProcessTest.test_all_interfaces_without_demo_exits_with_code_2; StopFromPageAppTest.test_a_demo_on_all_interfaces_cannot_be_stopped_from_the_page |
| C5 | Check every request | built | constraints.md C5 | HttpRoutesTest; HandshakeTest; VendorRoutesTest (note: until the library routes are removed); StopRouteTest |
| C6 | Send only what monitoring needs | built | constraints.md C6 | CollectorStateTests.test_targets_exist_before_any_ping; DemoNoIoTest |
| C7 | Collect no Wi-Fi identity or hardware address | built | constraints.md C7 | LiveNetmonTests.test_adapter_counters_have_documented_keys |
| C8 | Unknown is null, never a guess | built | constraints.md C8 | MetricValuesTest; AppTest.test_a_failing_gpu_read_is_null_not_an_older_reading |
| C9 | Demo mode never changes real mode or real settings | built | constraints.md C9 | DemoThresholdFileTest |
| C10 | Server data reaches the page only as text | built | constraints.md C10 | HelloAndPageTest.test_the_page_has_the_badge_text_and_the_title_suffix; review |
| C11 | Nothing slow blocks the event loop | built | constraints.md C11 | ReplayTest.test_full_hour_replay_never_blocks_the_loop_for_fifty_ms; ClientQueueTest |
| C12 | History is bounded and in memory; one file is written | built | constraints.md C12 | TtlStoreTests; EngineRetentionTest; SaveConfigTest |
| C13 | Never present a guess as a cause | built | constraints.md C13 | DiagnosisTests.test_missing_stats_never_trigger_a_rule |
| C14 | Nothing personal or specific to one PC in the repository | built | constraints.md C14 | HelloAndPageTest.test_the_info_texts_no_longer_describe_one_computer; review |

## Objectives
| Id | Statement or pointer | Status | Source | Verified by |
|---|---|---|---|---|
| G1 | Light beside a game | built | objectives.md G1 | by hand (testing.md, Overhead budget) |
| G2 | Fresh data | built | objectives.md G2 | AppTest.test_interval_change_takes_effect_at_once |
| G3 | Slow parts never stall the stream | built | objectives.md G3 | AppTest.test_gpu_stall_keeps_the_stream_on_time_and_reuses_the_last_reading; AppTest.test_gpu_hang_keeps_the_stream_flowing_and_goes_null_after_about_two_seconds; ClientQueueTest |
| G4 | The last hour is there | built | objectives.md G4 | TtlStoreTests; SessionTest.test_full_hour_history_arrives_intact |
| G5 | One problem, one event | built | objectives.md G5 | EngineHysteresisAndMergeTest |
| G6 | Honest output | built | objectives.md G6 | MetricValuesTest; DiagnosisTests (note: C8, C13) |
| G7 | Pointer: objectives.md G7 | built | objectives.md G7; D24 | by hand (testing.md, Browser checklist) |
| G8 | Fast page | built | objectives.md G8 | by hand (testing.md, Browser checklist) |
| G9 | No setup burden | built | objectives.md G9 | ScriptRunTests.test_not_elevated_exits_3_with_instructions; review (note: C1, C2) |
| G10 | Anyone can try it | built | objectives.md G10 | DemoShapeTest; by hand (testing.md, Container tests) |
| G11 | Arrange the dashboard | decided | objectives.md G11; D30 | review (note: LayoutScriptTest is removed with the layout) |

## Non-goals
| Id | Statement or pointer | Status | Source | Verified by |
|---|---|---|---|---|
| NG1 | FPS or frame times | built | objectives.md non-goals; C3 | review |
| NG2 | CPU temperature | decided | objectives.md non-goals; D27 | review |
| NG3 | Integrated GPUs, other GPU vendors, a second GPU | built | objectives.md non-goals | review |
| NG4 | History on disk or long-term logs | built | objectives.md non-goals; C12 | review |
| NG5 | Remote or LAN access, many PCs | built | objectives.md non-goals; C4 | review |
| NG6 | Finding the match server inside the monitor | built | objectives.md non-goals; D19 | review |
| NG7 | Fixing lag or changing system settings | built | objectives.md non-goals | review |
| NG8 | Stress testing or benchmarking | built | objectives.md non-goals | review |
| NG9 | Real monitoring from a container or on Linux | built | objectives.md non-goals; D17 | review |
| NG10 | Pointer: objectives.md NG10 | decided | objectives.md non-goals; D30 | review |
| NG11 | Keeping or syncing layouts on the server | decided | objectives.md non-goals; D30 | review |

## Protocol
| Id | Statement or pointer | Status | Source | Verified by |
|---|---|---|---|---|
| RQ-PROTO-01 | Message types and their order on connect and in live traffic | built | protocol.md, "Connection order" and "Server to client" | SessionTest; HelloAndPageTest |
| RQ-PROTO-02 | The monitor's own page can stop it with the same clean stop as Ctrl+C; never while it listens on all interfaces | built | D35; protocol.md, "HTTP routes" | StopRouteTest; StopFromPageAppTest; StopControlsTest; DemoProcessTest.test_stop_from_the_page_ends_the_process_cleanly; DemoProcessTest.test_refused_stop_requests_leave_the_monitor_running; RealInstallerTest.test_e5_the_start_link_starts_the_monitor (GitHub-hosted runner); by hand (testing.md, Browser checklist) |

## Limits
| Id | Statement or pointer | Status | Source | Verified by |
|---|---|---|---|---|
| RQ-LIM-01 | One event per episode: hold, clear margin, merge window, null rules | built | limits.md, "How a value becomes an event" and "Special cases"; D11 | EngineHysteresisAndMergeTest; EngineNullAndGapTest |
| RQ-LIM-02 | A changed limit re-judges the stored hour | built | limits.md, "Replay after a change"; D12 | ReplayTest |
| RQ-LIM-03 | The CPU temperature limit exists, enabled, with low confidence | decided | limits.md, defaults; D31 | planned: tests/test_thresholds.py (note: GuardTest, ConstantsTest) |

## Lag check
| Id | Statement or pointer | Status | Source | Verified by |
|---|---|---|---|---|
| RQ-LAG-01 | No CPU heat-throttling finding | decided | diagnosis.md; D31 | planned: tests/test_store_diagnosis.py |

## Data
| Id | Statement or pointer | Status | Source | Verified by |
|---|---|---|---|---|
| RQ-DATA-01 | The page shows one reading from the PC's firmware thermal zone, read without admin rights and without a driver; it is null when Windows gives no value | decided | data-sources.md; D27; C2, C8, C13 | planned: tests/test_cpu_gpu.py |

## Dashboard
| Id | Statement or pointer | Status | Source | Verified by |
|---|---|---|---|---|
| RQ-DASH-01 | Pointer: dashboard.md, sound rule | built | dashboard.md, sound rule | by hand (testing.md, Browser checklist) |
| RQ-DASH-02 | Pointer: dashboard.md, demo badge | built | dashboard.md, demo badge | HelloAndPageTest; by hand (testing.md, Browser checklist) |
| RQ-DASH-03 | The live row is sorted by criticality; a downward move waits a fixed hold in sample time; a drag sets the rank | decided | D29 | planned: tests/page_logic.test.js |
| RQ-DASH-04 | Fixed sections; no drawers or tabs | decided | D29 | planned: tests/page_logic.test.js |
| RQ-DASH-05 | Theme and style toggles, saved per viewer | decided | D29 | planned: tests/page_logic.test.js |
| RQ-DASH-06 | The pixel style uses one bundled open-license font served by the monitor | decided | D28 | planned: tests/test_server.py |
| RQ-DASH-07 | The GPU temperature tile warns from an open limit event or a finding, never from a value | decided | dashboard.md, hard rule 5 | planned: tests/page_logic.test.js |

## Demo
| Id | Statement or pointer | Status | Source | Verified by |
|---|---|---|---|---|
| RQ-DEMO-01 | Pointer: constraints.md C6 and C9 (demo mode) | built | constraints.md C6, C9 | DemoNoIoTest; DemoThresholdFileTest |

## MCP
| Id | Statement or pointer | Status | Source | Verified by |
|---|---|---|---|---|
| RQ-MCP-01 | Read-only: after the connection opens, the MCP server sends the monitor no text or binary message (only WebSocket control frames) and writes no value or file | decided | D32 | planned: lrm_mcp/tests/test_guard.py |
| RQ-MCP-02 | Private by default: no device name, address or local path in MCP output unless a call asks for it | decided | D32; C14 | planned: lrm_mcp/tests/test_privacy.py |
| RQ-MCP-03 | stdio only: the MCP server starts with the assistant and opens no listening port | decided | D32; C4, C5 | planned: lrm_mcp/tests/test_adapter.py |
| RQ-MCP-04 | With the monitor down no value is served; with the monitor silent the result is marked stale; reconnection follows the page's schedule | proposed | constraints.md C8; protocol.md, "What the page does as a client" | planned: lrm_mcp/tests/test_state.py |

## Operations
| Id | Statement or pointer | Status | Source | Verified by |
|---|---|---|---|---|
| RQ-OPS-01 | A change to a requirement is specified before it merges: the ids it touches, the tests it names and the documents it changes | decided | D33; change-guide.md, spec checklist | review; planned: devtools/test_harness_check.py |
