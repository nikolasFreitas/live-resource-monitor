"""Plain-English findings for the last 30 s of monitor samples. Pure Python, no I/O.

diagnose() only reads its input and never raises on missing data. A missing metric is None:
it never triggers a rule and is never counted as 0. Titles say "likely" or "points to",
because pings and counters are evidence, not proof.
"""

import math
from collections.abc import Callable
from typing import cast

BAD = "bad"
WARN = "warn"
OK = "ok"
INFO = "info"

MIN_PING_N = 20  # pings in a target's window before the target is judged
MIN_GAME_PING_N = 8  # pings before "does not answer ping" (N9) can fire
MIN_PC_SAMPLES = 4  # samples that have a value before a PC rule may fire
BUSY_UTIL_PCT = 30  # P2 counts a sample only when the GPU is at least this busy

_LEVEL_RANK = {BAD: 0, WARN: 1, OK: 2, INFO: 3}
_SEVERITY = {OK: 0, WARN: 1, BAD: 2}
_HW_THROTTLE = ("hw_thermal", "hw_slowdown", "power_brake")
_SW_THROTTLE = ("sw_thermal",)
_ERROR_KEYS = ("in_errors", "in_discards", "out_errors", "out_discards")


# ------------------------------------------------------------ safe accessors


def _num(value):
    """The value if it is a finite int or float (bool excluded), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _dict(value):
    return value if isinstance(value, dict) else {}


def _net_of(sample):
    net = _dict(sample).get("net")
    return net if isinstance(net, dict) else None


def _net_field(sample, key):
    return _dict(_net_of(sample)).get(key)


def _section_field(sample, section, key):
    return _dict(_dict(sample).get(section)).get(key)


def _values(rows, getter):
    """Numbers that getter(row) gives, skipping the rows where the value is missing."""
    found = []
    for row in rows:
        value = _num(getter(row))
        if value is not None:
            found.append(value)
    return found


def _mean(values):
    return math.fsum(values) / len(values) if values else None


def _mean_if_enough(values):
    """Mean of at least MIN_PC_SAMPLES values, else None."""
    return _mean(values) if len(values) >= MIN_PC_SAMPLES else None


def _at_least(value, limit):
    return value is not None and value >= limit


def _fmt(value, digits=1):
    number = _num(value)
    if number is None:
        return "n/a"
    if isinstance(number, int):
        return str(number)
    return f"{number:.{digits}f}"


def _finding(level, area, title, detail, action=""):
    return {"level": level, "area": area, "title": title, "detail": detail, "action": action}


def _any_named(entries, names):
    return any(isinstance(entry, str) and entry in names for entry in entries)


def _flag_temp_text(temps):
    """Mean temperature of the flagged samples as detail text; empty when none is known."""
    known = [temp for temp in temps if temp is not None]
    if not known:
        return ""
    return f", mean GPU temperature {_fmt(_mean(known))} C in those samples"


# ------------------------------------------------------------ ping health


def _spread(target):
    """p95 minus median in ms, or None if either is missing."""
    p95 = _num(_dict(target).get("p95_ms"))
    median = _num(_dict(target).get("median_ms"))
    if p95 is None or median is None:
        return None
    return p95 - median


def _judge(target, remote):
    """BAD, WARN or OK for a ping target; None if it is missing or has fewer than 20 pings."""
    if not isinstance(target, dict):
        return None
    n = _num(target.get("n"))
    if n is None or n < MIN_PING_N:
        return None
    loss = _num(target.get("loss_pct"))
    jitter = _num(target.get("jitter_ms"))
    spikes = _num(target.get("spikes"))
    if remote:
        spread = _spread(target)
        bad = ((loss, 5), (spread, 60), (jitter, 25), (spikes, 5))
        warn = ((loss, 1.5), (spread, 25), (jitter, 10), (spikes, 2))
    else:
        p95 = _num(target.get("p95_ms"))
        bad = ((loss, 5), (p95, 50), (jitter, 20), (spikes, 5))
        warn = ((loss, 1.5), (p95, 20), (jitter, 8), (spikes, 2))
    if any(_at_least(value, limit) for value, limit in bad):
        return BAD
    if any(_at_least(value, limit) for value, limit in warn):
        return WARN
    return OK


def _internet(cloudflare, google):
    """The milder of the judged anchors (ok < warn < bad); None when neither is judged."""
    judged = [health for health in (cloudflare, google) if health is not None]
    # judged holds only OK, WARN or BAD (from _judge), all keys of _SEVERITY. The cast fixes .get's typing only.
    return min(judged, key=cast("Callable[[str], int]", _SEVERITY.get)) if judged else None


def _troubled(health):
    return health in (WARN, BAD)


def _describe(name, target, remote):
    if not isinstance(target, dict):
        return f"{name} not measured"
    if _judge(target, remote) is None:
        return f"{name} not judged yet (n {_fmt(target.get('n'), 0)})"
    parts = [f"p95 {_fmt(target.get('p95_ms'))} ms", f"median {_fmt(target.get('median_ms'))} ms"]
    if remote:
        parts.append(f"p95 minus median {_fmt(_spread(target))} ms")
    parts += [
        f"jitter {_fmt(target.get('jitter_ms'))} ms",
        f"loss {_fmt(target.get('loss_pct'))} %",
        f"spikes {_fmt(target.get('spikes'), 0)}",
        f"n {_fmt(target.get('n'), 0)}",
    ]
    return f"{name}: " + ", ".join(parts)


# ------------------------------------------------------------ network rules


def _network_rules(rows, net):
    """Rules N2-N15 on the latest network sample. N12, N14 and N15 also read every row.

    Returns (findings, enough). enough means router or internet health is known, or N2 fired.
    """
    out = []
    targets = _dict(net.get("targets"))
    router_t = targets.get("router")
    cloudflare_t = targets.get("cloudflare")
    google_t = targets.get("google")
    game_t = targets.get("game")
    router = _judge(router_t, remote=False)
    cloudflare = _judge(cloudflare_t, remote=True)
    google = _judge(google_t, remote=True)
    internet = _internet(cloudflare, google)
    game = _judge(game_t, remote=True)
    wifi = _dict(net.get("wifi"))
    link_area = "wifi" if net.get("wifi") is not None else "link"

    # N2: no route to a router
    no_router = not isinstance(router_t, dict)
    if no_router:
        out.append(_finding(
            BAD, "link", "No route to the router, possibly disconnected",
            "No gateway to the router was found in the routing table, so the router ping is "
            "not measured. The PC may be disconnected.",
            "Check the cable or Wi-Fi connection, then reconnect.",
        ))

    # N3, N4, N5: router troubled
    n4 = False
    if _troubled(router):
        if _troubled(internet):
            out.append(_finding(
                router, link_area, "Delay likely starts between this PC and the router",
                f"{_describe('Router', router_t, False)}. The delay starts between this PC and "
                "the router, so no separate internet finding is given.",
                "Check the Wi-Fi link or cable to the router; move closer or use a cable.",
            ))
        elif internet == OK:
            n4 = True
            out.append(_finding(
                INFO, link_area, "Router answers unevenly, but traffic through it is fine",
                f"{_describe('Router', router_t, False)}. Internet pings are fine. Routers often "
                "give pings low priority, so this alone is not proof of lag.",
                "Act only if lag persists; a cable can confirm it.",
            ))
        else:
            out.append(_finding(
                router, link_area, "Router ping is uneven; internet not judged yet",
                f"{_describe('Router', router_t, False)}. Internet pings have too few results to "
                "judge, so it is not known whether the delay goes past the router.",
                "Wait 30 s and check again; use a cable if it persists.",
            ))

    # N6: router fine or not judged, internet troubled
    if not _troubled(router) and _troubled(internet):
        out.append(_finding(
            internet, "internet", "Trouble likely past the router: ISP or internet",
            "The router is not the problem. "
            f"{_describe('Cloudflare', cloudflare_t, True)}. {_describe('Google', google_t, True)}. "
            "The trouble appears after the router.",
            "Restart the modem and router; if it persists, contact the ISP.",
        ))

    # N7: one test server irregular, the other fine
    if (_troubled(cloudflare) and google == OK) or (_troubled(google) and cloudflare == OK):
        if _troubled(cloudflare):
            odd, odd_t, fine, fine_t = "Cloudflare", cloudflare_t, "Google", google_t
        else:
            odd, odd_t, fine, fine_t = "Google", google_t, "Cloudflare", cloudflare_t
        out.append(_finding(
            INFO, "internet", "One test server is irregular, probably not your connection",
            f"{_describe(odd, odd_t, True)}. {_describe(fine, fine_t, True)}. "
            "This points to that one test server.",
            "",
        ))

    # N8: no match server
    if not isinstance(game_t, dict):
        out.append(_finding(
            INFO, "server", "Match server not set, so its ping is not measured",
            "No match server IP is set, so the game server is not pinged and its ping is not "
            "part of this diagnosis.",
            "Enter the match server IP address in the monitor.",
        ))

    # N9: match server does not answer ping at all
    game_n = _num(_dict(game_t).get("n"))
    game_loss = _num(_dict(game_t).get("loss_pct"))
    n9 = game_n is not None and game_n >= MIN_GAME_PING_N and game_loss == 100
    if n9:
        out.append(_finding(
            INFO, "server", "Match server does not answer ping",
            f"No reply to {_fmt(game_n, 0)} pings from the match server ({_fmt(game_loss)} % loss). "
            "Many game servers block ping, so this alone is not lag.",
            "",
        ))

    # N10: delay on the way to the match server or at it
    if (not n9 and _troubled(game) and internet == OK
            and (not _troubled(router) or n4)):
        out.append(_finding(
            game, "server", "Delay likely on the way to the match server or at it",
            f"{_describe('Match server', game_t, True)}. Internet pings are fine, so the delay is "
            "likely on the way to the server or at the server.",
            "Try another server region, if the game lets you choose.",
        ))

    # N11: high base ping to the match server
    game_median = _num(_dict(game_t).get("median_ms"))
    if not n9 and game is not None and _at_least(game_median, 80):
        out.append(_finding(
            WARN, "server", "High base ping to the match server",
            f"Median ping to the match server is {_fmt(game_median)} ms (warn at 80 ms). "
            "Base delay is high before any spikes are counted.",
            "Choose a closer server region if the game allows it.",
        ))

    # N12: heavy traffic (mean over the samples that have the value)
    down = _mean(_values(rows, lambda s: _net_field(s, "down_mbps")))
    up = _mean(_values(rows, lambda s: _net_field(s, "up_mbps")))
    if _at_least(down, 25) or _at_least(up, 5):
        measured = (f"Mean download {_fmt(down)} Mbps and upload {_fmt(up)} Mbps "
                    "over the last 30 s.")
        counted = _troubled(internet) or (_troubled(router) and internet != OK)
        if counted:
            level = BAD if BAD in (internet, router) else WARN
            out.append(_finding(
                level, "bandwidth", "Heavy traffic while ping is uneven; may add delay",
                f"{measured} Router or internet ping is troubled, and heavy traffic can add to it.",
                "Pause downloads, updates and streams during play.",
            ))
        else:
            out.append(_finding(
                INFO, "bandwidth", "Heavy traffic on the link; ping not affected so far",
                f"{measured} Ping is not troubled so far; heavy traffic can still add lag later.",
            ))

    # N13: latest Wi-Fi signal
    signal = _num(wifi.get("signal_pct"))
    if signal is not None and signal < 50:
        if signal < 30:
            out.append(_finding(
                BAD, "wifi", "Wi-Fi signal very weak; a likely source of lag",
                f"Latest Wi-Fi signal {_fmt(signal, 0)} % (bad below 30 %). A weak signal often "
                "means lost packets and retries.",
                "Move closer to the router, or use a cable.",
            ))
        else:
            out.append(_finding(
                WARN, "wifi", "Wi-Fi signal is low; can add lag and drops",
                f"Latest Wi-Fi signal {_fmt(signal, 0)} % (warn below 50 %).",
                "Move closer to the router, or use a cable.",
            ))

    # N14: adapter errors and discards, summed over all samples (missing terms are skipped)
    errors = sum(sum(_values(rows, lambda s, k=key: _net_field(s, k))) for key in _ERROR_KEYS)
    if errors >= 20:
        out.append(_finding(
            WARN, "link", "Network adapter counted errors or discarded packets",
            f"Errors and discards summed over the last 30 s: {errors} (warn at 20). Dropped or "
            "corrupted packets can cause lag.",
            "Check the cable or Wi-Fi link; update the network adapter driver.",
        ))

    # N15: TCP re-sends
    tcp = _mean(_values(rows, lambda s: _net_field(s, "tcp_retrans_per_s")))
    if _at_least(tcp, 20):
        out.append(_finding(
            INFO, "link", "Windows is often re-sending TCP data",
            f"Mean TCP re-sends {_fmt(tcp)} per second over the last 30 s (threshold 20). "
            "Re-sends can mean packet loss on the link.",
            "",
        ))

    enough = router is not None or internet is not None or no_router
    return out, enough


# ------------------------------------------------------------ PC rules


def _pc_rules(rows):
    out = []

    # P1: video memory
    ratios = []
    for row in rows:
        used = _num(_section_field(row, "gpu", "vram_used_mb"))
        total = _num(_section_field(row, "gpu", "vram_total_mb"))
        if used is not None and total is not None and total > 0:
            ratios.append(used / total)
    vram = _mean_if_enough(ratios)
    if _at_least(vram, 0.93):
        out.append(_finding(
            WARN, "pc_gpu", "GPU video memory nearly full",
            f"Mean video memory use {_fmt(vram * 100)} % of total over {len(ratios)} samples "
            "(warn at 93 %). Nearly full video memory can cause stutter.",
            "Lower texture quality in the game.",
        ))
    elif _at_least(vram, 0.85):
        out.append(_finding(
            INFO, "pc_gpu", "GPU video memory fairly full",
            f"Mean video memory use {_fmt(vram * 100)} % of total over {len(ratios)} samples "
            "(info at 85 %). Nearly full video memory can cause stutter.",
            "Lower texture quality if stutter appears.",
        ))

    # P2: throttle reasons over busy samples only: throttle is a list and util_pct is at least
    # BUSY_UTIL_PCT. An idle GPU can report sw_thermal in every sample, so idle samples count
    # neither in the numerator nor in the 20 % denominator.
    busy = []  # (flags, temp_c or None) for each busy sample
    for row in rows:
        flags = _section_field(row, "gpu", "throttle")
        util = _num(_section_field(row, "gpu", "util_pct"))
        if isinstance(flags, (list, tuple)) and _at_least(util, BUSY_UTIL_PCT):
            busy.append((flags, _num(_section_field(row, "gpu", "temp_c"))))
    p2_fired = False
    if len(busy) >= MIN_PC_SAMPLES:
        count = len(busy)
        hw_temps = [temp for flags, temp in busy if _any_named(flags, _HW_THROTTLE)]
        sw_temps = [temp for flags, temp in busy if _any_named(flags, _SW_THROTTLE)]
        hw, sw = len(hw_temps), len(sw_temps)
        if hw * 5 >= count:  # at least 20 % of busy samples
            p2_fired = True
            out.append(_finding(
                BAD, "pc_gpu", "GPU hardware slowdown or thermal throttling",
                f"Hardware slowdown, thermal or power brake was active in {hw} of {count} busy "
                f"samples ({_fmt(100.0 * hw / count, 0)} %){_flag_temp_text(hw_temps)}. "
                "The GPU clocks down, which can cause stutter.",
                "Check GPU fans, case airflow and power cables.",
            ))
        elif sw * 5 >= count:  # at least 20 % of busy samples
            p2_fired = True
            out.append(_finding(
                WARN, "pc_gpu", "GPU reports a software thermal limit while busy",
                f"Software thermal limit was active in {sw} of {count} busy samples "
                f"({_fmt(100.0 * sw / count, 0)} %){_flag_temp_text(sw_temps)}. This can lower "
                "clocks. On laptops the limit may come from the platform, not only GPU temperature.",
                "Check cooling and the Windows power mode while the flag is on.",
            ))

    # P3: GPU temperature, only when P2 gave nothing
    temps = _values(rows, lambda s: _section_field(s, "gpu", "temp_c"))
    temp = _mean_if_enough(temps)
    if not p2_fired and _at_least(temp, 87):
        out.append(_finding(
            WARN, "pc_gpu", "GPU runs hot on average",
            f"Mean GPU temperature {_fmt(temp)} C over {len(temps)} samples (warn at 87 C). "
            "Heat can lead to clock cuts.",
            "Improve case airflow; clean the GPU fans and dust filters.",
        ))

    # P4: GPU load
    utils = _values(rows, lambda s: _section_field(s, "gpu", "util_pct"))
    util = _mean_if_enough(utils)
    if _at_least(util, 97):
        out.append(_finding(
            INFO, "pc_gpu", "GPU fully busy on average",
            f"Mean GPU use {_fmt(util)} % over {len(utils)} samples (info at 97 %). This is normal "
            "with an uncapped frame rate; a frame-rate cap can reduce input delay.",
            "Try capping the frame rate a little below the refresh rate.",
        ))

    # P5: CPU load
    cpu_totals = _values(rows, lambda s: _section_field(s, "cpu", "total"))
    cpu = _mean_if_enough(cpu_totals)
    if _at_least(cpu, 85):
        out.append(_finding(
            WARN, "pc_cpu", "CPU busy on average",
            f"Mean CPU use {_fmt(cpu)} % over {len(cpu_totals)} samples (warn at 85 %). A busy "
            "CPU can add frame-time spikes.",
            "Close background apps and check what uses the CPU.",
        ))

    # P6: DPC time
    dpcs = _values(rows, lambda s: _section_field(s, "cpu", "dpc_pct"))
    dpc = _mean_if_enough(dpcs)
    if _at_least(dpc, 2.0):
        out.append(_finding(
            WARN, "pc_cpu", "Driver interrupt work (DPC) is high",
            f"Mean DPC time {_fmt(dpc)} % over {len(dpcs)} samples (warn at 2.0 %). Driver "
            "interrupt work can cause stutter.",
            "Update the network, audio and GPU drivers.",
        ))

    # P7: RAM use
    rams = _values(rows, lambda s: _section_field(s, "cpu", "ram_pct"))
    ram = _mean_if_enough(rams)
    if _at_least(ram, 92):
        out.append(_finding(
            WARN, "pc_memory", "Memory nearly full on average",
            f"Mean RAM use {_fmt(ram)} % over {len(rams)} samples (warn at 92 %). Running out of "
            "RAM can cause stutter.",
            "Close memory-heavy apps.",
        ))
    elif _at_least(ram, 85):
        out.append(_finding(
            INFO, "pc_memory", "Memory fairly full on average",
            f"Mean RAM use {_fmt(ram)} % over {len(rams)} samples (info at 85 %).",
            "",
        ))
    return out


# ------------------------------------------------------------ overall


def _p95_part(name, target):
    if not isinstance(target, dict):
        return f"{name} not measured"
    value = _num(target.get("p95_ms"))
    return f"{name} p95 {_fmt(value)} ms" if value is not None else f"{name} p95 n/a"


def _ok_finding(net):
    targets = _dict(net.get("targets"))
    game_t = targets.get("game")
    checked = ("router and internet ping, adapter errors, TCP re-sends, bandwidth, "
               "Wi-Fi signal (if on Wi-Fi), GPU and CPU load, GPU memory and heat, DPC and memory")
    not_checked = "in-game frame times"
    if _judge(game_t, remote=True) is not None:
        checked += ", match server ping"
    else:
        reason = "not set" if not isinstance(game_t, dict) else "too few pings"
        not_checked += f", and the match server ping (not judged: {reason})"
    detail = (
        f"Checked: {checked}. Ping p95 values: {_p95_part('router', targets.get('router'))}, "
        f"{_p95_part('cloudflare', targets.get('cloudflare'))}, "
        f"{_p95_part('google', targets.get('google'))}, "
        f"{_p95_part('match server', game_t)}. Not checked: {not_checked}."
    )
    return _finding(OK, "overall", "No problem found in the last 30 s", detail, "")


def _collecting_finding(rows):
    return _finding(
        INFO, "data", "Collecting data",
        f"Samples so far: {len(rows)}. A ping target is judged once it has at least 20 pings in "
        "the 30 s window, so the network checks wait for that.",
        "",
    )


def diagnose(samples: list[dict]) -> list[dict]:
    """Findings for the samples of the last 30 s, oldest first. Sorted bad, warn, ok, info."""
    rows = list(samples) if isinstance(samples, (list, tuple)) else []
    latest_net = _net_of(rows[-1]) if rows else None
    no_network_data = bool(rows) and latest_net is None  # N1

    findings = []
    enough = False
    if no_network_data:
        findings.append(_finding(
            INFO, "data", "Network data unavailable",
            "The latest sample has no network data, so the ping, link and Wi-Fi checks were "
            "skipped.",
            "Make sure the network monitor is running, then wait for the next sample.",
        ))
    elif latest_net is not None:
        network_findings, enough = _network_rules(rows, latest_net)
        findings.extend(network_findings)

    findings.extend(_pc_rules(rows))

    if not no_network_data:  # N1 already says why there is no network verdict
        if not enough:
            findings.append(_collecting_finding(rows))
        elif not any(f["level"] in (BAD, WARN) for f in findings):
            findings.append(_ok_finding(latest_net))

    findings.sort(key=lambda f: _LEVEL_RANK[f["level"]])  # stable
    return findings
