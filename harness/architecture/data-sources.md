# Data sources, sample shape and gotchas

One sample is `{"t", "cpu", "gpu", "net"}`. `t` is the PC's wall clock in whole milliseconds since 1970. A
section is `null` when its collector raised; `gpu` is also `null` without NVML or without a usable reading
([overview](overview.md#runtime-model)). Non-finite numbers become `null`. The demo collectors must produce the
same keys and types ([demo gotchas](#demo-collectors)). The sources below are those of real mode.

## `cpu` (`CpuCollector.sample`)
| Field | Unit | Source | `null` when |
|---|---|---|---|
| `total` | % busy, all logical processors | `NtQuerySystemInformation` (processor performance), change since last call | Read failed, no baseline, a counter went backwards, or nothing elapsed |
| `cores` | List of % per logical processor | Same | Each entry `null` under the same conditions |
| `dpc_pct`, `irq_pct` | % of all CPU time (DPC, interrupts) | Same | Same |
| `freq_mhz` | MHz, effective clock | PDH `Processor Frequency` x `% Processor Performance` / 100 | PDH failed, or a value is not positive |
| `ram_used_gb`, `ram_total_gb` | GiB (named "gb") | `GlobalMemoryStatusEx` | The call failed (all three RAM fields) |
| `ram_pct` | % of physical memory | Same | Same |

In a valid snapshot, a processor with no elapsed time reads 0.0.

## `gpu` (`GpuCollector.sample`, NVML device 0)
| Field | Unit | NVML call or source |
|---|---|---|
| `util_pct`, `mem_util_pct` | % of time busy (GPU, memory) | `nvmlDeviceGetUtilizationRates` |
| `vram_used_mb`, `vram_total_mb` | MiB, rounded | `nvmlDeviceGetMemoryInfo_v2`, else `nvmlDeviceGetMemoryInfo` |
| `temp_c` | degrees C | `nvmlDeviceGetTemperature` |
| `power_w` | W | `nvmlDeviceGetPowerUsage`, passed through `plausible_power` |
| `power_limit_w` | W, enforced limit | `nvmlDeviceGetEnforcedPowerLimit` |
| `clock_mhz`, `mem_clock_mhz` | MHz (SM, memory) | `nvmlDeviceGetClockInfo` |
| `pstate` | Performance state number | `nvmlDeviceGetPerformanceState`; unknown (32) is `null` |
| `throttle_raw` | Bit mask | `nvmlDeviceGetCurrentClocksThrottleReasons` |
| `throttle` | List of names, low bit first | `decode_throttle` of `throttle_raw` |

Each call is independent: a failed or missing call makes only its own fields `null`. `power_w` is also `null`
when implausible. Throttle names: `idle`, `app_clocks`, `power_cap`, `hw_slowdown`, `sync_boost`, `sw_thermal`,
`hw_thermal`, `power_brake`, `display_clocks`, `reliability`; an unnamed bit is `unknown_0x...`. An empty list
means no reason is active; `null` means not read.

## `net` (`NetworkCollector.sample`)
| Field | Unit | Source | `null` when |
|---|---|---|---|
| `targets.router`, `.cloudflare`, `.google`, `.game` | Object, below | ICMP threads | `router`: no gateway. `game`: none set. The two anchors: never |
| `down_mbps`, `up_mbps` | Mbit/s, all programs, route adapter | `GetIfEntry` octet change | No adapter or baseline, or route just changed |
| `in_errors`, `in_discards`, `out_errors`, `out_discards` | Count **since the previous sample** | `GetIfEntry` | Same |
| `tcp_retrans_per_s` | Segments/s, whole system | `GetTcpStatisticsEx`, IPv4 + IPv6 | Either family unreadable, no baseline, or route just changed |
| `udp_in_errors_per_s` | Errors/s, whole system | `GetUdpStatisticsEx`, IPv4 + IPv6 | Same |
| `wifi` | Object, below | wlanapi | The route adapter is not 802.11 or cannot be read at all |

The adapter and gateway come from `GetBestRoute` toward `1.1.1.1` (rechecked every 5 s; it sends nothing).

### Ping target object
Counts and statistics below cover either "since the previous sample" or "the last 30 s".

| Field | Meaning | `null` when |
|---|---|---|
| `ip` | Target address | Never |
| `rtt_ms` | **Worst** successful round trip since the previous sample | No ping succeeded in that span (also when none finished) |
| `sent`, `lost` | Pings finished and pings lost since the previous sample | Never |
| `n` | Pings in the last 30 s | Never |
| `last_ms` | Newest result in 30 s | It was lost, or `n` is 0 |
| `avg_ms`, `median_ms`, `max_ms`, `p95_ms` | Over successful pings in 30 s; p95 is nearest rank | None succeeded |
| `jitter_ms` | Mean change between consecutive successful pings, 30 s | Fewer than two succeeded |
| `loss_pct` | Lost share of `n` | `n` is 0 |
| `spikes` | Pings above the larger of 2 x median and median + 25 ms | Never (0 if none succeeded) |

### `wifi` object
`signal_pct` (Windows signal quality), `rssi_dbm`, `rx_mbps`, `tx_mbps`, `channel`. On an 802.11 adapter that
cannot be queried or is not connected, the object is present with `null` fields. `rssi_dbm` and `channel` can be
`null` on their own. So `wifi: null` and "Wi-Fi with null fields" mean different things.

## Static facts (`info()`, sent in `hello`, read again for each connection)
| Section | Fields |
|---|---|
| `cpu` | `name` (registry; may be `null`), `logical` (`os.cpu_count()`), `base_mhz` (may be `null`) |
| `gpu` | `name`, `driver` (both `null` without NVML) |
| `net` | `adapter`, `gateway`, `link_mbps` (adapter speed; `null` if unknown or 0), `targets` (four IP strings; `router` and `game` may be `null`) |

Which value each limit judges: [limits](limits.md#what-each-limit-judges).

## Gotchas behind odd-looking code

### Everywhere
- `cpu.sample()` and `net.sample()` report **change since the previous call**, and `net.sample()` empties the
  ping counters (`PingWindow.drain`). Call each once per tick, only from `_tick`. A second caller steals data.
- Every `ctypes` function needs `argtypes` and `restype`. System DLLs are loaded from System32 by full path in the
  package.

### CPU
- `KernelTime` includes idle time: total = kernel + user, busy = total - idle (`compute_load`).
- One counter going backwards voids the whole snapshot. A failed read also drops the baseline.
- The clock uses PDH, not the registry `~MHz` value, which overstated the effective clock by a wide margin on a
  hybrid CPU. `PDH_FMT_NOCAP100` keeps turbo values above 100 %.
- `PdhCollectQueryData` must run before every frequency read, or the counters do not refresh.
  `PdhAddEnglishCounterW` makes counter names work on any Windows language.
- If any of the three counters cannot be added, both `freq_mhz` and `base_mhz` are `null`.

### GPU
- A driver read can occasionally take hundreds of milliseconds, even when idle. Never call it on the loop.
- Some laptop GPUs now and then report an impossible power draw. `plausible_power` drops values above the larger
  of 400 W and twice the enforced limit.
- The enforced power limit can move from moment to moment. Do not assume `power_w` is below it.
- Some laptop GPUs report `sw_thermal` while cool and idle. So the lag check and the page treat thermal and power
  flags as alerts only when `util_pct` is at least 30.
- `nvml.dll` is loaded only from an absolute path, never searched for on `PATH` or the current folder.

### Network
- Adapter counters are 32-bit. `counter_delta` allows one wrap. A counter reset (adapter off and on, sleep) is
  not detected and can give one false spike.
- A lost ping holds its thread for up to 1000 ms. During an outage fewer pings go out, so `loss_pct` understates
  how long it lasted.
- If a ping thread cannot even create its ICMP handle or raises, it records nothing rather than inventing loss.
- Pings and samples are not in step. A sample can have no finished ping: `sent` 0 and `rtt_ms` `null`. That
  means "no new result", not "lost".
- The jitter and loss limits and the lag check's ping health need `n` of at least 20. The ping limits (on
  `rtt_ms`) do not.
- Round-trip times from `IcmpSendEcho` are whole milliseconds.
- A route change creates a new router window, nulls the counter-based fields for that sample and rereads Wi-Fi.
- Routers may answer pings at low priority, and many game servers ignore them. The lag check has rules for both.
- "Internet" uses two anchors so that one irregular server does not blame the connection.
- `link_mbps` comes from `dwSpeed`; on Wi-Fi it can differ from the link speed Windows shows.
- Wi-Fi interfaces are matched to the route adapter by description, else the first connected one is used.
- The struct fields for SSID, BSSID, profile and MAC look unused on purpose. Keep them for the offsets and never
  read them ([constraints](constraints.md) C7).

### Demo collectors
- `live_resource_monitor/demo.py` keeps its own copy of the ping statistics (`_window_stats`), the anchor
  addresses, the ping spacing, the window length and which pings a sample reports. Change them together with
  `netmon.py`.
- `DemoShapeTest` checks the demo against fixed shapes. Only on Windows does it also compare keys and types with
  the real collectors, so a field added to one side alone may pass on Linux.

### Server finder
- Without admin rights Windows does not show the remote addresses of UDP traffic. That is why detection is not
  in the monitor.
- Python's `socket` module has no `RCVALL_IPLEVEL`, so the tool defines it as 3.
