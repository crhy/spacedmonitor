# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Offline guards for the never-tested sensor_name and gpu_devices helpers.

spaced_monitor/devices.py is GTK-independent (it imports only deque, Path,
spaced_monitor.format and spaced_monitor.collect.ram_temperatures), so the two
helpers are called directly (f506). No test before this referenced them (per-
function word-boundary grep over tests/ showed zero refs). device_rows,
device_metrics and History are already pinned by tests/test_device_details.py
and tests/test_monitor_upgrades.py and are not re-tested here.
"""

import unittest
from types import SimpleNamespace

from spaced_monitor.collect import Temperature
from spaced_monitor.devices import gpu_devices, sensor_name


def temp(chip, label, source=""):
    return Temperature(chip=chip, label=label, celsius=42.0, source=source)


class TestGpuDevices(unittest.TestCase):
    def test_snap_gpus_list_returned_as_is(self):
        gpus = [SimpleNamespace(name="gpu0"), SimpleNamespace(name="gpu1")]
        snap = SimpleNamespace(gpus=gpus, gpu=None)
        got = gpu_devices(snap)
        self.assertIs(got, gpus)
        self.assertEqual([g.name for g in got], ["gpu0", "gpu1"])

    def test_single_gpu_wrapped_when_no_list(self):
        gpu = SimpleNamespace(name="gpu0")
        for gpus in ([], None):
            snap = SimpleNamespace(gpus=gpus, gpu=gpu)
            got = gpu_devices(snap)
            self.assertEqual(len(got), 1)
            self.assertIs(got[0], gpu)

    def test_no_gpu_at_all_is_empty_list(self):
        gpus = []
        snap = SimpleNamespace(gpus=gpus, gpu=None)
        got = gpu_devices(snap)
        self.assertEqual(got, [])
        self.assertIsNot(got, gpus)


class TestSensorName(unittest.TestCase):
    def test_empty_source_has_no_trailing_separator(self):
        self.assertEqual(sensor_name(temp("k10temp", "Tctl")), "k10temp · Tctl")

    def test_coretemp_hwmon_path_extracts_coretemp_0(self):
        t = temp("k10temp", "Tctl",
                 source="/sys/devices/platform/coretemp.0/hwmon/hwmon5/temp1_input")
        self.assertEqual(sensor_name(t), "k10temp · Tctl · coretemp.0")

    def test_class_hwmon_path_extracts_first_hwmon_segment(self):
        t = temp("nv1", "GPU temp", source="/sys/class/hwmon/hwmon2/temp1_input")
        # first "/hwmon/" split -> "/sys/class" -> "class"; a last-split would
        # have produced "hwmon".
        self.assertEqual(sensor_name(t), "nv1 · GPU temp · class")

    def test_repeated_hwmon_component_uses_first_split(self):
        t = temp("k10temp", "Tctl",
                 source="/sys/devices/virtual/hwmon/hwmon-extended/hwmon/hwmon0/temp1_input")
        # first split -> "/sys/devices/virtual" -> "virtual"; a last-split would
        # have produced "hwmon-extended".
        self.assertEqual(sensor_name(t), "k10temp · Tctl · virtual")


if __name__ == "__main__":
    unittest.main()
