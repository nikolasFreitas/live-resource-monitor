"""CPU collector: busy %, DPC and interrupt share, effective clock and RAM.

Windows only, standard library only (ctypes, winreg). Uses NtQuerySystemInformation,
PDH, kernel32 and the registry directly. No processes are spawned and no process
handles are opened.
"""

import ctypes
import math
import os
import winreg
from ctypes import wintypes

_SYSTEM32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
_GIB = 1024 ** 3

# ------------------------------------------------------------------ ntdll

SYSTEM_PROCESSOR_PERFORMANCE_INFORMATION = 8


class _ProcessorPerformance(ctypes.Structure):
    _fields_ = [
        ("IdleTime", ctypes.c_longlong),
        ("KernelTime", ctypes.c_longlong),
        ("UserTime", ctypes.c_longlong),
        ("DpcTime", ctypes.c_longlong),
        ("InterruptTime", ctypes.c_longlong),
        ("InterruptCount", ctypes.c_ulong),
    ]


_PROCESSOR_PERFORMANCE_SIZE = 48

_ntdll = ctypes.WinDLL(os.path.join(_SYSTEM32, "ntdll.dll"))
_NtQuerySystemInformation = _ntdll.NtQuerySystemInformation
_NtQuerySystemInformation.argtypes = [
    ctypes.c_ulong,
    ctypes.c_void_p,
    ctypes.c_ulong,
    ctypes.POINTER(ctypes.c_ulong),
]
_NtQuerySystemInformation.restype = ctypes.c_long  # NTSTATUS, 0 = success

# ------------------------------------------------------------------ pdh

PDH_FMT_DOUBLE = 0x00000200
PDH_FMT_NOCAP100 = 0x00008000
PDH_CSTATUS_VALID_DATA = 0
PDH_CSTATUS_NEW_DATA = 1
_PERF_PATH = r"\Processor Information(_Total)\% Processor Performance"
_NOMINAL_PATH = r"\Processor Information(_Total)\Processor Frequency"
_BASE_PATH = r"\Processor Information(0,0)\Processor Frequency"


class _PdhValue(ctypes.Union):
    _fields_ = [
        ("longValue", ctypes.c_long),
        ("doubleValue", ctypes.c_double),
        ("largeValue", ctypes.c_longlong),
        ("AnsiStringValue", ctypes.c_void_p),
        ("WideStringValue", ctypes.c_void_p),
    ]


class _PdhFmtCounterValue(ctypes.Structure):
    _fields_ = [
        ("CStatus", ctypes.c_ulong),
        ("value", _PdhValue),
    ]


_pdh = ctypes.WinDLL(os.path.join(_SYSTEM32, "pdh.dll"))

_PdhOpenQueryW = _pdh.PdhOpenQueryW
_PdhOpenQueryW.argtypes = [ctypes.c_wchar_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
_PdhOpenQueryW.restype = ctypes.c_long  # PDH_STATUS, 0 = ERROR_SUCCESS

_PdhAddEnglishCounterW = _pdh.PdhAddEnglishCounterW
_PdhAddEnglishCounterW.argtypes = [
    ctypes.c_void_p,
    ctypes.c_wchar_p,
    ctypes.c_size_t,
    ctypes.POINTER(ctypes.c_void_p),
]
_PdhAddEnglishCounterW.restype = ctypes.c_long

_PdhCollectQueryData = _pdh.PdhCollectQueryData
_PdhCollectQueryData.argtypes = [ctypes.c_void_p]
_PdhCollectQueryData.restype = ctypes.c_long

_PdhGetFormattedCounterValue = _pdh.PdhGetFormattedCounterValue
_PdhGetFormattedCounterValue.argtypes = [
    ctypes.c_void_p,
    ctypes.c_ulong,
    ctypes.POINTER(ctypes.c_ulong),
    ctypes.POINTER(_PdhFmtCounterValue),
]
_PdhGetFormattedCounterValue.restype = ctypes.c_long

_PdhCloseQuery = _pdh.PdhCloseQuery
_PdhCloseQuery.argtypes = [ctypes.c_void_p]
_PdhCloseQuery.restype = ctypes.c_long

# ---------------------------------------------------------------- kernel32


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


_kernel32 = ctypes.WinDLL(os.path.join(_SYSTEM32, "kernel32.dll"), use_last_error=True)
_GlobalMemoryStatusEx = _kernel32.GlobalMemoryStatusEx
_GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MemoryStatusEx)]
_GlobalMemoryStatusEx.restype = wintypes.BOOL

