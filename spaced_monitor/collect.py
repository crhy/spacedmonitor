# SPDX-License-Identifier: GPL-3.0-or-later
"""Collectors for CPU, memory, temperatures, fans and uptime."""

from __future__ import annotations

import glob
import json
import math
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional, Tuple


@dataclass
class CpuInfo:
    """CPU model, usage percent, per-core, frequency and temperature."""
    model: str
    percent: float
    per_core: list[float]
    freq_mhz: float
    temp_c: Optional[float]
    physical_cores: Optional[int] = None
    min_mhz: Optional[float] = None
    max_mhz: Optional[float] = None


@dataclass
class MemInfo:
    """Memory stats in bytes."""
    total: int
    apps: int
    cache: int
    available: int
    swap_used: int
    swap_total: int


@dataclass
class Fan:
    """A single fan with label and rpm."""
    label: str
    rpm: int


@dataclass
class Temperature:
    """One temperature reading: chip, label and degrees."""
    chip: str
    label: str
    celsius: float
    source: str = ""


@dataclass
class Filesystem:
    """One mounted filesystem: mount point, type and use."""
    mount: str
    fstype: str
    used: Optional[int]
    total: Optional[int]


@dataclass
class Interface:
    """One network interface: name, address and rx/tx rates."""
    name: str
    address: Optional[str]
    rx_bps: float
    tx_bps: float


@dataclass
class GpuExtra:
    """Static GPU details: driver version and PCIe link."""
    driver: Optional[str]
    link_gen: Optional[str]
    link_width: Optional[str]


@dataclass
class GpuInfo:
    """GPU model, utilisation, temperature, power and memory (bytes).

    The Intel integrated (i915/xe) reader adds: a clock reading (freq_mhz,
    freq_max_mhz, MHz), a shared pool instead of discrete VRAM (shared=True,
    mem_total holds the aperture / RAM share), and a temp_label when the only
    temperature is the CPU package (the iGPU has no own sensor). mem_used for
    an iGPU is the resident memory of the current user's own DRM fds (per_user
    True): the kernel exposes each client's usage through fdinfo without root,
    so the figure covers the desktop's GPU use, not other users' processes.
    A built-in AMD card is shared too: mem_used / mem_total then cover the
    reserved VRAM slice plus the GTT system-RAM pool it borrows, for the whole
    card (the i915 path counts only the current user's clients).
    """
    name: Optional[str]
    percent: Optional[float]
    temp_c: Optional[float]
    power_w: Optional[float]
    mem_used: Optional[int]
    mem_total: Optional[int]
    device_id: str = "legacy"
    driver: Optional[str] = None
    pci_link: Optional[str] = None
    memory_processes: Optional[dict] = None
    freq_mhz: Optional[float] = None
    freq_max_mhz: Optional[float] = None
    shared: bool = False
    temp_label: str = ""
    per_user: bool = False
    asleep: bool = False  # switched off by the kernel to save power; no readings
    usage_note: Optional[str] = None


@dataclass
class DiskInfo:
    """Disk read/write rates in bytes per second, plus root filesystem use."""
    read_bps: float
    write_bps: float
    used: Optional[int]
    total: Optional[int]


@dataclass
class NetInfo:
    """Network receive/send rates in bytes per second."""
    rx_bps: float
    tx_bps: float


def cpu_model(read: Callable[[str], str] = None) -> str:
    """Extract cleaned CPU model from /proc/cpuinfo."""
    if read is None:
        read = _default_read
    text = read("/proc/cpuinfo")
    for line in text.splitlines():
        if line.startswith("model name"):
            raw = line.split(":", 1)[1].strip()
            return _clean_model(raw)
    return "Unknown"


