# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Offline guards for the never-tested Intel-GPU reader helpers in collect.py.

RateSampler._rate/_net_by_iface/_net_totals/_root_usage run against an
injected fake ps (no psutil); IntelGpu.is_intel/augment/_busy/_power/
_power_zone/_shared_total run against temp sysfs trees, an injected clock
and power_root. Nothing here touches the real system GPU, psutil or root
(f518). The public collectors, parsers and f511 reader helpers are already
guarded elsewhere and are not re-tested here.
"""

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from spaced_monitor import collect as c
from spaced_monitor.collect import GpuInfo, IntelGpu, RateSampler


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)


class _FakePs:
    """psutil stand-in: net_io_counters(pernic=True), disk_usage('/')."""

    def __init__(self, net=None, used=None, total=None, raise_usage=False):
        self._net = net or {}
        self._used = used
        self._total = total
        self._raise = raise_usage

    def net_io_counters(self, pernic=False):
        return {name: SimpleNamespace(bytes_recv=rx, bytes_sent=tx)
                for name, (rx, tx) in self._net.items()}

    def disk_usage(self, mount):
        if self._raise:
            raise OSError("no root filesystem")
        return SimpleNamespace(used=self._used, total=self._total)


class _Clock:
    def __init__(self, start=100.0):
        self.t = start

    def __call__(self):
        return self.t


class TestRateSamplerRate(unittest.TestCase):
    def test_reset_counter_gives_zero_never_negative(self):
        assert RateSampler._rate(10.0, 5.0, 2.0) == 0.0

    def test_nonpositive_dt_gives_zero(self):
        assert RateSampler._rate(5.0, 10.0, 0.0) == 0.0
        assert RateSampler._rate(5.0, 10.0, -1.0) == 0.0

    def test_normal_delta(self):
        assert RateSampler._rate(5.0, 10.0, 2.0) == 2.5


class TestRateSamplerNet(unittest.TestCase):
    NET = {"lo": (1, 1), "lo:foo": (1, 1), "veth123": (2, 2), "docker0": (3, 3),
           "virbr0": (1, 1), "tap0": (1, 1), "br-0": (1, 1), "enp1s0": (500, 700)}

    def test_net_by_iface_drops_virtual_interfaces(self):
        sampler = RateSampler(_FakePs(net=self.NET))
        assert sampler._net_by_iface() == {"enp1s0": (500, 700)}

    def test_net_totals_sum_real_interfaces(self):
        sampler = RateSampler(_FakePs(net=self.NET))
        assert sampler._net_totals() == (500, 700)


class TestRateSamplerRootUsage(unittest.TestCase):
    def test_root_usage_success(self):
        sampler = RateSampler(_FakePs(used=123, total=456))
        assert sampler._root_usage() == (123, 456)

    def test_root_usage_oserror_gives_none_pair(self):
        sampler = RateSampler(_FakePs(raise_usage=True))
        assert sampler._root_usage() == (None, None)


class TestIntelGpuIsIntel(unittest.TestCase):
    def setUp(self):
        self.gpu = IntelGpu(drm_root="/nonexistent", power_root="/nonexistent",
                            clock=_Clock(), mem_total=None)

    def test_intel_vendor_true(self):
        assert self.gpu.is_intel("0x8086")

    def test_mixed_case_true(self):
        assert self.gpu.is_intel("0X8086")

    def test_other_vendor_false(self):
        assert not self.gpu.is_intel("0x10de")

    def test_none_false(self):
        assert not self.gpu.is_intel(None)


class TestIntelGpuAugment(unittest.TestCase):
    MEM = 8 * 1024 ** 3

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.card = os.path.join(self.tmp.name, "card0")
        self.power_root = os.path.join(self.tmp.name, "powercap")
        zone = os.path.join(self.power_root, "intel-rapl:0:0")
        _write(os.path.join(self.card, "gt", "gt0", "rc6_residency_ms"), "100\n")
        _write(os.path.join(self.card, "gt", "gt0", "gt_act_freq_mhz"), "950\n")
        _write(os.path.join(self.card, "gt", "gt0", "gt_cur_freq_mhz"), "900\n")
        _write(os.path.join(self.card, "gt", "gt0", "gt_max_freq_mhz"), "1100\n")
        _write(os.path.join(zone, "name"), "gpu\n")
        _write(os.path.join(zone, "energy_uj"), "1000000\n")
        _write(os.path.join(zone, "max_energy_range_uj"), "2000000\n")
        self.clock = _Clock(100.0)
        self.gpu = IntelGpu(drm_root=os.path.join(self.tmp.name, "drm"),
                            power_root=self.power_root,
                            clock=self.clock, mem_total=self.MEM)

    def _reinit(self, path, value):
        with open(path, "w") as fh:
            fh.write(value)

    def _augment(self):
        base = GpuInfo("iGPU", None, None, None, None, None)
        return self.gpu.augment(self.card, base)

    def test_first_sample_baseline(self):
        gpu = self._augment()
        assert gpu.percent is None           # first sample only primes the rc6 baseline
        assert gpu.freq_mhz == 950.0         # gt_act beats gt_cur
        assert gpu.freq_max_mhz == 1100.0
        assert gpu.mem_total == self.MEM
        assert gpu.mem_used is None
        assert gpu.shared is True
        assert gpu.power_w is None           # first energy sample has no delta

    def test_gt_act_freq_beats_gt_cur_freq(self):
        gpu = self._augment()
        assert gpu.freq_mhz == 950.0
        os.remove(os.path.join(self.card, "gt", "gt0", "gt_act_freq_mhz"))
        gpu = self._augment()
        assert gpu.freq_mhz == 900.0

    def test_second_sample_busy_and_power(self):
        self._augment()
        self._reinit(os.path.join(self.card, "gt", "gt0", "rc6_residency_ms"), "150")
        self._reinit(os.path.join(self.power_root, "intel-rapl:0:0", "energy_uj"), "1500000")
        self.clock.t = 101.0
        gpu = self._augment()
        assert gpu.percent == 95.0           # 50 ms rc6 idle of 1000 ms
        assert gpu.power_w == 0.5            # 500000 uJ / 1 s / 1e6

    def test_rc6_counter_reset_reads_unavailable(self):
        self._augment()
        self._reinit(os.path.join(self.card, "gt", "gt0", "rc6_residency_ms"), "150")
        self.clock.t = 101.0
        self._augment()
        self._reinit(os.path.join(self.card, "gt", "gt0", "rc6_residency_ms"), "50")
        self.clock.t = 102.0
        gpu = self._augment()
        assert gpu.percent is None           # reset: the old delta is meaningless, re-primed

    def test_energy_wrap_uses_max_energy_range(self):
        self._augment()
        self._reinit(os.path.join(self.power_root, "intel-rapl:0:0", "energy_uj"), "1500000")
        self.clock.t = 101.0
        self._augment()
        self._reinit(os.path.join(self.power_root, "intel-rapl:0:0", "energy_uj"), "1200000")
        self.clock.t = 102.0
        gpu = self._augment()
        assert gpu.power_w == 1.7            # delta + range: -300000 + 2000000 uJ

    def test_old_kernel_layout_without_gt_dir(self):
        legacy = tempfile.TemporaryDirectory()
        self.addCleanup(legacy.cleanup)
        card = os.path.join(legacy.name, "card0")
        _write(os.path.join(card, "power", "rc6_residency_ms"), "100")
        _write(os.path.join(card, "gt_cur_freq_mhz"), "900")
        _write(os.path.join(card, "gt_max_freq_mhz"), "1100")
        clock = _Clock(100.0)
        gpu = IntelGpu(drm_root=legacy.name, power_root=os.path.join(legacy.name, "none"),
                       clock=clock, mem_total=self.MEM)
        first = gpu.augment(card, GpuInfo("iGPU", None, None, None, None, None))
        assert first.percent is None         # first sample only primes the rc6 baseline
        assert first.freq_mhz == 900.0
        assert first.freq_max_mhz == 1100.0
        assert first.power_w is None         # no powercap zone
        self._reinit(os.path.join(card, "power", "rc6_residency_ms"), "150")
        clock.t = 101.0
        second = gpu.augment(card, GpuInfo("iGPU", None, None, None, None, None))
        assert second.percent == 95.0


class TestIntelGpuPowerZone(unittest.TestCase):
    def _zone_with_name(self, root, suffix, name):
        zone = os.path.join(root, f"intel-rapl:0:{suffix}")
        _write(os.path.join(zone, "name"), name + "\n")
        return zone

    def test_gpu_uncore_gt_names_match_case_insensitive(self):
        for wanted in ("gpu", "GPU", "uncore", "gt"):
            with tempfile.TemporaryDirectory() as tmp:
                zone = self._zone_with_name(tmp, "0", wanted)
                gpu = IntelGpu(power_root=tmp)
                assert gpu._power_zone() == zone, wanted

    def test_cpu_name_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._zone_with_name(tmp, "0", "cpu")
            assert IntelGpu(power_root=tmp)._power_zone() is None

    def test_picks_gpu_zone_among_siblings(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._zone_with_name(tmp, "0", "cpu")
            zone = self._zone_with_name(tmp, "1", "GPU")
            assert IntelGpu(power_root=tmp)._power_zone() == zone

    def test_missing_root_is_none(self):
        gpu = IntelGpu(power_root="/nonexistent-power-root")
        assert gpu._power_zone() is None


class TestIntelGpuSharedTotal(unittest.TestCase):
    def test_constructor_mem_total_wins(self):
        gpu = IntelGpu(drm_root="/nonexistent", power_root="/nonexistent",
                       clock=_Clock(), mem_total=123456789)
        assert gpu._shared_total() == 123456789

    def test_aperture_size_fallback(self):
        gpu = IntelGpu(drm_root="/nonexistent", power_root="/nonexistent",
                       clock=_Clock(), mem_total=None)
        with mock.patch.object(c, "_read_num", return_value=4294967296):
            assert gpu._shared_total() == 4294967296

    def test_meminfo_fallback_is_plausible(self):
        gpu = IntelGpu(drm_root="/nonexistent", power_root="/nonexistent",
                       clock=_Clock(), mem_total=None)
        with mock.patch.object(c, "_read_num", return_value=None):
            total = gpu._shared_total()
        assert isinstance(total, int)
        assert total > 0                     # real /proc/meminfo on any Linux box


if __name__ == "__main__":
    unittest.main()
