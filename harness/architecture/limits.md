# Limits and events

`live_resource_monitor/thresholds.py` holds ids, defaults, validation, storage and `ThresholdEngine`. The engine
never reads a clock: all times are sample times. `live_resource_monitor/app.py` runs it and replays it. These
editable limits are **not** the lag check's thresholds ([diagnosis](diagnosis.md)).

## How a value becomes an event
| `direction` | Past the limit | Cleared |
|---|---|---|
| `above` | `crit` if value >= critical; else `warn` if value >= warn | value <= warn - clear margin |
| `below` | `crit` if value <= critical; else `warn` if value <= warn | value >= warn + clear margin |
| `drop` | `warn` if value < warn, and the GPU was busy before; never `crit` | value >= warn + clear margin |

Between "past" and "cleared" lies the band: not past, not cleared.

1. **Hold (`for_s`).** The first past-limit sample starts a pending run. The event opens once the run has lasted
   `for_s` seconds (0 opens at once). Any sample that is not past the limit, band included, ends the run.
2. **Opening.** `start` is the start of the run. The level is `crit` if any sample in the run was. `limit` is the
   limit of that level. `peak` and `peak_t` are the most extreme value and its time.
3. **While open.** `warn` can rise to `crit` (and `limit` changes); it never falls back. The band keeps the event
   open.
4. **Closing and merge window.** The value must stay cleared for 3000 ms (`MERGE_MS`) without a past-limit or
   band sample. `end` is the **last past-limit time**, not the time of closing. A value that returns inside the
   window continues the same event.

## Special cases
| Case | Behaviour |
|---|---|
| Value is `null` | More than 2 s after the last value, a pending run ends. More than 10 s after it, an open event closes |
| Samples more than 10 s apart, or time back more than 5 s | All events close; pending runs and the busy window are forgotten |
| Time back 5 s or less | The sample is judged at the previous time |
| `gpu_drop` busy test | Needed only to **start** a run: at least 4 GPU load values in the 5 s before, with median >= 50. Not tested again while the run or event lasts |
| `gpu_drop` with a hold | Going from busy to an idle menu for longer than the hold records one event; menus, loading and frame caps can trigger it |
| Disabled limit | Not judged |
| Peak grows while open | The event is returned again at most once per 1000 ms of sample time; the closing copy has the final peak |
| Retention | Closed events go an hour after `end`. Above 1000 events the oldest closed ones go. Open events are never dropped |
| Ids | Start at 1 in every new engine, so they are not stable across replay or restart |

## Defaults
| id | direction | warn | critical | hold s | clear margin | enabled |
|---|---|---|---|---|---|---|
| `ping_router` | above | 20 | 50 | 0 | 5 | true |
| `ping_internet` | above | 40 | 80 | 0 | 5 | true |
| `ping_game` | above | 100 | 150 | 0 | 10 | true |
| `jitter_internet` | above | 20 | 30 | 10 | 3 | true |
| `loss_internet` | above | 1.5 | 5 | 0 | 0.5 | true |
| `loss_game` | above | 1.5 | 5 | 0 | 0.5 | true |
| `wifi_signal` | below | 66 | 50 | 10 | 3 | true |
| `gpu_temp` | above | 83 | 87 | 10 | 3 | true |
| `vram_pct` | above | 93 | 97 | 10 | 3 | true |
| `gpu_drop` | drop | 25 | null | 0 | 10 | true |
| `cpu_total` | above | 80 | 90 | 10 | 5 | true |
| `ram_pct` | above | 92 | 96 | 30 | 3 | true |
| `dpc_pct` | above | 2 | 5 | 10 | 0.5 | true |
| `up_mbps` | above | 20 | null | 10 | 5 | false |
| `down_mbps` | above | 100 | null | 10 | 10 | false |

The source is `_SPEC`. The order matters: it sets the order of `METRICS`, of the editor rows and of the stored
replay tuples. `tests/fixtures/approved_limits.json` mirrors ids, order, labels, units, ranges, defaults and the
JSON number types; `ConstantsTest` compares them.

