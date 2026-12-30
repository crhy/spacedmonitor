# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Offline guards for the never-tested sysfs/command readers in collect.py.

These helpers read sysfs/proc or shell out; none of them need a GPU, NVML,
psutil or gi. They are exercised directly with temp fixtures and a patched
subprocess.run (f511). The already-pinned parsers and public collectors are
not re-tested here.
"""

import os
import tempfile
import unittest
from unittest import mock

from spaced_monitor import collect as c


class TestVirtualInterface(unittest.TestCase):
    def test_loopback_variants_true(self):
        assert c._virtual_interface("lo")
        assert c._virtual_interface("lo:")
        assert c._virtual_interface("lo:x")

    def test_container_vm_plumbing_true(self):
        for name in ("veth1a2b", "docker0", "virbr0", "tap0", "br-abc", "vnet0"):
            assert c._virtual_interface(name), name

    def test_real_interfaces_false(self):
        for name in ("eth0", "wlan0", "enp3s0"):
            assert not c._virtual_interface(name), name


class TestHwReading(unittest.TestCase):
    def test_source_defaults_to_empty(self):
        r = c._HwReading("k10temp", 45.0)
        assert r.label == "k10temp"
        assert r.current == 45.0
        assert r.source == ""

    def test_source_given(self):
        r = c._HwReading("acpitz", 50.0, "hwmon0")
        assert r.source == "hwmon0"


class TestReadFirst(unittest.TestCase):
    def test_first_line_only(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "device")
            with open(path, "w") as f:
                f.write("0x3e92\nsecond line\n")
            got = c._read_first(path)
            assert got == "0x3e92"
            assert "second" not in got

    def test_strips_trailing(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "v")
            with open(path, "w") as f:
                f.write("  123  \n")
            assert c._read_first(path) == "123"

    def test_missing_is_none(self):
        assert c._read_first("/nonexistent/spacedmonitor-f511/device") is None


class TestFirstReadable(unittest.TestCase):
    def test_skips_missing_and_directory(self):
        with tempfile.TemporaryDirectory() as d:
            missing = os.path.join(d, "nope")
            good = os.path.join(d, "good")
            with open(good, "w") as f:
                f.write("x")
            assert c._first_readable([missing, d, good]) == good

    def test_none_when_nothing_qualifies(self):
        assert c._first_readable(["/nonexistent/f511-a", "/nonexistent/f511-b"]) is None


class TestDefaultRead(unittest.TestCase):
    def test_verbatim_keeps_trailing_newline(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "f")
            with open(path, "w") as f:
                f.write("a\nb\n")
            assert c._default_read(path) == "a\nb\n"


class TestDefaultRun(unittest.TestCase):
    def test_pins_argv_timeout_and_flags(self):
        captured = {}

        class _Res:
            stdout = "OUT"
            stderr = "ERR"

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            captured.update(kwargs)
            return _Res()

        with mock.patch("spaced_monitor.collect.subprocess.run", side_effect=fake_run):
            out = c._default_run(["lspci", "-x"])
        assert out == "OUT"                      # stdout only, never stderr
        assert captured["cmd"] == ["lspci", "-x"]
        assert captured["timeout"] == 2.0        # documented default
        assert captured["capture_output"] is True
        assert captured["text"] is True
        assert captured["check"] is False

    def test_explicit_timeout_passed_through(self):
        captured = {}

        class _Res:
            stdout = "X"

        def fake_run(cmd, **kwargs):
            captured.update(kwargs)
            return _Res()

        with mock.patch("spaced_monitor.collect.subprocess.run", side_effect=fake_run):
            assert c._default_run(["x"], timeout=5.0) == "X"
        assert captured["timeout"] == 5.0


class _FakeFast:
    def __init__(self, result):
        self.result = result
        self.calls = 0
        self.last_cpu_only = None

    def sensors_temperatures(self, cpu_only=False):
        self.calls += 1
        self.last_cpu_only = cpu_only
        return self.result


class _FakePs:
    def __init__(self, temps):
        self.temps = temps
        self.sensors_calls = 0
        self.other = "ps-other"

    def sensors_temperatures(self):
        self.sensors_calls += 1
        return self.temps


class TestSensorsOnce(unittest.TestCase):
    def test_fast_dict_used_and_cached_once(self):
        fast = _FakeFast({"cpu": [c._HwReading("c", 40.0)]})
        ps = _FakePs({"other": []})
        s = c._SensorsOnce(ps, fast=fast)
        first = s.sensors_temperatures()
        assert "cpu" in first
        assert s.sensors_temperatures() is first       # cached, no re-probe
        assert fast.calls == 1
        assert ps.sensors_calls == 0                   # never fell back

    def test_fast_receives_cpu_only(self):
        fast = _FakeFast({"cpu": []})
        s = c._SensorsOnce(_FakePs({}), fast=fast, cpu_only=True)
        s.sensors_temperatures()
        assert fast.last_cpu_only is True

    def test_fast_empty_falls_back_to_ps(self):
        fast = _FakeFast({})
        ps = _FakePs({"ps_only": [c._HwReading("p", 55.0)]})
        s = c._SensorsOnce(ps, fast=fast)
        temps = s.sensors_temperatures()
        assert "ps_only" in temps
        assert ps.sensors_calls == 1

    def test_ps_only_used_when_no_fast(self):
        ps = _FakePs({"ps": [c._HwReading("p", 60.0)]})
        s = c._SensorsOnce(ps)
        assert "ps" in s.sensors_temperatures()
        assert ps.sensors_calls == 1

    def test_attribute_proxy_to_ps(self):
        s = c._SensorsOnce(_FakePs({}))
        assert s.other == "ps-other"


class TestIntelGpuName(unittest.TestCase):
    def _dev_dir(self, d, device):
        dev = os.path.join(d, "dev")
        os.makedirs(dev)
        with open(os.path.join(dev, "device"), "w") as f:
            f.write(device)
        return dev

    def _ids(self, d, text):
        path = os.path.join(d, "pci.ids")
        with open(path, "w") as f:
            f.write(text)
        return path

    def test_bracket_model_wins(self):
        with tempfile.TemporaryDirectory() as d:
            dev = self._dev_dir(d, "0x3e92\n")
            ids = self._ids(d, "\t8086  Intel Corporation\n"
                               "\t\t3e92  CoffeeLake-S GT2 [UHD Graphics 630]\n")
            assert c.intel_gpu_name(dev, (ids,)) == "Intel UHD Graphics 630"

    def test_unopenable_ids_path_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            dev = self._dev_dir(d, "0x3e92\n")
            ids = self._ids(d, "\t8086  Intel Corporation\n"
                               "\t\t3e92  CoffeeLake-S GT2 [UHD Graphics 630]\n")
            got = c.intel_gpu_name(dev, ("/nonexistent/f511.pci.ids", ids))
            assert got == "Intel UHD Graphics 630"

    def test_non_hex_device_id_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            dev = self._dev_dir(d, "zzzz\n")
            ids = self._ids(d, "\t8086  Intel Corporation\n"
                               "\t\t3e92  CoffeeLake-S GT2 [UHD Graphics 630]\n")
            assert c.intel_gpu_name(dev, (ids,)) is None

    def test_wanted_id_under_other_vendor_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            dev = self._dev_dir(d, "0x3e92\n")
            ids = self._ids(d, "\t10de  NVIDIA Corporation\n"
                               "\t\t3e92  Tesla\n"
                               "\t8086  Intel Corporation\n"
                               "\t\t1234  UHD Graphics\n")
            assert c.intel_gpu_name(dev, (ids,)) is None

    def test_block_ends_at_next_vendor(self):
        with tempfile.TemporaryDirectory() as d:
            dev = self._dev_dir(d, "0x3e92\n")
            ids = self._ids(d, "\t8086  Intel Corporation\n"
                               "\t10de  NVIDIA Corporation\n"
                               "\t\t3e92  Tesla\n")
            assert c.intel_gpu_name(dev, (ids,)) is None


if __name__ == "__main__":
    unittest.main()
