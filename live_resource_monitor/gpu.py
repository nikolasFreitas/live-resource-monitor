"""GPU collector: NVIDIA NVML through ctypes.

nvml.dll is loaded by full path only (never searched on PATH or in the current
directory). No processes are spawned. Every NVML call is independent: a call that
fails only makes its own keys None.
"""

import ctypes
import os
from ctypes import POINTER, byref, c_char, c_char_p, c_int, c_uint, c_ulonglong, c_void_p

NVML_SUCCESS = 0
NVML_TEMPERATURE_GPU = 0
NVML_CLOCK_SM = 1
NVML_CLOCK_MEM = 2
NVML_PSTATE_UNKNOWN = 32
_MIB = 1024 * 1024

DEFAULT_LIBRARY = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvml.dll")

SAMPLE_KEYS = (
    "util_pct",
    "mem_util_pct",
    "vram_used_mb",
    "vram_total_mb",
    "temp_c",
    "power_w",
    "power_limit_w",
    "clock_mhz",
    "mem_clock_mhz",
    "pstate",
    "throttle_raw",
    "throttle",
)

_THROTTLE_NAMES = {
    0x1: "idle",
    0x2: "app_clocks",
    0x4: "power_cap",
    0x8: "hw_slowdown",
    0x10: "sync_boost",
    0x20: "sw_thermal",
    0x40: "hw_thermal",
    0x80: "power_brake",
    0x100: "display_clocks",
    0x400: "reliability",
}