## What each limit judges
`metric_values(sample)` must return every id (`GuardTest`); a missing input gives `null`, never 0. "Anchors" are
the `cloudflare` and `google` targets. "Judged" means `n` is at least 20
([sample shape](data-sources.md#ping-target-object)).

| Input from the sample | Limit id | Unit | Allowed warn and critical |
|---|---|---|---|
| `targets.router.rtt_ms` | `ping_router` | ms | 0 to 1000 |
| Lower `rtt_ms` of the two anchors | `ping_internet` | ms | 0 to 1000 |
| `targets.game.rtt_ms` | `ping_game` | ms | 0 to 1000 |
| Lower `jitter_ms` of the judged anchors | `jitter_internet` | ms | 0 to 500 |
| Lower `loss_pct` of the judged anchors | `loss_internet` | % | 0 to 100 |
| Game `loss_pct` if judged; `null` at 100 (server ignores ping) | `loss_game` | % | 0 to 100 |
| `wifi.signal_pct` | `wifi_signal` | % | 0 to 100 |
| `gpu.temp_c` | `gpu_temp` | C | 30 to 110 |
| `vram_used_mb` / `vram_total_mb` x 100 | `vram_pct` | % | 0 to 100 |
| `gpu.util_pct` | `gpu_drop` | % | 0 to 100 |
| `cpu.total` | `cpu_total` | % | 0 to 100 |
| `cpu.ram_pct` | `ram_pct` | % | 0 to 100 |
| `cpu.dpc_pct` | `dpc_pct` | % | 0 to 100 |
| `net.up_mbps`, `net.down_mbps` | `up_mbps`, `down_mbps` | Mbps | 0 to 10000 |

## Settings and validation
`apply_changes(config, changes)` returns a new config or raises `ValueError`. One bad field, unknown id or
unknown key rejects everything.

| Key | Rule |
|---|---|
| `enabled` | Boolean |
| `warn` | Finite number within the id's range |
| `crit` | Number within the range, or `null` |
| `for_s` | 0 to 60 |
| `clear_margin` | 0 to (max - min) of the range |
| Order | `above`: critical > warn or `null`. `below`: critical < warn or `null`. `drop`: critical must be `null` |

`limitErrors` in the page repeats these rules. Change both together.

## Saved file
```json
{"version": 1, "metrics": {"ping_router": {"enabled": true, "warn": 20, "crit": 50, "for_s": 0, "clear_margin": 5}}}
```

- Path (`_config_path_for`): `--config PATH`, else `thresholds.json` in the project folder. It is user data, not
  source. With `--demo` and no `--config` there is no file: limits stay in memory.
- `load_config` never raises or writes. A missing file gives the defaults silently. An unreadable file, one over
  64 KiB, invalid JSON, a wrong version or no `metrics` object gives all defaults and a warning.
- A valid file is merged over the defaults id by id. An unknown or invalid entry keeps that default and is named
  in the warning. A UTF-8 byte order mark is accepted.
- `save_config` writes a temporary file in the same folder, then `os.replace`. No `fsync` (a flush could stall the
  loop). It saves the **whole** config, every id.
- So after one save, **a new default in the code does not reach that user** until Reset. And a save after a load
  warning replaces the faulty file.

## Replay after a change
1. `_adopt_thresholds` sets the new config (a new `hello` shows it at once), saves it and starts `_replay`.
2. A new engine is fed the stored `_values` in slices of at most 500 samples or 10 ms, yielding between slices.
3. It catches up with samples that arrived meanwhile, then replaces the live engine with no `await` between the
   last check and the swap. Until then the old engine keeps judging and sending events.
4. All clients get `thresholds`, then `events` with `reset: true`.

A newer change cancels a running replay. If a replay fails, it is logged, nothing is broadcast and the old engine
stays, although the new config was already adopted.

## Who uses events
- The page: limit lines, pins, event list, tile tags and sound ([dashboard](dashboard.md)).
- The lag check: one finding per id with an open or recently ended event ([diagnosis](diagnosis.md)).

## Why these defaults, and how sure we are
"Published" means outside guidance was read when the default was chosen. None of the values has been validated
as a predictor of game lag, and the sources were not rechecked for this document.

| Ids | Basis and reason | Confidence |
|---|---|---|
| `ping_game` | Published consumer gaming guidance: around 100 ms is noticeable, over 150 ms is frequent lag | Medium; depends on the game |
| `wifi_signal` | Microsoft documents quality as linear from -100 to -50 dBm. 66 % is about -67 dBm (a common enterprise design minimum), 50 % about -75 dBm | Medium; driver mapping can differ |
| `cpu_total` | Warn follows Microsoft's sustained multiprocessor "investigate" level; critical is our own step | Medium for warn, low for critical; a total can hide one full thread |
| `jitter_internet` | Published voice-call guidance (about 20 and 30 ms) | Low to medium: ping variation is not voice jitter |
| `loss_internet`, `loss_game` | Our judgement. Voice limits (under 1 %) are too strict here: in a full window of about 120 pings, one loss is about 0.8 % and stays quiet, two (about 1.7 %) warn | Low to medium |
| `ping_router`, `ping_internet` | Our judgement: clearly above a healthy local link or nearby anchor | Low; depends on the connection |
| `gpu_temp` | Our judgement. The real slowdown point differs between cards; check your card's | Low |
| `vram_pct`, `ram_pct`, `dpc_pct` | Our judgement. Warn levels match lag-check rules P1, P7 and P6 | Low |
| `gpu_drop` | Our judgement: from busy to under 25 % can line up with a stutter; harmless causes look the same | Low |
| `up_mbps`, `down_mbps` | Placeholders, disabled: a useful value depends on the user's line | None |
