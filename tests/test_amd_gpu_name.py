# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""AMD cards get GPU Manager's friendly name from lspci, cached per device.

The fake sysfs mirrors bigboy's Ryzen 610M (0000:10:00.0 behind AMD's
Internal GPP Bridge): "Raphael [Radeon 610M]" reads as "AMD Radeon 610M",
never "AMD GPU (0000:10:00.0)".
"""
import os
import tempfile
import unittest
from unittest.mock import patch

from spaced_monitor import collect
from spaced_monitor.collect import all_gpus

RAPHAEL = ("0000:10:00.0 VGA compatible controller [0300]: Advanced Micro "
           "Devices, Inc. [AMD/ATI] Raphael [Radeon 610M] [1002:164e] (rev cb)")


def raphael_run(cmd, timeout=None):
    """Fake lspci: only the Radeon device answers with its name."""
    if cmd[:1] == ["lspci"] and cmd[-1] == "0000:10:00.0":
        return RAPHAEL
    return ""


def amd_card(tmp, addr="0000:10:00.0"):
    """One AMD device under fake sysfs, exposed as class/drm/card0."""
    dev = os.path.join(tmp, "devices", "pci0000:00", "0000:00:08.1", addr)
    os.makedirs(dev, exist_ok=True)
    with open(os.path.join(dev, "vendor"), "w", encoding="utf-8") as fh:
        fh.write("0x1002\n")
    card = os.path.join(tmp, "class", "drm", "card0")
    os.makedirs(card, exist_ok=True)
    if not os.path.lexists(os.path.join(card, "device")):
        os.symlink(dev, os.path.join(card, "device"))
    return os.path.join(tmp, "class", "drm")


class AmdNameTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        collect._GPU_NAME.clear()

    def names(self, run, root):
        with patch("spaced_monitor.nvml.device_count", return_value=0):
            return [g.name for g in all_gpus(run, root)]

    def test_raphael_reads_amd_radeon_610m(self):
        self.assertEqual(self.names(raphael_run, amd_card(self.tmp)),
                         ["AMD Radeon 610M"])

    def test_lspci_missing_keeps_the_old_fallback(self):
        def broken(cmd, timeout=None):
            raise OSError("lspci not installed")
        self.assertEqual(self.names(broken, amd_card(self.tmp)),
                         ["AMD GPU (0000:10:00.0)"])

    def test_lspci_silent_keeps_the_old_fallback(self):
        self.assertEqual(self.names(lambda cmd, timeout=None: "", amd_card(self.tmp)),
                         ["AMD GPU (0000:10:00.0)"])

    def test_lspci_runs_once_for_several_refreshes(self):
        root = amd_card(self.tmp)
        calls = []

        def counting(cmd, timeout=None):
            calls.append(cmd)
            return RAPHAEL if cmd[-1] == "0000:10:00.0" else ""

        for _ in range(5):
            self.assertEqual(self.names(counting, root), ["AMD Radeon 610M"])
        self.assertEqual(1, len([c for c in calls if c[-1] == "0000:10:00.0"]))

    def test_name_already_starting_with_amd_is_not_doubled(self):
        root = amd_card(self.tmp)
        line = ("0000:10:00.0 VGA compatible controller [0300]: Advanced Micro "
                "Devices, Inc. [AMD/ATI] [AMD Radeon VII] [1002:1636] (rev ff)")

        def run(cmd, timeout=None):
            return line if cmd[-1] == "0000:10:00.0" else ""

        self.assertEqual(self.names(run, root), ["AMD Radeon VII"])


if __name__ == "__main__":
    unittest.main()