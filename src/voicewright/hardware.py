"""Local hardware detection for model recommendations. Nothing leaves the PC.

Tiers
-----
``small``  fewer than 8 cores or under 16 GB RAM and no usable GPU
``large``  8 GB+ VRAM (NVIDIA/AMD) or Apple Silicon with 16 GB+, or a strong CPU
"""
from __future__ import annotations

import ctypes
import logging
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Hardware:
    cpu_cores: int
    ram_gb: float
    gpu_vendor: str      # "nvidia" | "amd" | "apple" | ""
    gpu_name: str
    vram_gb: float
    cuda: bool

    @property
    def tier(self) -> str:
        if self.gpu_vendor in ("nvidia", "amd") and self.vram_gb >= 8:
            return "large"
        if self.gpu_vendor == "apple" and self.ram_gb >= 16:
            return "large"
        if self.cpu_cores >= 8 and self.ram_gb >= 16:
            return "large"
        return "small"

    def summary(self) -> str:
        gpu = f"{self.gpu_name} ({self.vram_gb:.0f} GB)" if self.gpu_vendor else "keine GPU erkannt"
        return f"{self.cpu_cores} Kerne, {self.ram_gb:.0f} GB RAM, {gpu}"


def _ram_gb() -> float:
    try:
        if sys.platform.startswith("linux"):
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) / 1024 / 1024
        if sys.platform.startswith("win"):
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))  # type: ignore[attr-defined]
            return stat.ullTotalPhys / 1024 ** 3
        if sys.platform == "darwin":
            out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=2)
            return int(out.stdout.strip()) / 1024 ** 3
    except Exception as exc:  # noqa: BLE001
        log.debug("RAM detection failed: %s", exc)
    return 8.0


def _nvidia() -> tuple[str, float]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return "", 0.0
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=3)
        line = out.stdout.strip().splitlines()[0]
        name, mem = [p.strip() for p in line.split(",")[:2]]
        return name, float(mem) / 1024
    except Exception as exc:  # noqa: BLE001
        log.debug("nvidia-smi failed: %s", exc)
        return "", 0.0


def _amd() -> tuple[str, float]:
    if not sys.platform.startswith("linux"):
        return "", 0.0
    best = 0.0
    for card in Path("/sys/class/drm").glob("card*/device"):
        try:
            if (card / "vendor").read_text().strip() != "0x1002":
                continue
            total = int((card / "mem_info_vram_total").read_text().strip())
            best = max(best, total / 1024 ** 3)
        except (OSError, ValueError):
            continue
    return ("AMD GPU", best) if best >= 1 else ("", 0.0)


def _cuda() -> bool:
    try:
        import ctranslate2  # type: ignore
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:  # noqa: BLE001
        return False


@lru_cache(maxsize=1)
def detect() -> Hardware:
    cores = os.cpu_count() or 4
    ram = _ram_gb()
    vendor, name, vram = "", "", 0.0
    n_name, n_vram = _nvidia()
    if n_name:
        vendor, name, vram = "nvidia", n_name, n_vram
    else:
        a_name, a_vram = _amd()
        if a_name:
            vendor, name, vram = "amd", a_name, a_vram
        elif sys.platform == "darwin" and platform.machine() == "arm64":
            vendor, name, vram = "apple", "Apple Silicon", ram
    hw = Hardware(cores, ram, vendor, name, vram, _cuda() if vendor == "nvidia" else False)
    log.info("Hardware: %s (tier %s)", hw.summary(), hw.tier)
    return hw


def llama_gpu_layers(hw: Hardware, model_mb: int, setting: str | int = "auto") -> int:
    """How many layers llama.cpp should offload. 0 = CPU only."""
    if setting != "auto":
        try:
            return int(setting)
        except (TypeError, ValueError):
            return 0
    if hw.gpu_vendor == "apple":
        return 99
    if hw.gpu_vendor in ("nvidia", "amd") and hw.vram_gb * 1024 > model_mb * 1.4 + 512:
        return 99
    return 0
