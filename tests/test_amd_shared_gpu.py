# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Built-in AMD GPUs show reserved VRAM plus borrowed GTT as shared memory.

The fake sysfs mirrors bigboy's Ryzen 610M (0000:10:00.0 behind AMD's
Internal GPP Bridge) and its figures: 24 + 14 MiB used of 512 + 47757 MiB.
"""
import os
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch

from spaced_monitor import format as fmt
from spaced_monitor.collect import amd_gpu, all_gpus
from spaced_monitor.devices import device_rows, device_metrics
from tests.ui_smoke import _mock_snapshot

MIB = 1024 ** 2

GPP_BRIDGE = ("0000:00:08.1 PCI bridge [0604]: Advanced Micro Devices, Inc. "
              "[AMD] Raphael/Granite Ridge Internal GPP Bridge to Bus [C:A] [1022:14dd]")


def gpp_run(cmd, timeout=None):
    """Fake lspci: the Internal GPP bridge answers with its name, nothing else."""
    if cmd[:1] == ["lspci"] and cmd[-1] == "0000:00:08.1":
        return GPP_BRIDGE
    return ""


def plain_bridge_run(cmd, timeout=None):
    """Fake lspci for a plain (non-internal) bridge: no shared marking."""
    if cmd[:1] == ["lspci"]:
        return ("0000:00:01.1 PCI bridge [0604]: Advanced Micro Devices, Inc. "
                "[AMD] GPP Bridge [1022:14db]")
    return ""


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def topology(tmp, addr, parent, vendor="0x1002", cls="0x030000",
             vram=(24, 512), gtt=(14, 47757)):
    """One PCI device under fake sysfs, exposed as class/drm/card0.

    *parent* "pci0000:00" puts the device on the root bus; otherwise it sits
    behind the named bridge. Returns the drm root for the collectors.
    """
    base = os.path.join(tmp, "devices", "pci0000:00")
    dev = os.path.join(base, addr) if parent == "pci0000:00" else os.path.join(base, parent, addr)
    write(os.path.join(dev, "vendor"), vendor + "\n")
    write(os.path.join(dev, "class"), cls + "\n")
    write(os.path.join(dev, "gpu_busy_percent"), "42\n")
    for name, figures in (("mem_info_vram", vram), ("mem_info_gtt", gtt)):
        for suffix, value in zip(("used", "total"), figures):
            if value is not None:
                write(os.path.join(dev, f"{name}_{suffix}"), str(value * MIB) + "\n")
    card = os.path.join(tmp, "class", "drm", "card0")
    os.makedirs(card, exist_ok=True)
    link = os.path.join(card, "device")
    if not os.path.lexists(link):
        os.symlink(dev, link)
    return os.path.join(tmp, "class", "drm")


class BuiltInAmdTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def test_builtin_radeon_shows_vram_plus_gtt(self):
        root = topology(self.tmp, "0000:10:00.0", "0000:00:08.1")
        info = amd_gpu(root=root, run=gpp_run)
        self.assertTrue(info.shared)
        self.assertEqual(info.mem_used, 38 * MIB)
        self.assertEqual(info.mem_total, 48269 * MIB)
        self.assertEqual(fmt.pair_shared(info.mem_used, info.mem_total), "38 MB / 47 GB")

    def test_all_gpus_marks_builtin_shared(self):
        root = topology(self.tmp, "0000:10:00.0", "0000:00:08.1")
        with patch("spaced_monitor.nvml.device_count", return_value=0):
            info = all_gpus(gpp_run, root)[0]
        self.assertTrue(info.shared)
        self.assertEqual(info.mem_used, 38 * MIB)
        self.assertEqual(info.mem_total, 48269 * MIB)

    def test_discrete_amd_stays_vram_only(self):
        root = topology(self.tmp, "0000:01:00.0", "0000:00:01.1")
        info = amd_gpu(root=root, run=plain_bridge_run)
        self.assertFalse(info.shared)
        self.assertEqual(info.mem_used, 24 * MIB)
        self.assertEqual(info.mem_total, 512 * MIB)

    def test_root_bus_amd_is_shared_without_lspci(self):
        root = topology(self.tmp, "0000:00:02.0", "pci0000:00")
        info = amd_gpu(root=root)
        self.assertTrue(info.shared)
        self.assertEqual(info.mem_used, 38 * MIB)

    def test_root_bus_3d_controller_stays_discrete(self):
        root = topology(self.tmp, "0000:00:02.0", "pci0000:00", cls="0x030200")
        info = amd_gpu(root=root)
        self.assertFalse(info.shared)
        self.assertEqual(info.mem_total, 512 * MIB)

    def test_builtin_without_memory_files_stays_empty(self):
        root = topology(self.tmp, "0000:10:00.0", "0000:00:08.1",
                        vram=(None, None), gtt=(None, None))
        info = amd_gpu(root=root, run=gpp_run)
        self.assertTrue(info.shared)
        self.assertIsNone(info.mem_used)
        self.assertIsNone(info.mem_total)

    def test_intel_card_untouched(self):
        root = topology(self.tmp, "0000:00:02.0", "pci0000:00", vendor="0x8086",
                        vram=(None, None), gtt=(None, None))
        with patch("spaced_monitor.nvml.device_count", return_value=0):
            info = all_gpus(lambda cmd, timeout=None: "", root)[0]
        self.assertFalse(info.shared)
        self.assertIsNone(info.mem_used)
        self.assertIsNone(info.mem_total)


class SharedDisplayTests(unittest.TestCase):
    """The shared figures reach the card title, page line and device rows."""

    def shared_gpu(self, **kwargs):
        snap = _mock_snapshot()
        gpu = replace(snap.gpu, device_id="igpu", shared=True,
                      mem_used=38 * MIB, mem_total=48269 * MIB, **kwargs)
        return replace(snap, gpu=gpu, gpus=[gpu])

    def test_device_rows_show_shared_usage(self):
        rows = device_rows(self.shared_gpu())
        title, summary, detail = rows["vram:igpu"]
        self.assertTrue(title.startswith("Shared memory"))
        self.assertEqual(summary, "38 MB / 47 GB")
        self.assertIn(("Used / total", "38 MB / 47 GB"), detail)

    def test_device_metrics_show_used_and_available(self):
        metrics = device_metrics(self.shared_gpu(), "vram:igpu")
        self.assertEqual([name for name, *_ in metrics], ["Used", "Available"])

    def test_intel_shared_rows_keep_the_i915_wording(self):
        snap = _mock_snapshot()
        gpu = replace(snap.gpu, device_id="igpu", shared=True, mem_used=None,
                      mem_total=16 * 1024 ** 3)
        rows = device_rows(replace(snap, gpu=gpu, gpus=[gpu]))
        self.assertEqual(rows["vram:igpu"][1], "16.0 GB")
        self.assertEqual(device_metrics(replace(snap, gpu=gpu, gpus=[gpu]), "vram:igpu")[0][0],
                         "Shared memory")


if __name__ == "__main__":
    unittest.main()

class IntegratedLookupIsCached(unittest.TestCase):
    def test_lspci_runs_once_per_device(self):
        import tempfile
        from spaced_monitor import collect
        calls = []
        with tempfile.TemporaryDirectory() as root:
            dev = os.path.join(root, "0000:00:08.1", "0000:10:00.0")
            os.makedirs(dev)
            run = lambda args: calls.append(args) or "00:08.1 PCI bridge: AMD Internal GPP Bridge"
            collect._INTEGRATED.clear()
            for _ in range(5):
                self.assertTrue(collect._amd_integrated(dev, run))
        self.assertEqual(1, len(calls))
