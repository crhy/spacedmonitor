# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Offline guards for the never-tested cadence helpers of collect.py.

Sampler._interfaces/_gpu_extra and HwmonTemps._discover are only ever driven
indirectly through Sampler.sample() and HwmonTemps.sensors_temperatures();
nothing tests them directly (_interfaces/_gpu_extra/def _discover have zero
word-boundary refs in tests/). They run here against an injected fake ps,
injected iface/gpu_extra probes, a temp hwmon tree and an injected clock -
never psutil (f527). The public paths (TestSnapshot, HwmonTempsReader), the
RateSampler and IntelGpu internals (f521/f518) and the f511 reader helpers
are not re-tested here.
"""

import os
import tempfile
import types
import unittest

from spaced_monitor.collect import GpuExtra, HwmonTemps, Sampler, Interface


def io(bytes_sent=0, bytes_recv=0):
    """A psutil-like snetio entry (same recipe as tests/test_collect_devices.py)."""
    return types.SimpleNamespace(bytes_sent=bytes_sent, bytes_recv=bytes_recv)


def fake_ps(net=None, disk=(0, 0), usage=(1000, 4000)):
    """Fake ps object: only what Sampler.__init__ and _rates.sample() touch."""
    return types.SimpleNamespace(
        disk_io_counters=lambda: types.SimpleNamespace(
            read_bytes=disk[0], write_bytes=disk[1]),
        net_io_counters=lambda pernic=True: net or {},
        disk_usage=lambda path: types.SimpleNamespace(used=usage[0], total=usage[1]),
    )


class _FakeClock:
    """Manually advanced monotonic clock."""

    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


class TestInterfaces(unittest.TestCase):
    """Sampler._interfaces(): one Interface per rate, sorted, with the cached address."""

    def _sampler(self, iface_fn):
        ps = fake_ps(net={"eth0": io(10, 20), "wlan0": io(5, 6), "lo": io(9, 9)})
        return Sampler(ps=ps, read=lambda p: "", clock=_FakeClock(0.0),
                       gpu_fn=lambda: None, gpu_extra_fn=lambda: None,
                       iface_fn=iface_fn)

    def test_empty_before_first_rate_sample(self):
        calls = []
        s = self._sampler(lambda: (calls.append(1), {"eth0": "10.0.0.2"})[1])
        self.assertEqual(s._rates.per_interface, {})
        self.assertEqual(s._interfaces(), [])  # no rates yet: nothing to report
        self.assertEqual(len(calls), 1)  # the address probe still ran once

    def test_sorted_names_address_dict_and_missing_address(self):
        s = self._sampler(lambda: {"eth0": "10.0.0.2"})
        s._rates.sample()  # per_interface is only filled by a rate sample
        self.assertEqual(sorted(s._rates.per_interface), ["eth0", "wlan0"])  # lo filtered
        self.assertEqual(
            [(i.name, i.address, i.rx_bps, i.tx_bps) for i in s._interfaces()],
            [("eth0", "10.0.0.2", 0.0, 0.0), ("wlan0", None, 0.0, 0.0)])
        for iface in s._interfaces():
            self.assertIsInstance(iface, Interface)

    def test_address_cache_probes_once_per_refresh(self):
        calls = []

        def iface_fn():
            calls.append(1)
            return {"eth0": "10.0.0.2"}

        s = self._sampler(iface_fn)
        s._rates.sample()
        self.assertEqual([i.address for i in s._interfaces()], ["10.0.0.2", None])
        self.assertEqual(len(calls), 1)
        # A second plain call must NOT re-probe: replace the probe and watch the
        # old value survive.
        s._iface_fn = lambda: (calls.append(1), {"eth0": "10.0.0.99"})[1]
        self.assertEqual([i.address for i in s._interfaces()], ["10.0.0.2", None])
        self.assertEqual(len(calls), 1)
        # refresh=True (the slow cadence) probes again and returns the new addresses.
        self.assertEqual([i.address for i in s._interfaces(refresh=True)],
                         ["10.0.0.99", None])
        self.assertEqual(len(calls), 2)


class TestGpuExtra(unittest.TestCase):
    """Sampler._gpu_extra(): probe once, cache the result - None included."""

    def _sampler(self, gpu_extra_fn):
        return Sampler(ps=fake_ps(), read=lambda p: "", clock=_FakeClock(0.0),
                       gpu_fn=lambda: None, gpu_extra_fn=gpu_extra_fn,
                       iface_fn=lambda: {})

    def test_probe_runs_once_and_value_is_cached(self):
        calls = []
        extra = GpuExtra(driver="5611.5", link_gen="4", link_width="16")

        def gpu_extra_fn():
            calls.append(1)
            return extra

        s = self._sampler(gpu_extra_fn)
        self.assertIs(s._gpu_extra(), extra)
        self.assertIs(s._gpu_extra(), extra)
        self.assertEqual(len(calls), 1)

    def test_none_result_is_cached_too(self):
        calls = []

        def gpu_extra_fn():
            calls.append(1)
            return None

        s = self._sampler(gpu_extra_fn)
        self.assertIsNone(s._gpu_extra())
        self.assertIsNone(s._gpu_extra())
        self.assertEqual(len(calls), 1)
        # Even a fresh instance with a never-called probe starts clean:
        # the caching is per-Sampler, and the None above proved _extra_read
        # short-circuits the probe.
        s2 = self._sampler(gpu_extra_fn)
        self.assertIsNone(s2._gpu_extra())
        self.assertEqual(len(calls), 2)


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)


class TestHwmonDiscover(unittest.TestCase):
    """HwmonTemps._discover(): sorted chips, unnamed chip skipped, labels, injected clock."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="build")
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        # hwmon0: two readable temps, one labelled; hwmon1: "bad" reading;
        # hwmon2: empty name -> skipped entirely.
        _write(f"{self.root}/hwmon0/name", "k10temp\n")
        _write(f"{self.root}/hwmon0/temp1_input", "45000\n")
        _write(f"{self.root}/hwmon0/temp1_label", "Tctl\n")
        _write(f"{self.root}/hwmon0/temp2_input", "30000\n")
        _write(f"{self.root}/hwmon1/name", "it8665\n")
        _write(f"{self.root}/hwmon1/temp1_input", "bad\n")
        _write(f"{self.root}/hwmon2/name", "\n")
        self.hw = HwmonTemps(root=self.root, clock=lambda: 100.0)

    def test_discover_sorts_skips_and_takes_found_at_from_clock(self):
        self.hw._discover()
        self.assertEqual(
            [(chip, label, path) for chip, label, path in self.hw._inputs],
            [("k10temp", "Tctl", f"{self.root}/hwmon0/temp1_input"),
             ("k10temp", "", f"{self.root}/hwmon0/temp2_input"),
             ("it8665", "", f"{self.root}/hwmon1/temp1_input")])
        self.assertEqual(self.hw._found_at, 100.0)

    def test_bad_reading_discovered_but_dropped_when_read_back(self):
        self.hw._discover()
        temps = self.hw.sensors_temperatures()
        self.assertEqual(list(temps), ["k10temp"])
        self.assertEqual([(r.label, r.current) for r in temps["k10temp"]],
                         [("Tctl", 45.0), ("", 30.0)])


if __name__ == "__main__":
    unittest.main()