def _to_mib(num_bytes):
    """Bytes to whole MiB, rounded to nearest (nvidia-smi reports MiB the same way)."""
    return (int(num_bytes) + _MIB // 2) // _MIB


def plausible_power(power_w: float | None, power_limit_w: float | None) -> float | None:
    """Return power_w unless it cannot be physical for this GPU, then None.

    The ceiling is max(400, 2 x power limit) watts; with no limit known it is 400 W.
    """
    if power_w is None:
        return None
    ceiling = 400.0 if power_limit_w is None else max(400.0, 2.0 * power_limit_w)
    if power_w > ceiling:
        return None
    return power_w


def decode_throttle(raw: int) -> list[str]:
    """Decode a clocks-throttle bitmask (uint64) into names, low bit first."""
    value = int(raw) & ((1 << 64) - 1)
    names = []
    for bit in range(64):
        mask = 1 << bit
        if value & mask:
            names.append(_THROTTLE_NAMES.get(mask, "unknown_0x%x" % mask))
    return names


class _Utilization(ctypes.Structure):
    _fields_ = [("gpu", c_uint), ("memory", c_uint)]


class _MemoryV2(ctypes.Structure):
    _fields_ = [
        ("version", c_uint),
        ("total", c_ulonglong),
        ("reserved", c_ulonglong),
        ("free", c_ulonglong),
        ("used", c_ulonglong),
    ]


class _Memory(ctypes.Structure):
    _fields_ = [("total", c_ulonglong), ("free", c_ulonglong), ("used", c_ulonglong)]


_MEMORY_V2_VERSION = ctypes.sizeof(_MemoryV2) | (2 << 24)

# name -> (argtypes, restype); every NVML function returns nvmlReturn_t (int)
_SIGNATURES = {
    "nvmlInit_v2": ([], c_int),
    "nvmlShutdown": ([], c_int),
    "nvmlDeviceGetHandleByIndex_v2": ([c_uint, POINTER(c_void_p)], c_int),
    "nvmlDeviceGetName": ([c_void_p, c_char_p, c_uint], c_int),
    "nvmlSystemGetDriverVersion": ([c_char_p, c_uint], c_int),
    "nvmlDeviceGetUtilizationRates": ([c_void_p, POINTER(_Utilization)], c_int),
    "nvmlDeviceGetMemoryInfo_v2": ([c_void_p, POINTER(_MemoryV2)], c_int),
    "nvmlDeviceGetMemoryInfo": ([c_void_p, POINTER(_Memory)], c_int),
    "nvmlDeviceGetTemperature": ([c_void_p, c_int, POINTER(c_uint)], c_int),
    "nvmlDeviceGetPowerUsage": ([c_void_p, POINTER(c_uint)], c_int),
    "nvmlDeviceGetEnforcedPowerLimit": ([c_void_p, POINTER(c_uint)], c_int),
    "nvmlDeviceGetClockInfo": ([c_void_p, c_int, POINTER(c_uint)], c_int),
    "nvmlDeviceGetPerformanceState": ([c_void_p, POINTER(c_int)], c_int),
    "nvmlDeviceGetCurrentClocksThrottleReasons": ([c_void_p, POINTER(c_ulonglong)], c_int),
}


def _bind(lib):
    functions = {}
    for name, (argtypes, restype) in _SIGNATURES.items():
        try:
            fn = getattr(lib, name)
        except AttributeError:
            continue  # not exported by this driver: calls to it report failure
        fn.argtypes = argtypes
        fn.restype = restype
        functions[name] = fn
    return functions


class GpuCollector:
    def __init__(self, library_path: str | None = None) -> None:
        self.available = False
        self._functions = {}
        self._handle = None
        self._initialized = False
        self._info = {"name": None, "driver": None}
        try:
            path = DEFAULT_LIBRARY if library_path is None else library_path
            if os.path.isabs(path):  # full path only
                self._functions = _bind(ctypes.WinDLL(path))
                self.available = self._start()
        except Exception:
            self.available = False
        if not self.available:
            self._shutdown()

    def info(self) -> dict:
        return dict(self._info)

    def sample(self) -> dict | None:
        if not self.available:
            return None
        handle = self._handle
        out = dict.fromkeys(SAMPLE_KEYS)

        util = _Utilization()
        if self._call("nvmlDeviceGetUtilizationRates", handle, byref(util)):
            out["util_pct"] = int(util.gpu)
            out["mem_util_pct"] = int(util.memory)

        used, total = self._memory(handle)
        if total is not None:
            out["vram_total_mb"] = _to_mib(total)
        if used is not None:
            out["vram_used_mb"] = _to_mib(used)

        temp = c_uint()
        if self._call("nvmlDeviceGetTemperature", handle, NVML_TEMPERATURE_GPU, byref(temp)):
            out["temp_c"] = int(temp.value)

        power_limit = self._watts(handle, "nvmlDeviceGetEnforcedPowerLimit")
        out["power_limit_w"] = power_limit
        out["power_w"] = plausible_power(self._watts(handle, "nvmlDeviceGetPowerUsage"), power_limit)
        out["clock_mhz"] = self._clock(handle, NVML_CLOCK_SM)
        out["mem_clock_mhz"] = self._clock(handle, NVML_CLOCK_MEM)

        pstate = c_int()
        if self._call("nvmlDeviceGetPerformanceState", handle, byref(pstate)):
            if pstate.value != NVML_PSTATE_UNKNOWN:
                out["pstate"] = int(pstate.value)

        raw = c_ulonglong()
        if self._call("nvmlDeviceGetCurrentClocksThrottleReasons", handle, byref(raw)):
            out["throttle_raw"] = int(raw.value)
            out["throttle"] = decode_throttle(raw.value)
        return out

    def close(self) -> None:
        self._shutdown()

    # -- internals -------------------------------------------------------

    def _call(self, name, *args):
        fn = self._functions.get(name)
        if fn is None:
            return False
        try:
            return fn(*args) == NVML_SUCCESS
        except Exception:
            return False

    def _start(self):
        if not self._call("nvmlInit_v2"):
            return False
        self._initialized = True
        handle = c_void_p()
        if not self._call("nvmlDeviceGetHandleByIndex_v2", 0, byref(handle)) or not handle.value:
            return False
        self._handle = handle.value
        self._info = {"name": self._read_name(), "driver": self._read_driver()}
        return True

    def _read_name(self):
        buf = (c_char * 96)()
        if not self._call("nvmlDeviceGetName", self._handle, buf, 96):
            return None
        return buf.value.decode("utf-8", "replace").strip() or None

    def _read_driver(self):
        buf = (c_char * 80)()
        if not self._call("nvmlSystemGetDriverVersion", buf, 80):
            return None
        return buf.value.decode("utf-8", "replace").strip() or None

    def _memory(self, handle):
        """Return (used_bytes, total_bytes) or (None, None); v2 first, then v1."""
        mem = _MemoryV2()
        mem.version = _MEMORY_V2_VERSION
        if self._call("nvmlDeviceGetMemoryInfo_v2", handle, byref(mem)):
            return int(mem.used), int(mem.total)
        legacy = _Memory()
        if self._call("nvmlDeviceGetMemoryInfo", handle, byref(legacy)):
            return int(legacy.used), int(legacy.total)
        return None, None

    def _watts(self, handle, name):
        milliwatts = c_uint()
        if self._call(name, handle, byref(milliwatts)):
            return round(milliwatts.value / 1000.0, 1)
        return None

    def _clock(self, handle, clock_type):
        mhz = c_uint()
        if self._call("nvmlDeviceGetClockInfo", handle, clock_type, byref(mhz)):
            return int(mhz.value)
        return None

    def _shutdown(self):
        if self._initialized:
            self._initialized = False
            self._call("nvmlShutdown")  # nothing useful to do with a failure at shutdown
        self._handle = None
        self.available = False
