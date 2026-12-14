# Objectives

## Purpose
Help a person find where game lag probably comes from: this PC, the local link (Wi-Fi or cable), the internet
path, or the match server. It shows readings live and for the last hour, marks limit crossings, and gives a
hedged plain-language summary.

## Who it is for
- A person playing online games on a Windows PC who wants a light monitor running beside the game.
- People and AI assistants who change the code.

GPU values need an NVIDIA card. Without one the `gpu` section is `null` and the rest works.

## Goals
| Id | Goal | Measurable target | How it is checked |
|---|---|---|---|
| G1 | Light beside a game | Under 1 % of total CPU and under 150 MB RAM with a full hour stored | By hand ([testing](testing.md#overhead-budget)); the monitor also runs below normal priority |
| G2 | Fresh data | A sample every 250 to 1000 ms (default 500); an interval change applies at once | `AppTest.test_interval_change_takes_effect_at_once`, `HelperTest.test_check_interval_range_and_type` |
| G3 | Slow parts never stall the stream | A tick waits at most 30 ms for the GPU; a GPU value over 2 s old is not reused; a stuck client is dropped | The GPU stall and hang tests in `AppTest`; `ClientQueueTest` |
| G4 | The last hour is there | 3600 s of samples, restored after a page reload (a monitor restart clears it) | `TtlStoreTests`, `SessionTest.test_full_hour_history_arrives_intact` |
| G5 | One problem, one event | Hold, hysteresis and merging; a limit change re-judges the hour and the replay never blocks the loop for 50 ms | `EngineHysteresisAndMergeTest`, `ReplayTest.test_full_hour_replay_never_blocks_the_loop_for_fifty_ms` |
| G6 | Honest output | Unreadable values are `null`; findings never claim a certain cause | Rules C8 and C13 in [constraints](constraints.md) |
| G7 | Readable and well distributed from 375 px to large monitors | No page text under 13 px (the "i" in an info button and the count beside a pin are 12 px); in windows at least 1800 px wide and 950 px high (for example 1920x950) the default layout shows the toolbar, tiles, latency, lag check and events in the first screen; smaller windows and the rest may need vertical scrolling ([D24](decisions.md#d24-vertical-scrolling-is-allowed-large-screens-get-bigger-charts)); no sideways scroll at 375 px | By hand, in a browser |
| G8 | Fast page | With a full hour and about 500 events: median full redraw under 25 ms, median pointer repaint under 8 ms | By hand, in a browser |
| G9 | No setup burden | No packages to install, no admin rights | Rules C1 and C2 |
| G10 | Anyone can try it | `--demo` shows made-up data on Windows and Linux; the container runs it | `tests/test_demo.py`; [container tests](testing.md#container-tests) |
| G11 | Arrange the dashboard | From 1200 px, blocks move and resize by mouse or keys, locked until asked; the arrangement is kept in that browser | `LayoutScriptTest` for reading and saving; by hand for the rest |

## Non-goals, and why
| Not a goal | Why | Id |
|---|---|---|
| FPS or frame times | Needs tools that hook or trace the game (rule C3) | NG1 |
| CPU temperature | Windows does not expose it reliably without admin rights and a third-party driver | NG2 |
| Integrated GPUs, other GPU vendors, a second GPU | Only NVML device 0 is read; this keeps sampling small and cheap | NG3 |
| History on disk or long-term logs | Memory only (rule C12): simpler, no disk load, nothing left behind | NG4 |
| Remote or LAN access, many PCs | There is no login; the server stays on loopback (rule C4) | NG5 |
| Finding the match server inside the monitor | Windows hides UDP peer addresses without admin rights; that is the optional tool's job | NG6 |
| Fixing lag or changing system settings | The monitor observes. It lowers its own priority and writes its own limits file, nothing else | NG7 |
| Stress testing or benchmarking | It must not compete with the game | NG8 |
| Real monitoring from a container or on Linux | A Linux container cannot see the Windows PC's values. Docker is for the demo and the tests; real mode off Windows exits with a message | NG9 |
| Moving blocks below 1200 px | Narrow windows keep the fixed CSS layout, built for them | NG10 |
| Keeping or syncing layouts on the server | A layout is a per-viewer choice, so it stays in the browser | NG11 |

## How to judge whether a change belongs
Answer in order. A "no" to 1 to 4 means the change does not belong as designed.

1. Does it help answer "where is the lag from?", or make that answer easier to trust?
2. Does it keep every rule in [constraints](constraints.md)?
3. Does it stay within the overhead budget (G1) and keep slow work off the event loop?
4. Can it say "unknown" when it cannot read or judge something?
5. Can it be tested without a game running (fake collectors, pure functions)? If not, say what stays unverified.
6. Does its text claim only what the evidence shows?
7. Is it worth the extra space on the default page, where the lower charts already need scrolling (G7)?

Something that needs admin rights or captures traffic can only be a separate, optional tool that the user
starts knowingly, like `tools/find_game_server.py`. It must still keep rule C3. Ask the owner first.