# ------------------------------------------------------------ pure helpers


def _pct(part, whole, digits):
    value = part * 100.0 / whole
    return round(min(100.0, max(0.0, value)), digits)


def _unavailable_load(count):
    return {"total": None, "cores": [None] * count, "dpc_pct": None, "irq_pct": None}


def compute_load(prev: list | None, cur: list | None) -> dict:
    """Busy %, DPC % and IRQ % between two snapshots.

    A snapshot is a list of (idle, kernel, user, dpc, irq) tuples, one per logical
    processor, in 100 ns units. KernelTime already includes IdleTime, so
    total = kernel + user and busy = total - idle.

    Returns a dict with keys total, cores, dpc_pct, irq_pct. Anything that cannot be
    computed is None. A counter that went backwards makes the whole snapshot unusable.
    """
    count = len(cur) if cur else 0
    if not prev or not cur or len(prev) != len(cur):
        return _unavailable_load(count)

    totals = []
    idles = []
    dpcs = []
    irqs = []
    for before, after in zip(prev, cur, strict=True):
        d_idle = after[0] - before[0]
        d_total = (after[1] + after[2]) - (before[1] + before[2])
        d_dpc = after[3] - before[3]
        d_irq = after[4] - before[4]
        if min(d_idle, d_total, d_dpc, d_irq) < 0:
            return _unavailable_load(count)
        totals.append(d_total)
        idles.append(min(d_idle, d_total))  # clamp jitter where idle > total
        dpcs.append(d_dpc)
        irqs.append(d_irq)

    grand_total = sum(totals)
    if grand_total == 0:
        return _unavailable_load(count)

    cores = []
    for d_total, d_idle in zip(totals, idles, strict=True):
        if d_total == 0:
            cores.append(0.0)
        else:
            cores.append(_pct(d_total - d_idle, d_total, 1))

    busy = grand_total - sum(idles)
    return {
        "total": _pct(busy, grand_total, 1),
        "cores": cores,
        "dpc_pct": _pct(sum(dpcs), grand_total, 2),
        "irq_pct": _pct(sum(irqs), grand_total, 2),
    }


def effective_mhz(nominal_mhz, perf_pct):
    """Effective clock in whole MHz: nominal MHz x % Processor Performance / 100.

    Returns None when either input is missing, not finite, or not positive.
    """
    if nominal_mhz is None or perf_pct is None:
        return None
    if not (math.isfinite(nominal_mhz) and math.isfinite(perf_pct)):
        return None
    if nominal_mhz <= 0 or perf_pct <= 0:
        return None
    return int(round(nominal_mhz * perf_pct / 100.0))


# ------------------------------------------------------------- readers


def _read_cpu_name():
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            raw, _kind = winreg.QueryValueEx(key, "ProcessorNameString")
    except OSError:
        return None
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def _formatted_double(counter, fmt):
    """Return the counter's formatted double value, or None on any PDH failure."""
    value = _PdhFmtCounterValue()
    counter_type = ctypes.c_ulong(0)
    status = _PdhGetFormattedCounterValue(counter, fmt, ctypes.byref(counter_type), ctypes.byref(value))
    if status != 0 or value.CStatus not in (PDH_CSTATUS_VALID_DATA, PDH_CSTATUS_NEW_DATA):
        return None
    number = value.value.doubleValue
    return number if math.isfinite(number) else None


def _whole_mhz(value):
    if value is None or value <= 0:
        return None
    return int(round(value))


