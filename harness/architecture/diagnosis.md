# Lag check

`diagnose(samples)` in `live_resource_monitor/diagnosis.py` turns the last 30 s of samples (oldest first) into
findings. It is pure and never changes its input. A `null` metric never triggers a rule and is never counted as
0. A missing network section, router target or match server is itself reported (N1, N2, N8). The app recomputes
the findings at most once per second and sends the latest with each `sample`
([finding format](protocol.md#sample)). They are not stored, so past verdicts cannot be replayed.

Its thresholds are fixed constants in that file. **Editing limits in the page does not change these rules**, and
changing a default limit does not either. Only the limit findings below follow the user's limits.

## Ping health (`_judge`)
A target is judged only with `n` >= 20. Any one trigger is enough. "Spread" is p95 minus median.

| Health | Internet anchors and game server | Router |
|---|---|---|
| `bad` | loss >= 5 %, spread >= 60 ms, jitter >= 25 ms or spikes >= 5 | loss >= 5 %, p95 >= 50 ms, jitter >= 20 ms or spikes >= 5 |
| `warn` | loss >= 1.5 %, spread >= 25 ms, jitter >= 10 ms or spikes >= 2 | loss >= 1.5 %, p95 >= 20 ms, jitter >= 8 ms or spikes >= 2 |
| `ok` | otherwise | otherwise |

Remote targets use spread, so a steady but high ping is not "troubled" (for the game server, N11 covers that).
"Internet" health is the **milder** of the judged anchors. "Troubled" means `warn` or `bad`.

## Network rules
They read the latest sample's `net` (its ping statistics already cover 30 s). N12, N14 and N15 also use every
sample in the window.

| Rule | Looks at | Concludes (level, area) |
|---|---|---|
| N1 | Latest sample has no `net` | Network data unavailable (`info`, `data`). Other network rules and the overall finding are skipped |
| N2 | No router target | No route to the router, possibly disconnected (`bad`, `link`) |
| N3 | Router and internet troubled | Delay likely starts between PC and router (router's level; `wifi` or `link`). No separate internet finding |
| N4 | Router troubled, internet `ok` | Router answers unevenly but traffic is fine (`info`) |
| N5 | Router troubled, internet not judged | Router uneven, internet unknown (router's level) |
| N6 | Router not troubled or not judged, internet troubled | Trouble likely past the router: ISP or internet (internet's level, `internet`) |
| N7 | One anchor troubled, the other `ok` | That test server is irregular, probably not your connection (`info`, `internet`) |
| N8 | No game target | Match server not set (`info`, `server`) |
| N9 | Game `n` >= 8 and loss 100 % | Server does not answer ping; many block it (`info`, `server`). Suppresses N10 and N11 |
| N10 | Game troubled, internet `ok`, router not troubled (or only the N4 case) | Delay likely on the way to the server or at it (game's level, `server`) |
| N11 | Game judged, median >= 80 ms | High base ping (`warn`, `server`) |
| N12 | Window mean download >= 25 or upload >= 5 Mbps | Heavy traffic (`bandwidth`). `bad` or `warn` if the internet is troubled, or the router is while internet is not `ok` (`bad` if either is bad); else `info` |
| N13 | Latest Wi-Fi signal | Under 30 %: `bad`. Under 50 %: `warn` (`wifi`) |
| N14 | Errors plus discards summed over the window >= 20 | Adapter errors (`warn`, `link`) |
| N15 | Window mean TCP re-sends >= 20 per second | Windows is often re-sending TCP data (`info`, `link`) |

In N3 to N5 the area is `wifi` when the latest sample has a `wifi` object, else `link`. N2, N14 and N15 always
use `link`.

## PC rules
Each needs at least 4 samples that have the value. All except P2 use means over the window.

| Rule | Looks at | Concludes |
|---|---|---|
| P1 | Mean video memory ratio | >= 93 %: `warn`; else >= 85 %: `info` (`pc_gpu`) |
| P2 | Throttle flags in **busy** samples only (`util_pct` >= 30, at least 4) | `hw_thermal`, `hw_slowdown` or `power_brake` in at least 20 %: `bad`. Else `sw_thermal` in at least 20 %: `warn` (`pc_gpu`) |
| P3 | Mean GPU temperature (all samples), only if P2 said nothing | >= 87 C: `warn` (`pc_gpu`) |
| P4 | Mean GPU load | >= 97 %: `info`; normal with uncapped frame rate (`pc_gpu`) |
| P5 | Mean CPU total | >= 85 %: `warn` (`pc_cpu`) |
| P6 | Mean DPC time | >= 2.0 %: `warn` (`pc_cpu`) |
| P7 | Mean RAM use | >= 92 %: `warn`; else >= 85 %: `info` (`pc_memory`) |

## Overall finding
Not added when N1 fired. Otherwise:
- If neither router nor internet health is known and N2 did not fire: "Collecting data" (`info`). Only the latest
  sample counts. An empty input gives just this finding.
- Else, if no finding is `bad` or `warn`: "No problem found in the last 30 s" (`ok`, `overall`). Its detail lists
  what was checked and not checked, and says when the match server was not judged. `info` findings can stand
  beside it.

## Limit findings (added by the app)
`_with_limit_findings` adds one finding for each limit id with an event that is open or ended within 30 s.

- Level `bad` if any of those events is critical, else `warn`. Title "Limit crossed: <label>". No action text.
- Detail: worst peak, the limit (critical if reached), event count and the latest start time (PC local time).
  `gpu_drop` adds that menus, loading screens and Alt-Tab can also cause a drop.
- Area comes from `_LIMIT_AREA`; `ping_router` uses `wifi` or `link`. **Every other id needs an entry.** A
  missing one raises inside `_with_limit_findings`: it is logged once and **all** limit findings are dropped
  while that id has a recent event.
- `GuardTest.test_every_metric_but_ping_router_has_a_lag_area_and_no_area_names_an_unknown_id` (in
  `tests/test_thresholds.py`) fails if an entry is missing or names an unknown id.
- When any limit finding is added, the `ok` finding is removed.

## Ordering
Findings are sorted `bad`, `warn`, `ok`, `info` with a stable sort. Within a level the order is N rules, PC
rules, overall; limit findings come after the other findings of their level, in `METRICS` order. The page shows
the list as received; `ok` and `info` rows start collapsed.

## What it cannot know
- FPS, frame times, stutter inside the game, or when lag was actually noticed.
- What happens to the game's own packets. Pings are a stand-in, and TCP re-sends and adapter counters say little
  about UDP game traffic.
- Anything about a server that ignores ping, or one whose address was not entered.
- Which program uses the bandwidth, CPU or memory.
- CPU temperature, or trouble on a GPU it does not read.
- Whether two things that happen together are cause and effect. Short problems can be averaged away by the 30 s
  window, or fall between samples.

"No problem found" means only that these checks found nothing.

## Changing a rule
Edit `live_resource_monitor/diagnosis.py` and its boundary tests in `DiagnosisTests`
(`tests/test_store_diagnosis.py`). Keep wording hedged ([constraints](constraints.md) C13). Update this page and,
if the meaning changed, the `lagcheck` text in the page. If P1, P6 or P7 move, check the matching default limits.
