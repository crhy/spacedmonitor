# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Render the Intel UHD 630 (crhy/spaced#438) fix to docs/screens/m01-intel-gpu.png.

Builds a fake sysfs tree for an i5-8500 + Intel UHD 630 (i915, PCI 0000:00:02.0),
reads it through the real IntelGpu reader, then draws the overview GPU cards and
the Hardware page headless under Xvfb. It never touches the real desktop: the
capture is an OffscreenWindow, exactly like tests/ui_smoke.py.
"""
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib

from spaced_monitor import theme as theme_mod
from spaced_monitor.collect import (
    Snapshot, CpuInfo, MemInfo, DiskInfo, NetInfo, IntelGpu, all_gpus, GpuInfo,
)
from spaced_monitor.cards import GpuCard, GpuMemoryCard, TemperatureCard
from spaced_monitor.device_views import HardwarePage

OUT = Path(__file__).resolve().parent.parent / "docs" / "screens" / "m01-intel-gpu.png"


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


def build_gpu():
    """Read a fake Gen9 UHD 630 sysfs tree through the real reader."""
    # The build machine may itself have discrete GPUs; force the DRM-only path
    # so the fake Intel tree is what gets read (same trick as the unit tests).
    from spaced_monitor import nvml
    nvml.device_count = lambda: 0
    drm = tempfile.mkdtemp()
    power = tempfile.mkdtemp()
    # card0 is the DRM card; its device symlink is named like the PCI slot.
    pci = Path(drm) / "0000:00:02.0"
    device = pci / "device"
    (Path(drm) / "card0").mkdir(parents=True, exist_ok=True)
    device.mkdir(parents=True, exist_ok=True)
    os.symlink(device, Path(drm) / "card0" / "device")
    _write(str(device / "vendor"), "0x8086\n")
    _write(str(device / "device"), "0x3e92\n")
    # pci.ids stand-in (the real reader also tries /usr/share/misc/pci.ids):
    # the screenshot is named the same way on any build host.
    ids = Path(drm) / "pci.ids"
    _write(str(ids), "8086  Intel Corporation\n"
                     "\t3e92  CoffeeLake-S GT2 [UHD Graphics 630]\n")
    # Older i915 sysfs layout: render-idle residency and clocks under cardN.
    _write(str(Path(drm) / "card0" / "power" / "rc6_residency_ms"), "1000\n")
    _write(str(Path(drm) / "card0" / "gt_cur_freq_mhz"), "350\n")
    _write(str(Path(drm) / "card0" / "gt_max_freq_mhz"), "1100\n")
    # RAPL uncore powercap domain (readable energy counter).
    _write(str(Path(power) / "intel-rapl:0:1" / "name"), "uncore\n")
    _write(str(Path(power) / "intel-rapl:0:1" / "energy_uj"), "1000000\n")
    _write(str(Path(power) / "intel-rapl:0:1" / "max_energy_range_uj"), "900000000\n")

    clock = Clock(0.0)
    intel = IntelGpu(drm_root=drm, power_root=power, clock=clock, mem_total=16 * 1024**3)
    all_gpus(lambda *a, **k: "", drm, intel=intel, pci_ids=str(ids))  # prime the deltas
    _write(str(Path(drm) / "card0" / "power" / "rc6_residency_ms"), "5000\n")
    _write(str(Path(power) / "intel-rapl:0:1" / "energy_uj"), "3000000\n")
    clock.t = 10.0                                          # 40% idle -> 60% busy
    _write(str(Path(power) / "intel-rapl:0:1" / "energy_uj"), "100000000\n")
    gpu = all_gpus(lambda *a, **k: "", drm, intel=intel, pci_ids=str(ids))[0]
    return gpu


def build_snapshot(gpu):
    cpu_temp = 52.0
    # Mirror Sampler.sample(): the iGPU has no own sensor, so it borrows and
    # labels the CPU package temperature.
    if gpu.shared and gpu.temp_c is None:
        gpu.temp_c = cpu_temp
        gpu.temp_label = "(CPU package)"
    cpu = CpuInfo(model="Intel Core i5-8500", percent=18.0,
                  per_core=[12.0, 20.0, 31.0, 9.0, 14.0, 22.0, 40.0, 33.0],
                  freq_mhz=3500.0, temp_c=cpu_temp, physical_cores=4,
                  min_mhz=800.0, max_mhz=4100.0)
    mem = MemInfo(total=16 * 1024**3, apps=int(6.2 * 1024**3),
                  cache=int(1.8 * 1024**3), available=int(7.1 * 1024**3),
                  swap_used=int(1.1 * 1024**3), swap_total=4 * 1024**3)
    disk = DiskInfo(read_bps=8 * 1024**2, write_bps=2 * 1024**2,
                    used=int(180 * 1024**3), total=int(476 * 1024**3))
    net = NetInfo(rx_bps=5 * 1024**2, tx_bps=40 * 1024)
    return Snapshot(
        cpu=cpu, memory=mem, gpu=gpu, disk=disk, net=net, fans=[],
        cpu_power_w=48.0, uptime_s=5 * 3600 + 12 * 60, time=datetime.now(),
        gpus=[gpu],
    )


def _show(w):
    w.show()
    if hasattr(w, "get_children"):
        for c in w.get_children():
            _show(c)
    if w.get_realized():
        w.map()


def build_window(pal, snap):
    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    outer.set_border_width(12)
    title = Gtk.Label(label="Intel UHD Graphics 630 (i915) — Spaced Monitor, no root",
                       xalign=0)
    title.get_style_context().add_class("card-title")
    outer.pack_start(title, False, False, 0)

    cards = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    for cls in (GpuCard, GpuMemoryCard):
        card = cls(pal)
        card.update(snap)
        cards.pack_start(card, True, True, 0)
    temp_card = TemperatureCard(pal)
    for _ in range(120):
        temp_card.update(snap)
    temp_card.set_size_request(360, 150)
    cards.pack_start(temp_card, True, True, 0)
    outer.pack_start(cards, False, False, 0)

    page = HardwarePage(pal)
    page.update(snap)
    page.set_size_request(-1, 460)
    outer.pack_start(page, True, True, 0)
    return outer


def capture(box, path, pal):
    path.parent.mkdir(parents=True, exist_ok=True)
    off = Gtk.OffscreenWindow()
    off.set_size_request(1180, 760)
    screen = off.get_style_context().get_screen()
    theme_mod.apply_css(pal, screen=screen)
    off.add(box)
    _show(off)
    off.queue_resize()

    done = [False]

    def _grab():
        surface = off.get_surface()
        if surface is not None:
            surface.write_to_png(str(path))
        off.close()
        Gtk.main_quit()
        done[0] = True
        return False

    GLib.timeout_add(150, _grab)
    Gtk.main()
    return done[0] and path.exists() and path.stat().st_size > 20 * 1024


def main():
    gpu = build_gpu()
    snap = build_snapshot(gpu)
    pal = theme_mod.palette("dark")
    box = build_window(pal, snap)
    if not capture(box, OUT, pal):
        print(f"FAIL: {OUT} missing or too small", file=sys.stderr)
        return 1
    print(f"OK: {OUT} ({OUT.stat().st_size} bytes) "
          f"busy={gpu.percent} freq={gpu.freq_mhz} power={gpu.power_w} "
          f"shared={gpu.shared} temp={gpu.temp_c}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