def _read_ram():
    """Return (used_gb, total_gb, used_pct) or (None, None, None)."""
    mem = _MemoryStatusEx()
    mem.dwLength = ctypes.sizeof(_MemoryStatusEx)
    if not _GlobalMemoryStatusEx(ctypes.byref(mem)):
        return None, None, None
    total = int(mem.ullTotalPhys)
    if total <= 0:
        return None, None, None
    used = min(max(total - int(mem.ullAvailPhys), 0), total)
    return round(used / _GIB, 2), round(total / _GIB, 2), round(used * 100.0 / total, 1)


class CpuCollector:
    def __init__(self) -> None:
        self._logical = os.cpu_count() or 0
        self._name = _read_cpu_name()
        self._base_mhz = None
        self._query = None
        self._perf_counter = None
        self._nominal_counter = None
        self._open_frequency_counters()
        self._prev = self._read_snapshot()  # baseline for the first sample()

    def info(self) -> dict:
        return {"name": self._name, "logical": self._logical, "base_mhz": self._base_mhz}

    def sample(self) -> dict:
        snapshot = self._read_snapshot()
        if snapshot is not None and self._prev is not None:
            load = compute_load(self._prev, snapshot)
        else:
            load = _unavailable_load(self._logical)
        self._prev = snapshot  # None after a failed read, so no stale baseline is reused
        ram_used, ram_total, ram_pct = _read_ram()
        return {
            "total": load["total"],
            "cores": load["cores"],
            "dpc_pct": load["dpc_pct"],
            "irq_pct": load["irq_pct"],
            "freq_mhz": self._read_frequency(),
            "ram_used_gb": ram_used,
            "ram_total_gb": ram_total,
            "ram_pct": ram_pct,
        }

    def close(self) -> None:
        if self._query is not None:
            _PdhCloseQuery(self._query)  # nothing useful to do with a failure at close time
            self._query = None
            self._perf_counter = None
            self._nominal_counter = None

    # -- internals -------------------------------------------------------

    def _read_snapshot(self):
        count = self._logical
        if count <= 0 or ctypes.sizeof(_ProcessorPerformance) != _PROCESSOR_PERFORMANCE_SIZE:
            return None
        buf = (_ProcessorPerformance * count)()
        returned = ctypes.c_ulong(0)
        status = _NtQuerySystemInformation(
            SYSTEM_PROCESSOR_PERFORMANCE_INFORMATION,
            buf,
            ctypes.sizeof(buf),
            ctypes.byref(returned),
        )
        if status != 0 or returned.value < ctypes.sizeof(buf):
            return None
        return [
            (p.IdleTime, p.KernelTime, p.UserTime, p.DpcTime, p.InterruptTime)
            for p in buf
        ]

    def _open_frequency_counters(self):
        query = ctypes.c_void_p()
        if _PdhOpenQueryW(None, 0, ctypes.byref(query)) != 0:
            return
        counters = []
        for path in (_PERF_PATH, _NOMINAL_PATH, _BASE_PATH):
            counter = ctypes.c_void_p()
            if _PdhAddEnglishCounterW(query, path, 0, ctypes.byref(counter)) != 0 or not counter.value:
                _PdhCloseQuery(query)
                return
            counters.append(counter.value)
        if _PdhCollectQueryData(query) != 0:
            _PdhCloseQuery(query)
            return
        self._query = query.value
        self._perf_counter, self._nominal_counter, base_counter = counters
        self._base_mhz = _whole_mhz(_formatted_double(base_counter, PDH_FMT_DOUBLE))

    def _read_frequency(self):
        if self._query is None:
            return None
        if _PdhCollectQueryData(self._query) != 0:  # fresh data for this sample
            return None
        nominal = _formatted_double(self._nominal_counter, PDH_FMT_DOUBLE)
        perf = _formatted_double(self._perf_counter, PDH_FMT_DOUBLE | PDH_FMT_NOCAP100)
        return effective_mhz(nominal, perf)