def _clean_model(raw: str) -> str:
    """Strip vendor prefixes, trademarks and suffixes from a CPU model string."""
    s = raw
    s = re.sub(r"^AMD\s+", "", s)
    s = re.sub(r"^Intel\(R\)\s+", "", s)
    s = re.sub(r"^Intel\s+", "", s)
    s = re.sub(r"\s*\(R\)", "", s)
    s = re.sub(r"\s*\(TM\)", "", s)
    s = re.sub(r"\s*\d+-Core Processor", "", s)
    s = re.sub(r"\s*Processor", "", s)
    s = re.sub(r"\s*Core\(TM\)\s*", " ", s)
    s = re.sub(r"\s*Core\s*", " ", s)
    s = re.sub(r"\s*@\s*[\d.]+\s*GHz", "", s)
    s = re.sub(r"\s*CPU\s*$", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _default_read(path: str) -> str:
    with open(path) as f:
        return f.read()


def cpu_temp(ps) -> Optional[float]:
    """Return CPU temperature from psutil.sensors_temperatures()."""
    try:
        sensors = ps.sensors_temperatures()
    except (AttributeError, OSError):
        return None
    if not sensors:
        return None
    # k10temp: prefer Tctl, then Tdie
    k10 = sensors.get("k10temp")
    if k10:
        for r in k10:
            if r.label == "Tctl":
                return _num(str(r.current))
        for r in k10:
            if r.label == "Tdie":
                return _num(str(r.current))
    # coretemp: "Package id 0"
    core = sensors.get("coretemp")
    if core:
        for r in core:
            if r.label == "Package id 0":
                return _num(str(r.current))
    # zenpower
    zen = sensors.get("zenpower")
    if zen:
        return _num(str(zen[0].current))
    # A disk or DIMM sensor is not a CPU temperature.
    for chip in ("cpu_thermal", "soc_thermal"):
        if sensors.get(chip):
            return _num(str(sensors[chip][0].current))
    return None


def fans(ps) -> list[Fan]:
    """Return valid fan readings, including stopped fans."""
    try:
        raw = ps.sensors_fans()
    except (AttributeError, OSError):
        return []
    result: list[Fan] = []
    for name, readings in raw.items():
        for r in readings:
            if r.current is not None and math.isfinite(r.current) and r.current >= 0:
                result.append(Fan(label=f"{name} {r.label}".strip(), rpm=int(r.current)))
    return result


def temperatures(ps) -> list:
    """Return every reading from psutil.sensors_temperatures(), chip by chip."""
    try:
        raw = ps.sensors_temperatures()
    except (AttributeError, OSError):
        return []
    result: list[Temperature] = []
    for chip, readings in raw.items():
        for r in readings:
            value = _num(str(r.current))
            if value is None:
                continue
            result.append(Temperature(chip=chip,
                                      label=(r.label or chip).strip(),
                                      celsius=value,
                                      source=getattr(r, "source", "")))
    return result


# Filesystems that are not real storage or are runtime plumbing.
_SKIP_FSTYPES = frozenset({
    "squashfs", "tmpfs", "overlay", "proc", "sysfs", "devtmpfs", "cgroup",
    "cgroupfs", "autofs", "autofs-fs", "fuse", "nsfs", "virtual",
})
_SKIP_MOUNTS = ("/snap", "/var/lib/snap", "/var/lib/flatpak", "/run", "/tmp")


def real_filesystem(fstype: str, mount: str) -> bool:
    """True for a real filesystem worth showing (not squashfs/tmpfs/overlay/snap)."""
    if fstype in _SKIP_FSTYPES:
        return False
    for skip in _SKIP_MOUNTS:
        if mount == skip or mount.startswith(skip + "/"):
            return False
    return True


def filesystems(ps) -> list:
    """Return Filesystem for every real mounted filesystem, biggest first."""
    try:
        parts = ps.disk_partitions(all=False)
    except (AttributeError, OSError):
        return []
    result: list[Filesystem] = []
    for part in parts:
        if not real_filesystem(part.fstype, part.mountpoint):
            continue
        try:
            usage = ps.disk_usage(part.mountpoint)
        except OSError:
            continue
        result.append(Filesystem(mount=part.mountpoint, fstype=part.fstype,
                                 used=usage.used, total=usage.total))
    result.sort(key=lambda f: f.total or 0, reverse=True)
    return result


def parse_ip_addr(out: str) -> dict:
    """Map interface name -> primary address from `ip -j addr show` JSON."""
    try:
        data = json.loads(out)
    except (ValueError, TypeError):
        return {}
    if not isinstance(data, list):
        return {}
    result: dict[str, str] = {}
    for entry in data:
        name = entry.get("ifname") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name:
            continue
        blocks = entry.get("addr_info")
        if not isinstance(blocks, list):
            continue
        ipv6 = None
        for block in blocks:
            if not isinstance(block, dict):
                continue
            address = block.get("local")
            if not isinstance(address, str) or not address:
                continue
            if block.get("family") == "inet":
                result[name] = address
                break
            if block.get("family") == "inet6":
                # Prefer a global IPv6 address over a link-local fallback,
                # but keep looking for IPv4 regardless of JSON ordering.
                if ipv6 is None or block.get("scope") == "global":
                    ipv6 = address
        if name not in result and ipv6 is not None:
            result[name] = ipv6
    return result


def interface_addresses(run: Callable = None) -> dict:
    """Interface addresses from `ip -j addr show`; empty when ip is unavailable."""
    if run is None:
        run = _default_run
    try:
        out = run(["ip", "-j", "addr", "show"], timeout=2.0)
    except (FileNotFoundError, OSError, subprocess.SubprocessError):
        return {}
    return parse_ip_addr(out)


def memory(ps) -> MemInfo:
    """Return MemInfo from psutil.virtual_memory() and psutil.swap_memory()."""
    vm = ps.virtual_memory()
    sw = ps.swap_memory()
    return MemInfo(
        total=vm.total,
        apps=vm.total - vm.available,
        # Only the cache the kernel can hand back: buffers+cached also counts
        # shared memory (tmpfs, GPU/IPC buffers) that is already in "apps", so
        # apps + cache + free must add up to total.
        cache=max(0, vm.available - vm.free),
        available=vm.available,
        swap_used=sw.used,
        swap_total=sw.total,
    )


def _default_run(cmd: list, timeout: float = 2.0) -> str:
    """Run a command and return its stdout (default for GPU probes)."""
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    return res.stdout


def _num(raw: str) -> Optional[float]:
    """Parse a sysfs or nvidia-smi number; "[N/A]" and junk become None."""
    s = raw.strip()
    if not s or s == "[N/A]":
        return None
    try:
        value = float(s)
        return value if math.isfinite(value) else None
    except ValueError:
        return None


def _read_num(path: str) -> Optional[float]:
    """Read one number from a sysfs file; missing or unreadable files give None."""
    try:
        with open(path) as f:
            return _num(f.read())
    except OSError:
        return None


def _fd_units(value: str) -> float:
    """Bytes per unit of a DRM fdinfo memory figure: bytes, KiB, MiB, GiB."""
    return {"": 1, "KiB": 1024, "MiB": 1024 ** 2, "GiB": 1024 ** 3}.get(value, 1)


def _parse_fdinfo(text: str) -> dict:
    """One DRM client's fdinfo: identity, engine counters and resident memory.

    Kernel Documentation/gpu/drm-usage-stats.rst: one "key:\\tvalue" per line,
    values may end in a unit (ns for engine time, KiB/MiB/GiB for memory).
    i915 gives ``drm-engine-<class>`` busy nanoseconds with an optional
    ``drm-engine-capacity-<class>``; xe gives ``drm-cycles-<class>`` against
    ``drm-total-cycles-<class>`` and no engine time at all.
    """
    client = {"engine": {}, "capacity": {}, "cycles": {}, "total": {}, "resident": None}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        if key == "drm-pdev":
            client["pdev"] = value
        elif key == "drm-client-id":
            client["client"] = value
            continue
        fields = value.split()
        if not fields:
            continue
        number = _num(fields[0])
        unit = fields[1] if len(fields) > 1 else ""
        if number is None:
            continue
        if key.startswith("drm-engine-capacity-"):
            client["capacity"][key[len("drm-engine-capacity-"):]] = number
        elif key.startswith("drm-engine-"):
            client["engine"][key[len("drm-engine-"):]] = number
        elif key.startswith("drm-total-cycles-"):
            client["total"][key[len("drm-total-cycles-"):]] = number
        elif key.startswith("drm-cycles-"):
            client["cycles"][key[len("drm-cycles-"):]] = number
        elif key.startswith("drm-resident-"):
            client["resident"] = (client["resident"] or 0.0) + number * _fd_units(unit)
    return client


def _mib_to_bytes(value: Optional[float]) -> Optional[int]:
    """Convert an nvidia-smi MiB figure to bytes."""
    if value is None:
        return None
    return int(value * 1024 * 1024)


def _gpu_name(raw: str) -> str:
    """Drop the NVIDIA vendor prefixes from a GPU name."""
    for prefix in ("NVIDIA GeForce ", "NVIDIA "):
        if raw.startswith(prefix):
            return raw[len(prefix):].strip()
    return raw.strip()


def _nvml_gpu() -> Optional[GpuInfo]:
    """Collect the GPU via NVML ctypes; None when NVML is unavailable."""
    from spaced_monitor import nvml
    if not nvml.available():
        return None
    name = nvml.device_name(0)
    if name is None:
        return None
    pct = nvml.utilization(0)
    temp = nvml.temperature(0)
    power = nvml.power_usage(0)
    mem_used, mem_total = nvml.memory_info(0)
    return GpuInfo(
        name=_gpu_name(name),
        percent=pct,
        temp_c=temp,
        power_w=power,
        mem_used=mem_used,
        mem_total=mem_total,
    )


def nvidia_gpu(run: Callable = None) -> Optional[GpuInfo]:
    """Collect the GPU: NVML first, nvidia-smi as fallback."""
    info = _nvml_gpu()
    if info:
        return info
    if run is None:
        run = _default_run
    cmd = [
        "nvidia-smi",
        "--query-gpu=name,utilization.gpu,temperature.gpu,power.draw,memory.used,memory.total",
        "--format=csv,noheader,nounits",
    ]
    try:
        out = run(cmd, timeout=2.0)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return _parse_nvidia(out)


def _parse_nvidia(out: str) -> Optional[GpuInfo]:
    """Parse the first nvidia-smi csv line into GpuInfo."""
    line = (out or "").strip().splitlines()[0] if (out or "").strip() else ""
    if not line:
        return None
    parts = [p.strip() for p in line.split(",")]
    if len(parts) < 6:
        return None
    return GpuInfo(
        name=_gpu_name(parts[0]),
        percent=_num(parts[1]),
        temp_c=_num(parts[2]),
        power_w=_num(parts[3]),
        mem_used=_mib_to_bytes(_num(parts[4])),
        mem_total=_mib_to_bytes(_num(parts[5])),
    )


def _nvml_extra() -> Optional[GpuExtra]:
    """Driver version and PCIe link via NVML; None when NVML is unavailable."""
    from spaced_monitor import nvml
    if not nvml.available():
        return None
    driver = nvml.driver_version()
    gen, width = nvml.pci_link(0)
    if driver is None and gen is None:
        return None
    return GpuExtra(driver=driver, link_gen=gen, link_width=width)


def nvidia_extra(run: Callable = None) -> Optional[GpuExtra]:
    """Driver version and PCIe link: NVML first, nvidia-smi as fallback."""
    extra = _nvml_extra()
    if extra:
        return extra
    if run is None:
        run = _default_run
    cmd = [
        "nvidia-smi",
        "--query-gpu=driver_version,pcie.link.gen.current,pcie.link.width.current",
        "--format=csv,noheader,nounits",
    ]
    try:
        out = run(cmd, timeout=2.0)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return _parse_nvidia_extra(out)


def _text(raw: str) -> Optional[str]:
    """Keep a probe field as text; "[N/A]" and blanks become None."""
    s = (raw or "").strip()
    return None if not s or s == "[N/A]" else s


def _parse_nvidia_extra(out: str) -> Optional[GpuExtra]:
    """Parse the first nvidia-smi csv line into GpuExtra."""
    line = (out or "").strip().splitlines()[0] if (out or "").strip() else ""
    if not line:
        return None
    parts = [p.strip() for p in line.split(",")]
    while len(parts) < 3:
        parts.append("")
    return GpuExtra(driver=_text(parts[0]), link_gen=_text(parts[1]), link_width=_text(parts[2]))


PCI_ADDR = re.compile(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]")


_INTEGRATED: dict = {}


def _amd_integrated(dev: str, run: Optional[Callable] = None) -> bool:
    """Cached per device: hardware cannot change from built-in to add-in while
    Monitor runs, and the samplers call this every refresh (no lspci per tick)."""
    key = (os.path.realpath(dev), run is not None)
    if key not in _INTEGRATED:
        _INTEGRATED[key] = _amd_integrated_uncached(dev, run)
    return _INTEGRATED[key]


def _amd_integrated_uncached(dev: str, run: Optional[Callable] = None) -> bool:
    """True when an AMD card is the CPU's built-in graphics (GPU Manager's rule).

    A device on the root PCI bus that is not a 3D-controller-only card sits on
    the CPU/board itself. A Ryzen's built-in Radeon sits behind AMD's "Internal
    GPP Bridge" on a bus of its own; sysfs carries no names, so the parent
    bridge's lspci description decides (lspci needs no root).
    """
    real = os.path.realpath(dev)
    parts = os.path.basename(real).split(":")
    if len(parts) == 3 and parts[1] == "00":
        return not (_read_first(os.path.join(real, "class")) or "").startswith("0x0302")
    parent = os.path.basename(os.path.dirname(real))
    if run is not None and PCI_ADDR.fullmatch(parent):
        try:
            out = run(["lspci", "-Dnn", "-s", parent])
        except (OSError, subprocess.TimeoutExpired):
            out = ""
        return "Internal GPP Bridge" in (out or "")
    return False


def _amd_shared_memory(dev: str, run: Optional[Callable] = None):
    """(mem_used, mem_total, shared) for one card's sysfs device directory.

    Built-in AMD graphics reserve a small VRAM slice and borrow system RAM
    through the GTT pool; rhY wants that use shown too, so those cards add
    vram + gtt and are marked shared. Every other card keeps its VRAM-only
    figures; the i915 reader sets its own shared pool later.
    """
    used = _as_int(_read_num(os.path.join(dev, "mem_info_vram_used")))
    total = _as_int(_read_num(os.path.join(dev, "mem_info_vram_total")))
    if _read_first(os.path.join(dev, "vendor")) != "0x1002" or not _amd_integrated(dev, run):
        return used, total, False
    gtt_used = _as_int(_read_num(os.path.join(dev, "mem_info_gtt_used")))
    gtt_total = _as_int(_read_num(os.path.join(dev, "mem_info_gtt_total")))
    if total is None and gtt_total is None:
        return None, None, True
    return (used or 0) + (gtt_used or 0), (total or 0) + (gtt_total or 0), True


def amd_gpu(root: str = "/sys/class/drm", run: Optional[Callable] = None) -> Optional[GpuInfo]:
    """Collect the first AMD card that exposes gpu_busy_percent."""
    for card in sorted(glob.glob(os.path.join(root, "card*"))):
        dev = os.path.join(card, "device")
        busy = _read_num(os.path.join(dev, "gpu_busy_percent"))
        if busy is None:
            continue
        temp_c = power_w = None
        for hwmon in sorted(glob.glob(os.path.join(dev, "hwmon", "hwmon*"))):
            temp = _read_num(os.path.join(hwmon, "temp1_input"))
            if temp is not None:
                temp_c = temp / 1000.0
            power = _read_num(os.path.join(hwmon, "power1_average"))
            if power is None:
                power = _read_num(os.path.join(hwmon, "power1_input"))
            if power is not None:
                power_w = power / 1e6
        used, total, shared = _amd_shared_memory(dev, run)
        return GpuInfo(
            name=os.path.basename(card),
            percent=busy,
            temp_c=temp_c,
            power_w=power_w,
            mem_used=used,
            mem_total=total,
            shared=shared,
        )
    return None


def _as_int(value: Optional[float]) -> Optional[int]:
    """Round a parsed number to an int, keeping None."""
    return None if value is None else int(value)


def gpu(run: Callable = None, drm_root: str = "/sys/class/drm") -> Optional[GpuInfo]:
    """Return the GPU sample: nvidia-smi first, then the AMD sysfs path."""
    info = nvidia_gpu(run=run)
    if info:
        return info
    return amd_gpu(root=drm_root, run=run or _default_run)


PCI_IDS_PATHS = ("/usr/share/misc/pci.ids", "/usr/share/hwdata/pci.ids")


def intel_gpu_name(dev_dir: str, ids_paths: tuple = PCI_IDS_PATHS) -> Optional[str]:
    """Name an Intel card from its PCI ids database entry, or None.

    sysfs exposes the card's PCI device id (e.g. "0x3e92") in *dev_dir*/device;
    pci.ids maps vendor 8086's device ids to model names. The modern display
    name inside the brackets wins ("CoffeeLake-S GT2 [UHD Graphics 630]" ->
    "Intel UHD Graphics 630"), the way NVIDIA/AMD names are kept short. No
    lspci subprocess, no new dependency: *ids_paths* is tried in order.
    """
    raw = _read_first(os.path.join(dev_dir, "device"))
    wanted = (raw or "").lower().removeprefix("0x")
    if not re.fullmatch(r"[0-9a-f]{4}", wanted):
        return None
    for path in ids_paths:
        try:
            fh = open(path, encoding="ascii", errors="replace")
        except OSError:
            continue
        with fh:
            inside, depth = False, 0
            for line in fh:
                if line.startswith("#"):
                    continue
                m = re.match(r"^(\t*)([0-9a-f]{4})  (\S.*)$", line.rstrip("\n"))
                if not m:
                    continue
                tabs, ident, label = m.group(1), m.group(2), m.group(3)
                if not inside:
                    if ident == "8086":
                        inside, depth = True, len(tabs)
                elif len(tabs) <= depth and ident != "8086":
                    break                   # next vendor: the 8086 block is over
                elif len(tabs) == depth + 1 and ident == wanted:
                    bracket = re.search(r"\[([^]]+)\]", label)
                    model = (bracket.group(1) if bracket else label).strip()
                    model = re.sub(r"^Intel(\s+Corporation)?\s+", "", model).strip()
                    return f"Intel {model}" if model else None
    return None


_GPU_NAME: dict = {}


def _friendly_pci_name(description: str) -> Optional[str]:
    """GPU Manager's rule on an lspci -Dnn line: drop the class prefix, the
    [vvvv:dddd] ids and (rev ..); take the last [bracket] that is not
    "AMD/ATI"/"AMD" and prefix the AMD family unless the name already starts
    with it. "0000:10:00.0 VGA compatible controller [0300]: Advanced Micro
    Devices, Inc. [AMD/ATI] Raphael [Radeon 610M] [1002:164e] (rev cb)" ->
    "AMD Radeon 610M"; None when the line carries no name at all."""
    text = description.split(": ", 1)[-1]
    text = re.sub(r"\s*\(rev [^)]*\)", "", text)
    text = re.sub(r"\s*\[[0-9a-fA-F]{4}:[0-9a-fA-F]{4}\]", "", text).strip()
    brackets = [b for b in re.findall(r"\[([^\]]+)\]", text) if b not in ("AMD/ATI", "AMD")]
    if brackets:
        name = brackets[-1].strip()
        return name if name.lower().startswith("amd") else f"AMD {name}"
    return text or None


def _amd_gpu_name(dev: str, run: Callable) -> Optional[str]:
    """Cached per device: Monitor refreshes constantly, so lspci runs once."""
    key = os.path.realpath(dev)
    if key not in _GPU_NAME:
        _GPU_NAME[key] = _amd_gpu_name_uncached(dev, run)
    return _GPU_NAME[key]


def _amd_gpu_name_uncached(dev: str, run: Callable) -> Optional[str]:
    """Name an AMD card from its own lspci description, or None when lspci is
    missing or says nothing (the caller keeps the plain fallback then)."""
    addr = os.path.basename(os.path.realpath(dev))
    if not PCI_ADDR.fullmatch(addr):
        return None
    try:
        out = run(["lspci", "-Dnn", "-s", addr])
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in (out or "").splitlines():
        if line.strip():
            return _friendly_pci_name(line)
    return None


def _nvidia_gpus(run: Callable = None) -> list[GpuInfo]:
    """All NVIDIA cards: NVML first, else one nvidia-smi call."""
    from spaced_monitor import nvml
    devices = []
    try:
        count = nvml.device_count()
        for index in range(count):
            identity = nvml.device_uuid(index)
            if not identity:
                continue
            used, total = nvml.memory_info(index)
            gen, width = nvml.pci_link(index)
            devices.append(GpuInfo(
                _gpu_name(nvml.device_name(index) or "NVIDIA GPU"),
                nvml.utilization(index), nvml.temperature(index),
                nvml.power_usage(index), used, total, identity,
                nvml.driver_version(),
                f"Gen {gen} ×{width}" if gen and width else None,
                nvml.memory_processes(index)))
    except (AttributeError, OSError):
        devices = []
    if not devices:
        try:
            output = (run or _default_run)([
                "nvidia-smi", "--query-gpu=uuid,name,utilization.gpu,temperature.gpu,power.draw,memory.used,memory.total,driver_version",
                "--format=csv,noheader,nounits"], timeout=2.0)
        except (OSError, subprocess.SubprocessError):
            output = ""
        for line in output.splitlines():
            fields = [v.strip() for v in line.split(",")]
            if len(fields) != 8 or not fields[0].startswith("GPU-"):
                continue
            devices.append(GpuInfo(_gpu_name(fields[1]), _num(fields[2]),
                                   _num(fields[3]), _num(fields[4]),
                                   _mib_to_bytes(_num(fields[5])),
                                   _mib_to_bytes(_num(fields[6])), fields[0], fields[7]))
    return devices


def all_gpus(run: Callable = None, drm_root: str = "/sys/class/drm",
             intel: "IntelGpu" = None, pci_ids: Optional[str] = None,
             rest: "NvidiaRest" = None) -> list[GpuInfo]:
    """All NVIDIA and DRM devices, without conflating identical model names.

    NVML is preferred; its fallback is one batched, bounded command. DRM
    supplies AMD/Intel devices even when NVIDIA devices are also present.
    Only already exposed read-only sysfs attributes are accessed. When *intel*
    is given, Intel integrated (i915) cards additionally get busy %, frequency,
    shared memory and power from sysfs; it keeps busy/power deltas between
    samples, so pass one instance for the whole session. Intel cards without a
    sysfs product_name are named from the PCI ids database (*pci_ids* overrides
    the system files); an id missing there reads plainly as "Intel graphics".
    AMD cards are named from their lspci description (GPU Manager's rule,
    cached per device); one without any name reads plainly as before.
    *rest* (nvsleep.NvidiaRest) lets an idle NVIDIA card sleep between readings.
    """
    devices = rest.gpus(lambda: _nvidia_gpus(run)) if rest is not None else _nvidia_gpus(run)
    have_nvidia = bool(devices)
    seen = set()
    for card in sorted(glob.glob(os.path.join(drm_root, "card*"))):
        if not re.fullmatch(r"card\d+", os.path.basename(card)):
            continue
        dev = os.path.join(card, "device")
        identity = os.path.realpath(dev)
        vendor = _read_first(os.path.join(dev, "vendor"))
        if not vendor or identity in seen:
            continue
        seen.add(identity)
        if vendor == "0x10de" and have_nvidia:
            continue
        driver_path = os.path.join(dev, "driver")
        driver = os.path.basename(os.path.realpath(driver_path)) if os.path.exists(driver_path) else None
        name = _read_first(os.path.join(dev, "product_name"))
        if not name and vendor == "0x8086":
            name = intel_gpu_name(dev, (pci_ids,) if pci_ids else PCI_IDS_PATHS) or "Intel graphics"
        if not name and vendor == "0x1002":
            name = _amd_gpu_name(dev, run or _default_run)
        if not name:
            vendor_name = {"0x1002": "AMD", "0x8086": "Intel", "0x10de": "NVIDIA"}.get(vendor, vendor)
            name = f"{vendor_name} GPU ({os.path.basename(identity)})"
        temp = power = None
        for hw in sorted(glob.glob(os.path.join(dev, "hwmon", "hwmon*"))):
            raw_temp = _read_num(os.path.join(hw, "temp1_input"))
            raw_power = _read_num(os.path.join(hw, "power1_average"))
            if raw_temp is not None:
                temp = raw_temp / 1000
            if raw_power is not None:
                power = raw_power / 1e6
        mem_used, mem_total, shared = _amd_shared_memory(dev, run or _default_run)
        card_gpu = GpuInfo(name, _read_num(os.path.join(dev, "gpu_busy_percent")),
                           temp, power, mem_used, mem_total,
                           identity, driver, shared=shared)
        if intel is not None and intel.is_intel(vendor):
            intel.augment(card, card_gpu)
        devices.append(card_gpu)
    # Driver enumeration puts NVIDIA's primary adapter first. Sorting UUIDs
    # instead arbitrarily reversed adapters and promoted the integrated GPU.
    return devices


def ram_temperatures(readings: list[Temperature]) -> list[Temperature]:
    """Recognize memory sensors, not arbitrary motherboard temperatures.

    SPD/JEDEC hwmon drivers identify memory sensors; explicit DIMM/DRAM
    labels are also useful. No slot number is inferred from sensor order.
    """
    return [t for t in readings if t.chip.lower() in {"jc42", "spd5118", "spd5hub"}
            or re.search(r"\b(?:dimm\w*|dram)\b", t.label, re.IGNORECASE)]


def _virtual_interface(name: str) -> bool:
    """True for loopback and container/VM plumbing, which we never show."""
    if name == "lo" or name == "lo:" or name.startswith("lo:"):
        return True
    return name.startswith(("veth", "docker", "virbr", "tap", "br-", "vnet"))


class RateSampler:
    """Turn psutil's cumulative disk and network counters into rates."""

    def __init__(self, ps, clock: Callable[[], float] = time.monotonic) -> None:
        self._ps = ps
        self._clock = clock
        self._prev: Optional[Tuple[float, float, float, float, float]] = None
        self._prev_iface: dict = {}
        self.per_interface: dict = {}

    def sample(self) -> Tuple[DiskInfo, NetInfo]:
        """Return DiskInfo and NetInfo for the interval since the previous sample."""
        io = self._ps.disk_io_counters()
        by_iface = self._net_by_iface()
        rx = sum(v[0] for v in by_iface.values())
        tx = sum(v[1] for v in by_iface.values())
        now = self._clock()
        if self._prev is None:
            rates = (0.0, 0.0, 0.0, 0.0)
            self.per_interface = {name: (0.0, 0.0) for name in by_iface}
        else:
            pt, pr, pw, prx, ptx = self._prev
            dt = now - pt
            rates = (self._rate(pr, io.read_bytes, dt), self._rate(pw, io.write_bytes, dt),
                     self._rate(prx, rx, dt), self._rate(ptx, tx, dt))
            current = {}
            for name, (cur_rx, cur_tx) in by_iface.items():
                prev_rx, prev_tx = self._prev_iface.get(name, (0, 0))
                current[name] = (self._rate(prev_rx, cur_rx, dt),
                                 self._rate(prev_tx, cur_tx, dt))
            self.per_interface = current
        self._prev = (now, io.read_bytes, io.write_bytes, rx, tx)
        self._prev_iface = by_iface
        used, total = self._root_usage()
        return (
            DiskInfo(read_bps=rates[0], write_bps=rates[1], used=used, total=total),
            NetInfo(rx_bps=rates[2], tx_bps=rates[3]),
        )

    @staticmethod
    def _rate(prev: float, cur: float, dt: float) -> float:
        """Rate in bytes per second; a reset counter gives 0, never a negative."""
        if dt <= 0 or cur < prev:
            return 0.0
        return (cur - prev) / dt

    def _net_by_iface(self) -> dict:
        """Cumulative rx/tx per real interface, as {name: (bytes_recv, bytes_sent)}."""
        result: dict = {}
        for name, entry in self._ps.net_io_counters(pernic=True).items():
            if _virtual_interface(name):
                continue
            result[name] = (entry.bytes_recv, entry.bytes_sent)
        return result

    def _net_totals(self) -> Tuple[int, int]:
        """Sum net_io_counters over real interfaces only."""
        by_iface = self._net_by_iface()
        return (sum(v[0] for v in by_iface.values()),
                sum(v[1] for v in by_iface.values()))

    def _root_usage(self) -> Tuple[Optional[int], Optional[int]]:
        """Used and total bytes of the root filesystem."""
        try:
            usage = self._ps.disk_usage("/")
        except OSError:
            return None, None
        return usage.used, usage.total


class CpuPower:
    """CPU package power in watts from the sysfs energy counters (Intel and AMD)."""

    def __init__(self, root: str = "/sys/class/powercap", clock: Callable[[], float] = time.monotonic) -> None:
        self._pkg = os.path.join(root, "intel-rapl:0")
        self._clock = clock
        self._prev: Optional[Tuple[float, float]] = None

    def sample(self) -> Optional[float]:
        """Return watts from the energy delta, or None when the counter is unreadable."""
        energy = _read_num(os.path.join(self._pkg, "energy_uj"))
        if energy is None:
            return None
        now = self._clock()
        if self._prev is None:
            self._prev = (now, energy)
            return None
        pt, pe = self._prev
        self._prev = (now, energy)
        dt = now - pt
        if dt <= 0:
            return None
        delta = energy - pe
        if delta < 0:
            rng = _read_num(os.path.join(self._pkg, "max_energy_range_uj"))
            if rng is None:
                return None
            delta += rng
        return delta / dt / 1e6


def _first_readable(paths: list) -> Optional[str]:
    """The first sysfs path that exists and is readable, or None.

    Only already-exposed read-only attributes are touched; a missing or
    root-only file is simply skipped, so the reader never needs elevated
    privileges.
    """
    for path in paths:
        try:
            if os.access(path, os.R_OK) and not os.path.isdir(path):
                return path
        except OSError:
            continue
    return None


class IntelGpu:
    """Read an Intel integrated GPU (i915/xe) from sysfs and fdinfo as a user.

    Discrete cards (AMD/NVIDIA) report busy, temperature and VRAM through a
    handful of hwmon/sysfs files; the iGPU exposes none of them. These are the
    readings a non-root Spaced Monitor can reach:

    * busy % from the per-client DRM fdinfo counters (kernel
      Documentation/gpu/drm-usage-stats.rst), readable for the user's own
      processes: i915 reports ``drm-engine-<class>: <ns> ns`` per client, xe
      reports ``drm-cycles-<class>`` against ``drm-total-cycles-<class>``.
      Busy is the busiest engine class over the sample, 0-100, never the sum of
      all classes. The rc6 (render-idle) residency counter is the fallback and
      is labelled an estimate: busy = 1 - delta(rc6_ms) / delta(now_ms). Newer
      kernels keep the counter under ``cardN/gt/gt0/``; older ones under
      ``cardN/power/``.
    * clock frequency from ``gt_act_freq_mhz`` (actual) or ``gt_cur_freq_mhz``
      (requested), with ``gt_max_freq_mhz`` for the scale. The xe driver has
      neither: its GuC PC frequencies live under ``cardN/tileM/gtK/freq0/``.
    * memory: the iGPU shares system RAM, so the pool shown is the i915
      aperture when a readable one exists, otherwise the RAM share (MemTotal).
      Memory in use comes from the same fdinfo files: the ``drm-resident-*``
      bytes (KiB / MiB / GiB, or plain bytes) of the current user's own clients
      on this card, each client counted once; without fdinfo it stays None.
    * power from the RAPL "uncore"/"gpu"/"gt" powercap domain when its energy
      counter is readable, otherwise hidden.

    Each reading is optional: an absent or unreadable attribute yields None and
    the card still draws with the same look as the NVIDIA/AMD cards.
    """

    def __init__(self, drm_root: str = "/sys/class/drm",
                 power_root: str = "/sys/class/powercap",
                 clock: Callable[[], float] = time.monotonic,
                 mem_total: Optional[int] = None,
                 proc_root: str = "/proc") -> None:
        self._drm_root = drm_root
        self._power_root = power_root
        self._clock = clock
        self._mem_total = mem_total
        self._proc_root = proc_root
        self._rc6_prev: dict = {}      # card -> (timestamp, rc6_ms)
        self._clients_prev: dict = {}  # card -> (timestamp, {client key: counters})
        self._energy_prev: dict = {}   # power zone -> (timestamp, energy_uj)

    def is_intel(self, vendor: Optional[str]) -> bool:
        """True for the Intel PCI vendor id (i915 iGPUs and Arc dGPUs)."""
        return (vendor or "").lower() == "0x8086"

    def augment(self, card: str, gpu: GpuInfo) -> GpuInfo:
        """Fill in busy %, frequency, shared memory and power for *card*."""
        gpu.shared = True
        clients = self._fd_clients(card)
        resident = self._resident_bytes(clients)
        gpu.per_user = resident is not None
        gpu.mem_used = int(resident) if resident is not None else None
        busy = self._engine_busy(card, clients)
        if busy is not None:
            gpu.percent = busy
        else:
            rc6 = _first_readable([
                os.path.join(card, "gt", "gt0", "rc6_residency_ms"),
                os.path.join(card, "power", "rc6_residency_ms"),
            ])
            if rc6 is not None:
                gpu.percent = self._busy(card, rc6)
                # rhY crhy/spaced#471: the rc6 figure is elapsed time outside
                # the render-idle state, not a direct engine-busy measurement;
                # label it so, next to the number it qualifies.
                gpu.usage_note = "estimated from render-idle (RC6) residency, not engine busy"
        act = _first_readable([
            os.path.join(card, "gt", "gt0", "gt_act_freq_mhz"),
            os.path.join(card, "gt_act_freq_mhz"),
        ])
        cur = _first_readable([
            os.path.join(card, "gt", "gt0", "gt_cur_freq_mhz"),
            os.path.join(card, "gt_cur_freq_mhz"),
        ])
        freq_path = act or cur
        if freq_path is None:
            freq_path = _first_readable(self._xe_freq_paths(card))
        if freq_path is not None:
            gpu.freq_mhz = _read_num(freq_path)
        max_path = _first_readable([
            os.path.join(card, "gt", "gt0", "gt_max_freq_mhz"),
            os.path.join(card, "gt_max_freq_mhz"),
        ])
        if max_path is not None:
            gpu.freq_max_mhz = _read_num(max_path)
        gpu.mem_total = self._shared_total()
        zone = self._power_zone()
        if zone is not None:
            gpu.power_w = self._power(zone)
        return gpu

    def _busy(self, card: str, rc6_path: str) -> Optional[float]:
        """Percent busy from the rc6 residency delta since the last sample.

        The first sample only primes the counter, and a counter that went
        backwards (driver reload, suspend/resume) invalidates the old delta:
        both read as None ("—"), never a fabricated 0% or 100%. The new
        reading still becomes the baseline, so the next sample recovers.
        """
        rc6 = _read_num(rc6_path)
        if rc6 is None:
            return None
        now = self._clock()
        prev = self._rc6_prev.get(card)
        self._rc6_prev[card] = (now, rc6)
        if prev is None:
            return None
        prev_ts, prev_rc6 = prev
        elapsed_ms = (now - prev_ts) * 1000.0
        if elapsed_ms <= 0:
            return 0.0
        if rc6 < prev_rc6:
            return None
        idle_ms = max(0.0, rc6 - prev_rc6)
        idle = min(1.0, idle_ms / elapsed_ms)
        return (1.0 - idle) * 100.0

    def _xe_freq_paths(self, card: str) -> list:
        """The xe driver's frequency files under every tile/gt, best first.

        xe has no gt_*_freq_mhz files; its GuC PC frequencies sit under
        ``cardN/tileM/gtK/freq0/`` in MHz: act_freq is the frequency PCODE
        actually resolved, cur_freq the one GuC PC requested, rp0_freq the
        maximum RPN level. Tiles and GTs are globbed in sorted order, never
        hardcoded to tile0/gt0, so multi-tile xe parts are found too.
        """
        paths = []
        for attr in ("act_freq", "cur_freq", "rp0_freq"):
            for tile in sorted(glob.glob(os.path.join(card, "tile*"))):
                paths.extend(sorted(glob.glob(os.path.join(tile, "gt*", "freq0", attr))))
        return paths

    def _fd_clients(self, card: str) -> list:
        """The current user's DRM clients on *card*, each counted once.

        Kernel Documentation/gpu/drm-usage-stats.rst: every client of a card
        exports its usage through /proc/<pid>/fdinfo/<fd>, readable for the
        user's own processes without root. Only fds that link into /dev/dri/
        are read, and the card is matched by the client's ``drm-pdev`` (its PCI
        slot) rather than guessed from render node names. The same client
        (same drm-pdev and drm-client-id) appears under several fds and in
        forked processes, so it is counted once.
        """
        pdev = self._card_pdev(card)
        try:
            pids = os.listdir(self._proc_root)
        except OSError:
            return []
        uid = os.geteuid()
        clients: dict = {}
        for pid in pids:
            pid_dir = os.path.join(self._proc_root, pid)
            try:
                if os.stat(pid_dir).st_uid != uid:
                    continue
                fds = os.listdir(os.path.join(pid_dir, "fd"))
            except OSError:
                continue
            for fd in fds:
                try:
                    target = os.readlink(os.path.join(pid_dir, "fd", fd))
                except OSError:
                    continue
                if not target.startswith("/dev/dri/"):
                    continue
                try:
                    with open(os.path.join(pid_dir, "fdinfo", fd),
                              encoding="ascii", errors="replace") as fh:
                        text = fh.read()
                except OSError:
                    continue
                client = _parse_fdinfo(text)
                if pdev is not None and client.get("pdev") != pdev:
                    continue
                key = (client.get("pdev"), client.get("client") or pid)
                client["key"] = key
                clients.setdefault(key, client)
        return list(clients.values())

    def _card_pdev(self, card: str) -> Optional[str]:
        """The card's PCI slot address (drm-pdev), or None when unreadable."""
        try:
            return os.path.basename(os.path.realpath(os.path.join(card, "device")))
        except OSError:
            return None

    def _resident_bytes(self, clients: list) -> Optional[float]:
        """Resident memory of these clients in bytes, or None when unreported.

        ``drm-resident-<region>`` is the backing store actually instantiated;
        the unit is bytes, KiB, MiB or GiB (Documentation/gpu/drm-usage-stats).
        """
        values = [c["resident"] for c in clients if c["resident"] is not None]
        return sum(values) if values else None

    def _engine_busy(self, card: str, clients: list) -> Optional[float]:
        """Busiest engine class, 0-100, from the per-client counter deltas.

        Counters are kept per client and per engine class. i915 reports busy
        nanoseconds (``drm-engine-<class>``) over the wall clock, divided by
        ``drm-engine-capacity-<class>`` when a class is a group of identical
        engines; xe reports ``drm-cycles-<class>`` against
        ``drm-total-cycles-<class>``, a GPU-wide clock every client reads the
        same: per class the clients' busy cycles are summed and divided by the
        largest span, never the sum of the spans, or two apps each using half
        the GPU read half of what they do. A client that is new, closed, or
        whose counter fell contributes 0 for that sample, never a negative
        number. The busiest class is shown, not the sum of all classes.
        Counters present in both samples that did not move are idle: 0.0, not
        the rc6 estimate. None is only for the first sample or when no client
        has counters, so the rc6 fallback takes over.
        """
        now = self._clock()
        prev = self._clients_prev.get(card)
        current = {c["key"]: c for c in clients}
        self._clients_prev[card] = (now, current)
        if prev is None:
            return None
        prev_ts, previous = prev
        elapsed_s = now - prev_ts
        if elapsed_s <= 0:
            return None
        busy_ns: dict = {}
        capacity: dict = {}
        cycles: dict = {}
        counted = False     # some client had counters in both samples
        still = True        # and none of their counters moved
        for key, client in current.items():
            old = previous.get(key)
            if old is None:
                continue                        # a new client contributes 0
            for name, ns in client["engine"].items():
                before = old["engine"].get(name)
                if before is None:
                    continue
                counted = True
                delta = ns - before
                if delta != 0:
                    still = False
                if delta <= 0:
                    continue                    # static or fell: contributes 0
                busy_ns[name] = busy_ns.get(name, 0.0) + delta
                capacity[name] = max(capacity.get(name, 1), client["capacity"].get(name, 1))
            for name, cycles_now in client["cycles"].items():
                total = client["total"].get(name)
                old_total = old["total"].get(name)
                old_cycles = old["cycles"].get(name)
                if total is None or old_total is None or old_cycles is None:
                    continue
                counted = True
                span = total - old_total
                delta = cycles_now - old_cycles
                if delta != 0:
                    still = False
                if span <= 0 or delta <= 0:
                    continue                    # no clock domain or counter fell
                entry = cycles.setdefault(name, [0.0, 0.0])
                entry[0] += delta
                entry[1] = max(entry[1], span)  # the GPU-wide clock: largest span
        busy = {name: busy_ns[name] / 1e9 / elapsed_s / capacity.get(name, 1) * 100.0
                for name in busy_ns}
        for name, (delta, span) in cycles.items():
            busy[name] = delta / span * 100.0
        if not busy:
            return 0.0 if counted and still else None
        return min(100.0, max(busy.values()))

    def _power(self, zone: str) -> Optional[float]:
        """Watts from the powercap domain's energy delta, or None if unreadable."""
        energy = _read_num(os.path.join(zone, "energy_uj"))
        if energy is None:
            return None
        now = self._clock()
        prev = self._energy_prev.get(zone)
        self._energy_prev[zone] = (now, energy)
        if prev is None:
            return None
        prev_ts, prev_energy = prev
        dt = now - prev_ts
        if dt <= 0:
            return None
        delta = energy - prev_energy
        if delta < 0:
            rng = _read_num(os.path.join(zone, "max_energy_range_uj"))
            if rng is None:
                return None
            delta += rng
        return delta / dt / 1e6

    def _power_zone(self) -> Optional[str]:
        """The RAPL uncore/gpu/gt sub-domain of the CPU package, or None."""
        for zone in sorted(glob.glob(os.path.join(self._power_root, "intel-rapl:0:*"))):
            name = _read_first(os.path.join(zone, "name"))
            if name and name.strip().lower() in ("uncore", "gpu", "gt"):
                return zone
        return None

    def _shared_total(self) -> Optional[int]:
        """The i915 aperture if readable, else the system RAM share (bytes)."""
        if self._mem_total is not None:
            return self._mem_total
        for path in ("/proc/driver/i915/aperture_size",):
            value = _read_num(path)
            if value is not None:
                return int(value)
        try:
            with open("/proc/meminfo", encoding="ascii", errors="replace") as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        kb = _num(line.split()[1])
                        if kb is not None:
                            self._mem_total = int(kb * 1024)
                            return self._mem_total
        except (OSError, IndexError, ValueError):
            pass
        return None


@dataclass
class Snapshot:
    """One sample of everything the monitor shows."""
    cpu: CpuInfo
    memory: MemInfo
    gpu: Optional[GpuInfo]
    disk: DiskInfo
    net: NetInfo
    fans: list
    cpu_power_w: Optional[float]
    uptime_s: float
    time: datetime = field(default_factory=datetime.now)
    temperatures: list = field(default_factory=list)
    filesystems: list = field(default_factory=list)
    interfaces: list = field(default_factory=list)
    gpu_extra: Optional[GpuExtra] = None
    gpus: list = field(default_factory=list)
    disk_devices: list = field(default_factory=list)


class Sampler:
    """Own the sub-samplers and return one Snapshot per sample()."""

    _SLOW_EVERY_S = 5.0

    def __init__(self, ps=None, run: Callable = None, clock: Callable[[], float] = time.monotonic,
                 power_root: str = "/sys/class/powercap", drm_root: str = "/sys/class/drm",
                 gpu_fn: Callable = None, read: Callable[[str], str] = None,
                 iface_fn: Callable = None, gpu_extra_fn: Callable = None) -> None:
        """Wire the collectors; every probe is injectable for tests."""
        # The lean hwmon reader stands in for psutil's sensors only when the
        # real psutil is used; an injected ps (tests) is read as given.
        self._hwmon = None
        if ps is None:
            import psutil
            ps = psutil
            self._hwmon = HwmonTemps()
        self._ps = ps
        self._cpu = CpuSampler(ps, read=read)
        self._rates = RateSampler(ps, clock=clock)
        from spaced_monitor.suggestions import DiskActivity
        self._disk_activity = DiskActivity(clock=clock)
        self._power = CpuPower(root=power_root, clock=clock)
        # One Intel reader per session: it keeps the rc6-residency and powercap
        # energy deltas between samples to derive iGPU busy % and watts.
        self._intel = IntelGpu(drm_root=drm_root, power_root=power_root, clock=clock)
        from spaced_monitor import nvsleep
        rest = nvsleep.shared if run is None else None
        self._gpu_fn = gpu_fn if gpu_fn is not None else lambda: all_gpus(
            run=run, drm_root=drm_root, intel=self._intel, rest=rest)
        self._legacy_gpu = gpu_fn is not None
        self._iface_fn = iface_fn if iface_fn is not None else lambda: interface_addresses(run)
        self._gpu_extra_fn = gpu_extra_fn if gpu_extra_fn is not None else lambda: nvidia_extra(run)
        self._clock = clock
        self._slow_at: Optional[float] = None
        self._temps_last: list = []
        self._fans_last: list = []
        self._addresses: Optional[dict] = None
        self._extra: Optional[GpuExtra] = None
        self._extra_read = False

    def _interfaces(self, refresh: bool = False) -> list:
        """Refresh DHCP/VPN addresses on the slow cadence, not every sample."""
        if refresh or self._addresses is None:
            self._addresses = self._iface_fn()
        rates = self._rates.per_interface
        return [Interface(name, self._addresses.get(name), rates[name][0], rates[name][1])
                for name in sorted(rates)]

    def _gpu_extra(self) -> Optional[GpuExtra]:
        """Driver version and PCIe link: read once, never again."""
        if not self._extra_read:
            self._extra_read = True
            self._extra = self._gpu_extra_fn()
        return self._extra

    def sample(self) -> Snapshot:
        """Take one full snapshot."""
        disk, net = self._rates.sample()
        info = self._gpu_fn()
        devices = info if isinstance(info, list) else ([info] if info else [])
        # Every sensor chip and fan sits on a slow bus whose driver re-reads
        # the hardware once its ~1 s cache expires: the full list and the fans
        # are read every _SLOW_EVERY_S, the CPU temperature every sample.
        now = self._clock()
        slow = self._slow_at is None or now - self._slow_at >= self._SLOW_EVERY_S
        if slow:
            self._slow_at = now
        once = _SensorsOnce(self._ps, self._hwmon, cpu_only=not slow)
        if slow:
            self._temps_last = temperatures(once)
            self._fans_last = fans(self._ps)
        cpu = self._cpu.sample(once)
        # An Intel iGPU has no own temperature sensor on most CPUs: report the
        # CPU package temperature and label it, so the card shows a reading and
        # the temperature chart gains its GPU line instead of showing "—".
        for g in devices:
            if g.shared and g.temp_c is None and cpu.temp_c is not None:
                g.temp_c = cpu.temp_c
                g.temp_label = "(CPU package)"
        info = devices[0] if devices else None
        return Snapshot(
            cpu=cpu,
            memory=memory(self._ps),
            gpu=info,
            disk=disk,
            net=net,
            fans=self._fans_last,
            cpu_power_w=self._power.sample(),
            uptime_s=uptime_seconds(self._ps),
            temperatures=self._temps_last,
            filesystems=filesystems(self._ps),
            interfaces=self._interfaces(refresh=slow),
            gpu_extra=self._gpu_extra() if info and self._legacy_gpu else None,
            gpus=devices,
            disk_devices=self._disk_activity.sample(),
        )


# hwmon chips that report the CPU package temperature (what cpu_temp reads).
_CPU_CHIPS = frozenset(("k10temp", "coretemp", "zenpower", "cpu_thermal", "soc_thermal"))


class HwmonTemps:
    """Read hwmon temperatures cheaply: labels once, only temp*_input each time.

    psutil.sensors_temperatures() re-reads every label, max and crit file on
    every call (about a thousand sysfs reads on a desktop board, 40-100 ms).
    Labels never change, so they are discovered once and refreshed every 30 s
    (or after a failed read: a sensor came or went). The result has psutil's
    shape: {chip: [reading with .label and .current]}.
    """

    _REDISCOVER_S = 30.0

    def __init__(self, root: str = "/sys/class/hwmon",
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._root = root
        self._clock = clock
        self._inputs: list = []
        self._found_at: Optional[float] = None

    def _discover(self) -> None:
        inputs = []
        for hw in sorted(glob.glob(os.path.join(self._root, "hwmon*"))):
            chip = _read_first(os.path.join(hw, "name"))
            if not chip:
                continue
            for path in sorted(glob.glob(os.path.join(hw, "temp*_input"))):
                label = _read_first(path[: -len("_input")] + "_label") or ""
                inputs.append((chip, label, path))
        self._inputs = inputs
        self._found_at = self._clock()

    def sensors_temperatures(self, cpu_only: bool = False) -> dict:
        """Current readings, psutil-shaped; {} when the machine has no hwmon.

        cpu_only reads just the CPU's own chip (cheap, every second); other
        chips sit on slow buses (DDR5 SPD, Super-IO) and are read less often.
        A machine with no known CPU chip is read in full.
        """
        if self._found_at is None or self._clock() - self._found_at > self._REDISCOVER_S:
            self._discover()
        inputs = self._inputs
        if cpu_only:
            cpu = [i for i in inputs if i[0] in _CPU_CHIPS]
            inputs = cpu or inputs
        out: dict = {}
        for chip, label, path in inputs:
            raw = _read_first(path)
            if raw is None:
                self._found_at = None
                continue
            try:
                value = int(raw) / 1000.0
            except ValueError:
                continue
            out.setdefault(chip, []).append(_HwReading(label, value, os.path.realpath(path)))
        return out


@dataclass
class _HwReading:
    """One hwmon temperature, shaped like psutil's shwtemp for our readers."""
    label: str
    current: float
    source: str = ""


def _read_first(path: str) -> Optional[str]:
    """First line of a small sysfs file, stripped; None when unreadable."""
    try:
        with open(path, encoding="ascii", errors="replace") as fh:
            return fh.readline().strip()
    except OSError:
        return None


class _SensorsOnce:
    """psutil, but every hwmon temperature is read once per snapshot.

    sensors_temperatures() walks every hwmon file (~40 ms here) and both the
    CPU temperature and the temperature list need it.
    """

    def __init__(self, ps, fast: Optional[HwmonTemps] = None,
                 cpu_only: bool = False) -> None:
        self._ps = ps
        self._fast = fast
        self._cpu_only = cpu_only
        self._temps = None

    def sensors_temperatures(self):
        if self._temps is None:
            temps = (self._fast.sensors_temperatures(cpu_only=self._cpu_only)
                     if self._fast else {})
            self._temps = temps or self._ps.sensors_temperatures()
        return self._temps

    def __getattr__(self, name):
        return getattr(self._ps, name)


def uptime_seconds(ps, now: Callable[[], float] = time.time) -> float:
    """Return system uptime in seconds."""
    return now() - ps.boot_time()


class CpuSampler:
    """Stateful CPU sampler that uses psutil's internal delta tracking."""

    def __init__(self, ps, read: Callable[[str], str] = None) -> None:
        self._ps = ps
        self._model = cpu_model(read)
        try:
            self._physical_cores = ps.cpu_count(logical=False)
        except (AttributeError, OSError, TypeError):
            self._physical_cores = None

    def sample(self, sensors=None) -> CpuInfo:
        """Take one CPU sample (non-blocking, uses psutil deltas).

        sensors is what to read the temperature from (default: psutil).
        """
        percent = self._ps.cpu_percent(interval=None)
        per_core = self._ps.cpu_percent(interval=None, percpu=True)
        freq_obj = self._ps.cpu_freq()
        freq_mhz = freq_obj.current if freq_obj else 0.0
        temp = cpu_temp(sensors if sensors is not None else self._ps)
        return CpuInfo(
            model=self._model,
            percent=percent,
            per_core=per_core,
            freq_mhz=freq_mhz,
            temp_c=temp,
            physical_cores=self._physical_cores,
            min_mhz=getattr(freq_obj, "min", None),
            max_mhz=getattr(freq_obj, "max", None),
        )


def _fmt_bytes(value: Optional[int]) -> str:
    """Human-readable size, or "-" when unknown."""
    if value is None:
        return "-"
    size = float(value)
    for unit in ("B", "K", "M", "G", "T"):
        if size < 1024:
            return f"{size:.0f}{unit}"
        size /= 1024
    return f"{size:.1f}P"


def _fmt(value: Optional[float], unit: str = "") -> str:
    """Human-readable number, or "-" when unknown."""
    return "-" if value is None else f"{value:.0f}{unit}"


def main() -> None:
    """Print one human-readable line per collected item."""
    sampler = Sampler()
    sampler.sample()
    time.sleep(1.0)
    snap = sampler.sample()
    ci = snap.cpu
    print(f"Time: {snap.time:%Y-%m-%d %H:%M}")
    print(f"CPU: {ci.model}  {ci.percent}%  freq {ci.freq_mhz:.0f} MHz  temp {ci.temp_c}  "
          f"power {_fmt(snap.cpu_power_w, 'W')}")
    print(f"Cores: {ci.per_core}")
    mi = snap.memory
    print(f"Mem: total {_fmt_bytes(mi.total)}  apps {_fmt_bytes(mi.apps)}  "
          f"cache {_fmt_bytes(mi.cache)}  avail {_fmt_bytes(mi.available)}  "
          f"swap {_fmt_bytes(mi.swap_used)}/{_fmt_bytes(mi.swap_total)}")
    g = snap.gpu
    if g:
        print(f"GPU: {g.name}  util {_fmt(g.percent, '%')}  temp {_fmt(g.temp_c, 'C')}  "
              f"power {_fmt(g.power_w, 'W')}  vram {_fmt_bytes(g.mem_used)}/{_fmt_bytes(g.mem_total)}")
    else:
        print("GPU: none detected")
    d = snap.disk
    print(f"Disk: read {_fmt(d.read_bps, 'B/s')}  write {_fmt(d.write_bps, 'B/s')}  "
          f"/ {_fmt_bytes(d.used)}/{_fmt_bytes(d.total)}")
    n = snap.net
    print(f"Net: down {_fmt(n.rx_bps, 'B/s')}  up {_fmt(n.tx_bps, 'B/s')}")
    fl = snap.fans
    if fl:
        print(f"Fans: {', '.join(f'{f.label} {f.rpm}RPM' for f in fl)}")
    else:
        print("Fans: none detected")
    days, rem = divmod(int(snap.uptime_s), 86400)
    hours, rem2 = divmod(rem, 3600)
    mins, _ = divmod(rem2, 60)
    print(f"Uptime: {days}d {hours}h {mins}m")


if __name__ == "__main__":
    main()
