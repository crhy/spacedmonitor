# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Intel integrated (i915) GPU reader: fake sysfs trees, no root.

rhY's report crhy/spaced#438: an i5-8500 + Intel UHD 630 showed "—" for usage,
temperature, power and VRAM and no GPU temperature line. These fixtures build
the sysfs trees such a PC exposes to a normal user and check the readings.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from spaced_monitor.collect import (
    IntelGpu, all_gpus, Snapshot, CpuInfo, MemInfo, DiskInfo, NetInfo, GpuInfo,
)
from spaced_monitor import format as fmt
from spaced_monitor.devices import device_rows, device_metrics


def write(path, text):
    """Write a fixture file, creating parent directories."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class FakeClock:
    """Manually advanced monotonic clock (seconds)."""

    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


class Fixtures(unittest.TestCase):
    """Base: silences NVML and builds fake DRM/powercap trees."""

    RAM = 16 * 1024**3

    def drm(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        return self._tmp.name

    def intel_card(self, root, name, vendor="0x8086", pdev="0000:00:02.0"):
        """A DRM card whose device symlink is named like its PCI slot.

        The slot address is what a client's fdinfo reports as drm-pdev, so the
        reader can match clients to this card instead of guessing.
        """
        card = Path(root) / name
        pci = Path(root) / "pci" / pdev
        card.mkdir(parents=True, exist_ok=True)
        pci.mkdir(parents=True, exist_ok=True)
        os.symlink(pci, card / "device")
        write(str(pci / "vendor"), vendor + "\n")
        return card, pci


@patch("spaced_monitor.nvml.device_count", return_value=0)
class TestGen9(Fixtures):
    """rhY's PC: a Gen9 UHD 630 with the older power/rc6_residency_ms layout."""

    def _tree(self, root):
        card, device = self.intel_card(root, "card0")
        # Older i915 sysfs layout: residency under cardN/power, freq under cardN.
        write(str(card / "power" / "rc6_residency_ms"), "1000\n")
        write(str(card / "gt_cur_freq_mhz"), "350\n")
        write(str(card / "gt_max_freq_mhz"), "1100\n")
        return card

    def test_busy_freq_shared(self, _count):
        root = self.drm()
        self._tree(root)
        clock = FakeClock(0.0)
        intel = IntelGpu(drm_root=root, power_root="no-such-powercap",
                         clock=clock, mem_total=self.RAM)
        # First sample only primes the rc6 delta: busy is unavailable ("—"),
        # never a fabricated 0%; watts are not known yet either.
        first = all_gpus(lambda *a, **k: "", root, intel=intel)
        self.assertEqual(len(first), 1)
        gpu = first[0]
        self.assertTrue(gpu.shared)
        # No PCI device id file here: the id is unknown, so the name is plain.
        self.assertEqual(gpu.name, "Intel graphics")
        self.assertIsNone(gpu.percent)
        # The rc6 figure is labelled an estimate next to the number it qualifies.
        self.assertIn("render-idle", gpu.usage_note)
        self.assertEqual(gpu.freq_mhz, 350.0)
        self.assertEqual(gpu.freq_max_mhz, 1100.0)
        self.assertEqual(gpu.mem_total, self.RAM)
        self.assertIsNone(gpu.mem_used)
        self.assertIsNone(gpu.power_w)

        # rc6 grew 4000 ms over 10 s of wall clock: idle 40%, busy 60%.
        card = Path(root) / "card0"
        write(str(card / "power" / "rc6_residency_ms"), "5000\n")
        clock.t = 10.0
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertAlmostEqual(gpu.percent, 60.0)

    def test_each_reading_optional(self, _count):
        root = self.drm()
        card, device = self.intel_card(root, "card0")
        clock = FakeClock(0.0)
        intel = IntelGpu(drm_root=root, power_root="no-such-powercap",
                         clock=clock, mem_total=self.RAM)
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertTrue(gpu.shared)
        self.assertIsNone(gpu.percent)              # no rc6 counter to derive busy from
        self.assertIsNone(gpu.freq_mhz)
        self.assertIsNone(gpu.freq_max_mhz)
        self.assertIsNone(gpu.power_w)
        self.assertEqual(gpu.mem_total, self.RAM)


@patch("spaced_monitor.nvml.device_count", return_value=0)
class TestIntelName(Fixtures):
    """crhy/spaced#438 follow-up: the iGPU card is named, never "(device)".

    The model comes from the PCI device id sysfs exposes, looked up in a
    pci.ids file (fake here, the system database on a real PC); a subsystem
    line of another vendor never leaks into the 8086 block.
    """

    IDS = ("# fake pci.ids\n"
           "03  VGA compatible controller\n"
           "\t00  VGA compatible controller\n"
           "8086  Intel Corporation\n"
           "\t0102  1D Integrated Graphics Controller\n"
           "\t\t8086 2007  Some laptop\n"
           "\t3e92  CoffeeLake-S GT2 [UHD Graphics 630]\n"
           "\t\t1028 0869  Vostro 3470\n"
           "80ee  Trident\n"
           "\t3e92  a same id under a DIFFERENT vendor\n")

    def _named(self, root, device_id):
        card, device = self.intel_card(root, "card0")
        write(str(device / "device"), device_id + "\n")
        ids = Path(root) / "pci.ids"
        write(str(ids), self.IDS)
        intel = IntelGpu(drm_root=root, power_root="no-such-powercap",
                         clock=FakeClock(0.0), mem_total=self.RAM)
        return all_gpus(lambda *a, **k: "", root, intel=intel, pci_ids=str(ids))[0]

    def test_gen9_named_from_pci_ids(self, _count):
        """rhY's UHD 630: Gen9 id 0x3e92 reads as the model, short like NVIDIA's."""
        gpu = self._named(self.drm(), "0x3e92")
        self.assertEqual(gpu.name, "Intel UHD Graphics 630")

    def test_unknown_id_falls_back_plain(self, _count):
        gpu = self._named(self.drm(), "0x1234")     # absent from the fake ids
        self.assertEqual(gpu.name, "Intel graphics")

    def test_missing_pci_ids_file_falls_back(self, _count):
        root = self.drm()
        card, device = self.intel_card(root, "card0")
        write(str(device / "device"), "0x3e92\n")
        intel = IntelGpu(drm_root=root, power_root="no-such-powercap",
                         clock=FakeClock(0.0), mem_total=self.RAM)
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel,
                       pci_ids=str(Path(root) / "no-such-pci.ids"))[0]
        self.assertEqual(gpu.name, "Intel graphics")


@patch("spaced_monitor.nvml.device_count", return_value=0)
class TestNewerLayout(Fixtures):
    """A newer kernel moves the render engine under cardN/gt/gt0."""

    def test_gt0_layout(self, _count):
        root = self.drm()
        card, _ = self.intel_card(root, "card1")
        gt0 = card / "gt" / "gt0"
        write(str(gt0 / "rc6_residency_ms"), "0\n")
        write(str(gt0 / "gt_act_freq_mhz"), "900\n")
        write(str(gt0 / "gt_max_freq_mhz"), "1050\n")
        clock = FakeClock(0.0)
        intel = IntelGpu(drm_root=root, power_root="no-such-powercap",
                         clock=clock, mem_total=self.RAM)
        all_gpus(lambda *a, **k: "", root, intel=intel)
        write(str(gt0 / "rc6_residency_ms"), "1000\n")
        clock.t = 2.0                                # 1000 ms idle over 2000 ms
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertAlmostEqual(gpu.percent, 50.0)
        self.assertEqual(gpu.freq_mhz, 900.0)        # act wins over cur
        self.assertEqual(gpu.freq_max_mhz, 1050.0)


@patch("spaced_monitor.nvml.device_count", return_value=0)
class TestXeDriver(Fixtures):
    """The xe driver: frequency under tile/gt/freq0, and no rc6 counter at all.

    crhy/spaced#471: xe exposes neither rc6_residency_ms nor the gt_*_freq_mhz
    files the i915 layout uses. Its GuC PC frequencies live under
    cardN/tileM/gtK/freq0/ in MHz. Without a residency counter, xe busy stays
    None ("—") — never a fabricated 0% — while the clock is still reported.
    """

    def test_xe_frequency_globbed(self, _count):
        root = self.drm()
        card, _ = self.intel_card(root, "card0")
        freq0 = card / "tile0" / "gt0" / "freq0"
        write(str(freq0 / "act_freq"), "400\n")
        write(str(freq0 / "cur_freq"), "350\n")
        write(str(freq0 / "rp0_freq"), "2600\n")
        intel = IntelGpu(drm_root=root, power_root="no-such-powercap",
                         clock=FakeClock(0.0), mem_total=self.RAM)
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertEqual(gpu.freq_mhz, 400.0)        # act wins over cur/rp0
        self.assertIsNone(gpu.freq_max_mhz)          # xe has no gt_max_freq_mhz
        self.assertIsNone(gpu.percent)               # no rc6 counter: busy stays unavailable
        self.assertTrue(gpu.shared)
        self.assertEqual(gpu.mem_total, self.RAM)

    def test_xe_multi_tile_lowest_wins(self, _count):
        root = self.drm()
        card, _ = self.intel_card(root, "card1")
        write(str(card / "tile1" / "gt0" / "freq0" / "act_freq"), "800\n")
        write(str(card / "tile0" / "gt0" / "act_freq"), "123\n")   # wrong place, never read
        write(str(card / "tile0" / "gt0" / "freq0" / "act_freq"), "400\n")
        intel = IntelGpu(drm_root=root, power_root="no-such-powercap",
                         clock=FakeClock(0.0), mem_total=self.RAM)
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertEqual(gpu.freq_mhz, 400.0)        # tile0 sorts before tile1

    def test_xe_cur_freq_fallback(self, _count):
        root = self.drm()
        card, _ = self.intel_card(root, "card0")
        freq0 = card / "tile0" / "gt0" / "freq0"
        write(str(freq0 / "cur_freq"), "350\n")      # no act_freq on this kernel
        intel = IntelGpu(drm_root=root, power_root="no-such-powercap",
                         clock=FakeClock(0.0), mem_total=self.RAM)
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertEqual(gpu.freq_mhz, 350.0)

    def test_unreadable_xe_freq_unavailable(self, _count):
        root = self.drm()
        card, _ = self.intel_card(root, "card0")
        freq0 = card / "tile0" / "gt0" / "freq0"
        write(str(freq0 / "act_freq"), "400\n")
        os.chmod(str(freq0 / "act_freq"), 0o000)
        intel = IntelGpu(drm_root=root, power_root="no-such-powercap",
                         clock=FakeClock(0.0), mem_total=self.RAM)
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertIsNone(gpu.freq_mhz)              # unreadable -> "—", never blank
        self.assertTrue(gpu.shared)                  # the card still draws


@patch("spaced_monitor.nvml.device_count", return_value=0)
class TestRc6CounterReset(Fixtures):
    """A rc6 counter that goes backwards (driver reload, suspend/resume) reads
    unavailable and re-primes, never the bogus 100% a negative delta would give.
    """

    def _primed(self, root):
        card, _ = self.intel_card(root, "card0")
        rc6 = card / "power" / "rc6_residency_ms"
        write(str(rc6), "1000\n")
        clock = FakeClock(0.0)
        intel = IntelGpu(drm_root=root, power_root="no-such-powercap",
                         clock=clock, mem_total=self.RAM)
        self.assertIsNone(all_gpus(lambda *a, **k: "", root, intel=intel)[0].percent)
        return card, rc6, clock, intel

    def test_reset_then_recovery(self, _count):
        root = self.drm()
        card, rc6, clock, intel = self._primed(root)
        write(str(rc6), "2000\n")
        clock.t = 5.0                                # 1000 ms idle over 5000 ms: busy 80%
        self.assertAlmostEqual(all_gpus(lambda *a, **k: "", root, intel=intel)[0].percent, 80.0)
        write(str(rc6), "500\n")                     # counter reset (suspend/resume)
        clock.t = 6.0
        self.assertIsNone(all_gpus(lambda *a, **k: "", root, intel=intel)[0].percent)
        write(str(rc6), "1500\n")                    # re-primed: 1000 ms idle over 4000 ms
        clock.t = 10.0
        self.assertAlmostEqual(all_gpus(lambda *a, **k: "", root, intel=intel)[0].percent, 75.0)

    def test_suspend_clock_jump_clamped(self, _count):
        root = self.drm()
        card, rc6, clock, intel = self._primed(root)
        write(str(rc6), "1000000\n")                 # cumulative counter jumped over a suspend
        clock.t = 2.0                                # CLOCK_MONOTONIC does not advance there
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertEqual(gpu.percent, 0.0)           # clamped to idle, never negative busy


@patch("spaced_monitor.nvml.device_count", return_value=0)
class TestPowercap(Fixtures):
    """GPU power from the RAPL uncore/gt powercap domain, or hidden."""

    def powercap(self):
        self._pc = tempfile.TemporaryDirectory()
        self.addCleanup(self._pc.cleanup)
        return self._pc.name

    def _rapl(self, root, name="uncore", energy="1000000"):
        zone = Path(root) / "intel-rapl:0:1"
        write(str(zone / "name"), name + "\n")
        if energy is not None:
            write(str(zone / "energy_uj"), energy + "\n")
            write(str(zone / "max_energy_range_uj"), "2000000\n")
        return zone

    def test_uncore_watts(self, _count):
        drm = self.drm()
        self.intel_card(drm, "card0")
        rapl = self.powercap()
        self._rapl(rapl)
        clock = FakeClock(0.0)
        intel = IntelGpu(drm_root=drm, power_root=rapl, clock=clock, mem_total=self.RAM)
        self.assertIsNone(all_gpus(lambda *a, **k: "", drm, intel=intel)[0].power_w)
        write(os.path.join(rapl, "intel-rapl:0:1", "energy_uj"), "3000000")
        clock.t = 2.0                                # 2 J over 2 s = 1 W
        self.assertAlmostEqual(all_gpus(lambda *a, **k: "", drm, intel=intel)[0].power_w, 1.0)

    def test_missing_energy_hidden(self, _count):
        drm = self.drm()
        self.intel_card(drm, "card0")
        rapl = self.powercap()
        self._rapl(rapl, energy=None)                # no energy counter at all
        intel = IntelGpu(drm_root=drm, power_root=rapl, clock=FakeClock(0.0), mem_total=self.RAM)
        self.assertIsNone(all_gpus(lambda *a, **k: "", drm, intel=intel)[0].power_w)

    def test_domain_not_named_gpu_hidden(self, _count):
        drm = self.drm()
        self.intel_card(drm, "card0")
        rapl = self.powercap()
        self._rapl(rapl, name="dram")                # a powercap domain we ignore
        intel = IntelGpu(drm_root=drm, power_root=rapl, clock=FakeClock(0.0), mem_total=self.RAM)
        self.assertIsNone(all_gpus(lambda *a, **k: "", drm, intel=intel)[0].power_w)

    def test_unreadable_energy_hidden(self, _count):
        drm = self.drm()
        self.intel_card(drm, "card0")
        rapl = self.powercap()
        zone = self._rapl(rapl)
        os.chmod(str(zone / "energy_uj"), 0o000)
        intel = IntelGpu(drm_root=drm, power_root=rapl, clock=FakeClock(0.0), mem_total=self.RAM)
        self.assertIsNone(all_gpus(lambda *a, **k: "", drm, intel=intel)[0].power_w)


@patch("spaced_monitor.nvml.device_count", return_value=0)
class TestMixedBus(Fixtures):
    """An AMD card in the same tree is never mistaken for an Intel iGPU."""

    def test_amd_not_augmented(self, _count):
        root = self.drm()
        card, device = self.intel_card(root, "card0", vendor="0x1002",
                                       pdev="0000:01:00.0")   # add-in, behind a bridge
        write(str(device / "gpu_busy_percent"), "25")
        intel = IntelGpu(drm_root=root, power_root="no-such-powercap",
                         clock=FakeClock(0.0), mem_total=self.RAM)
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertFalse(gpu.shared)
        self.assertEqual(gpu.percent, 25.0)


@patch("spaced_monitor.nvml.device_count", return_value=0)
class TestFdinfoClients(Fixtures):
    """crhy/spaced#471: per-client DRM fdinfo gives usage and memory, no root.

    The kernel exposes each DRM client's engine counters and resident memory
    through /proc/<pid>/fdinfo in the format of Documentation/gpu/
    drm-usage-stats.rst: key, colon, TAB, value, space, unit. A normal user
    reads their own processes, so the desktop's GPU use is visible without
    root, for i915 and xe alike.
    """

    I915 = ("pos:\t0\n"
            "flags:\t0100002\n"
            "mnt_id:\t21\n"
            "drm-driver:\ti915\n"
            "drm-pdev:\t0000:00:02.0\n"
            "drm-client-id:\t7\n"
            "drm-engine-render:\t9288864723 ns\n"
            "drm-engine-copy:\t2035071108 ns\n"
            "drm-engine-video:\t0 ns\n"
            "drm-engine-capacity-video:\t2\n"
            "drm-resident-system:\t2 MiB\n"
            "drm-total-vram:\t8652 KiB\n"
            "drm-shared-cpu:\t0\n")

    XE = ("pos:\t0\n"
          "flags:\t02100002\n"
          "mnt_id:\t30\n"
          "drm-driver:\txe\n"
          "drm-client-id:\t12\n"
          "drm-pdev:\t0000:00:02.0\n"
          "drm-cycles-render:\t300000\n"
          "drm-total-cycles-render:\t1000000\n"
          "drm-cycles-compute:\t100000\n"
          "drm-total-cycles-compute:\t1000000\n"
          "drm-resident-system:\t26 MiB\n")

    def _proc(self, root):
        proc = Path(root) / "proc"
        proc.mkdir(parents=True, exist_ok=True)
        return str(proc)

    def _client(self, proc, pid, target, text, fd="7"):
        pid_dir = Path(proc) / str(pid)
        (pid_dir / "fd").mkdir(parents=True, exist_ok=True)
        (pid_dir / "fdinfo").mkdir(parents=True, exist_ok=True)
        link = pid_dir / "fd" / fd
        if os.path.lexists(link):
            os.unlink(link)
        os.symlink(target, str(link))
        write(str(pid_dir / "fdinfo" / fd), text)

    def _intel(self, root, proc, clock=None):
        return IntelGpu(drm_root=root, power_root="no-such-powercap",
                        clock=clock or FakeClock(0.0), mem_total=self.RAM,
                        proc_root=proc)

    def test_i915_usage_and_memory(self, _count):
        root = self.drm()
        self.intel_card(root, "card0")
        proc = self._proc(root)
        self._client(proc, 1000, "/dev/dri/card0", self.I915)
        # A non-DRM fd of the same process is never counted.
        self._client(proc, 1000, "/dev/null", "drm-resident-system:\t1 MiB\n", fd="3")
        clock = FakeClock(0.0)
        intel = self._intel(root, proc, clock)
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertTrue(gpu.per_user)
        self.assertEqual(gpu.mem_used, 2 * 1024 ** 2)   # "2 MiB", not bytes
        self.assertIsNone(gpu.percent)      # first sample primes the counters
        # render grew 1.6 s of busy over 2 s of wall clock: 80 %; copy grew
        # 0.4 s: 20 %. The busiest class is shown, not the 100 % they add up to.
        self._client(proc, 1000, "/dev/dri/card0",
                     "drm-driver:\ti915\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-client-id:\t7\n"
                     "drm-engine-render:\t10888864723 ns\n"
                     "drm-engine-copy:\t2435071108 ns\n"
                     "drm-resident-system:\t2 MiB\n")
        clock.t = 2.0
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertAlmostEqual(gpu.percent, 80.0)
        self.assertEqual(gpu.mem_used, 2 * 1024 ** 2)

    def test_same_client_counted_once(self, _count):
        """One client under several fds and in a forked process is one client."""
        root = self.drm()
        self.intel_card(root, "card0")
        proc = self._proc(root)
        for pid, fd in ((1000, "7"), (1000, "8"), (1001, "3")):
            self._client(proc, pid, "/dev/dri/renderD128", self.I915, fd=fd)
        clock = FakeClock(0.0)
        intel = self._intel(root, proc, clock)
        all_gpus(lambda *a, **k: "", root, intel=intel)
        self._client(proc, 1000, "/dev/dri/renderD128",
                     "drm-driver:\ti915\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-client-id:\t7\n"
                     "drm-engine-render:\t11288864723 ns\n"
                     "drm-resident-system:\t4 MiB\n", fd="7")
        self._client(proc, 1000, "/dev/dri/renderD128",
                     "drm-driver:\ti915\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-client-id:\t7\n"
                     "drm-engine-render:\t11288864723 ns\n"
                     "drm-resident-system:\t4 MiB\n", fd="8")
        self._client(proc, 1001, "/dev/dri/renderD128",
                     "drm-driver:\ti915\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-client-id:\t7\n"
                     "drm-engine-render:\t11288864723 ns\n"
                     "drm-resident-system:\t4 MiB\n", fd="3")
        clock.t = 2.0
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertEqual(gpu.mem_used, 4 * 1024 ** 2)      # once, not three times
        # 2 s of busy over 2 s of wall clock for one client: 100 %, not 300 %.
        self.assertAlmostEqual(gpu.percent, 100.0)

    def test_card_matched_by_pdev_not_node_name(self, _count):
        """A client of another PCI slot is ignored, whatever its fd is called."""
        root = self.drm()
        self.intel_card(root, "card0")
        proc = self._proc(root)
        self._client(proc, 2000, "/dev/dri/card0",
                     "drm-driver:\ti915\n"
                     "drm-pdev:\t0000:00:03.0\n"      # a second Intel card
                     "drm-client-id:\t9\n"
                     "drm-engine-render:\t500000000 ns\n"
                     "drm-resident-system:\t8 MiB\n")
        intel = self._intel(root, proc)
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertFalse(gpu.per_user)
        self.assertIsNone(gpu.mem_used)
        self.assertIsNone(gpu.percent)

    def test_xe_cycles_give_busy(self, _count):
        """xe reports cycles, not engine time: busy is the cycle ratio."""
        root = self.drm()
        card, device = self.intel_card(root, "card0")
        xe = Path(root) / "xe"
        xe.mkdir(parents=True, exist_ok=True)
        os.symlink(xe, device / "driver")
        proc = self._proc(root)
        self._client(proc, 3000, "/dev/dri/card0", self.XE)
        clock = FakeClock(0.0)
        intel = self._intel(root, proc, clock)
        first = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertEqual(first.driver, "xe")
        self.assertTrue(first.per_user)
        self.assertEqual(first.mem_used, 26 * 1024 ** 2)
        self.assertIsNone(first.percent)
        # render did 400000 of the 2000000 cycles that passed: 20 %; compute
        # did 100000 of 2000000: 5 %. The busiest class is shown.
        self._client(proc, 3000, "/dev/dri/card0",
                     "drm-driver:\txe\n"
                     "drm-client-id:\t12\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-cycles-render:\t700000\n"
                     "drm-total-cycles-render:\t3000000\n"
                     "drm-cycles-compute:\t200000\n"
                     "drm-total-cycles-compute:\t3000000\n"
                     "drm-resident-system:\t26 MiB\n")
        clock.t = 2.0
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertAlmostEqual(gpu.percent, 20.0)

    def test_xe_two_clients_half_each_read_full(self, _count):
        """xe's total-cycles clock is GPU-wide: every client reads the same one.

        Two apps each doing half the GPU's cycles read 100 %, not 50 %: per
        class the clients' busy cycles are summed and divided by the largest
        span, never the sum of the spans.
        """
        root = self.drm()
        self.intel_card(root, "card0")
        proc = self._proc(root)
        self._client(proc, 3000, "/dev/dri/card0", self.XE)
        self._client(proc, 3001, "/dev/dri/card0",
                     "drm-driver:\txe\n"
                     "drm-client-id:\t13\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-cycles-render:\t500000\n"
                     "drm-total-cycles-render:\t1000000\n"
                     "drm-resident-system:\t2 MiB\n", fd="3")
        clock = FakeClock(0.0)
        intel = self._intel(root, proc, clock)
        all_gpus(lambda *a, **k: "", root, intel=intel)
        # Both clients report the same 2000000 cycles that passed and each did
        # 1000000 of them: half the GPU each, one card fully busy.
        self._client(proc, 3000, "/dev/dri/card0",
                     "drm-driver:\txe\n"
                     "drm-client-id:\t12\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-cycles-render:\t1300000\n"
                     "drm-total-cycles-render:\t3000000\n"
                     "drm-resident-system:\t26 MiB\n")
        self._client(proc, 3001, "/dev/dri/card0",
                     "drm-driver:\txe\n"
                     "drm-client-id:\t13\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-cycles-render:\t1500000\n"
                     "drm-total-cycles-render:\t3000000\n"
                     "drm-resident-system:\t2 MiB\n", fd="3")
        clock.t = 2.0
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertAlmostEqual(gpu.percent, 100.0)

    def test_xe_busy_client_plus_idle_client(self, _count):
        """One xe client at 30 % plus an idle one: the idle one adds nothing."""
        root = self.drm()
        self.intel_card(root, "card0")
        proc = self._proc(root)
        self._client(proc, 3000, "/dev/dri/card0", self.XE)
        self._client(proc, 3001, "/dev/dri/card0",
                     "drm-driver:\txe\n"
                     "drm-client-id:\t13\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-cycles-render:\t100000\n"
                     "drm-total-cycles-render:\t1000000\n"
                     "drm-resident-system:\t2 MiB\n", fd="3")
        clock = FakeClock(0.0)
        intel = self._intel(root, proc, clock)
        all_gpus(lambda *a, **k: "", root, intel=intel)
        # The busy client did 600000 of the 2000000 cycles that passed: 30 %.
        self._client(proc, 3000, "/dev/dri/card0",
                     "drm-driver:\txe\n"
                     "drm-client-id:\t12\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-cycles-render:\t900000\n"
                     "drm-total-cycles-render:\t3000000\n"
                     "drm-resident-system:\t26 MiB\n")
        # The idle client's counters did not move at all.
        self._client(proc, 3001, "/dev/dri/card0",
                     "drm-driver:\txe\n"
                     "drm-client-id:\t13\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-cycles-render:\t100000\n"
                     "drm-total-cycles-render:\t1000000\n"
                     "drm-resident-system:\t2 MiB\n", fd="3")
        clock.t = 2.0
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertAlmostEqual(gpu.percent, 30.0)

    def test_idle_counters_read_zero_not_fallback(self, _count):
        """Counters in both samples that did not move are idle: 0 %, not the
        rc6 estimate, whose note would flicker between the two labels.
        """
        root = self.drm()
        self.intel_card(root, "card0")                       # i915 client
        self.intel_card(root, "card1", pdev="0000:00:02.1")  # xe client
        xe = Path(root) / "xe"
        xe.mkdir(parents=True, exist_ok=True)
        os.symlink(xe, Path(root) / "pci" / "0000:00:02.1" / "driver")
        proc = self._proc(root)
        self._client(proc, 1000, "/dev/dri/card0",
                     "drm-driver:\ti915\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-client-id:\t7\n"
                     "drm-engine-render:\t9000000000 ns\n"
                     "drm-resident-system:\t2 MiB\n")
        self._client(proc, 3000, "/dev/dri/card1",
                     "drm-driver:\txe\n"
                     "drm-client-id:\t12\n"
                     "drm-pdev:\t0000:00:02.1\n"
                     "drm-cycles-render:\t300000\n"
                     "drm-total-cycles-render:\t1000000\n"
                     "drm-resident-system:\t26 MiB\n", fd="3")
        clock = FakeClock(0.0)
        intel = self._intel(root, proc, clock)
        all_gpus(lambda *a, **k: "", root, intel=intel)      # primes both cards
        clock.t = 2.0
        gpus = all_gpus(lambda *a, **k: "", root, intel=intel)
        self.assertEqual(gpus[0].percent, 0.0)               # i915, counters still
        self.assertIsNone(gpus[0].usage_note)
        self.assertEqual(gpus[1].percent, 0.0)               # xe, counters still
        self.assertIsNone(gpus[1].usage_note)

    def test_no_clients_falls_back_to_rc6_estimate(self, _count):
        """No client has counters: the rc6 estimate stays, with its note."""
        root = self.drm()
        card, _ = self.intel_card(root, "card0")
        rc6 = card / "power" / "rc6_residency_ms"
        write(str(rc6), "1000\n")
        proc = self._proc(root)                              # processes, no DRM fd
        clock = FakeClock(0.0)
        intel = self._intel(root, proc, clock)
        first = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertIsNone(first.percent)                     # first sample primes
        write(str(rc6), "5000\n")
        clock.t = 10.0
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertAlmostEqual(gpu.percent, 60.0)            # rc6 estimate, not busy
        self.assertIn("render-idle", gpu.usage_note)

    def test_fallen_counter_contributes_zero(self, _count):
        """A client whose counter went backwards adds 0, never a negative busy."""
        root = self.drm()
        self.intel_card(root, "card0")
        proc = self._proc(root)
        head = ("drm-driver:\ti915\n"
                "drm-pdev:\t0000:00:02.0\n"
                "drm-client-id:\t7\n"
                "drm-engine-render:\t9000000000 ns\n"
                "drm-resident-system:\t2 MiB\n")
        self._client(proc, 1000, "/dev/dri/card0", head)
        clock = FakeClock(0.0)
        intel = self._intel(root, proc, clock)
        all_gpus(lambda *a, **k: "", root, intel=intel)
        self._client(proc, 1000, "/dev/dri/card0",
                     "drm-driver:\ti915\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-client-id:\t7\n"
                     "drm-engine-render:\t1000000000 ns\n"    # reset downwards
                     "drm-resident-system:\t2 MiB\n")
        clock.t = 2.0
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertIsNone(gpu.percent)        # nothing grew: unavailable, not negative
        self.assertEqual(gpu.mem_used, 2 * 1024 ** 2)

    def test_new_client_contributes_zero(self, _count):
        """A client that appears mid-session has no previous counter yet."""
        root = self.drm()
        self.intel_card(root, "card0")
        proc = self._proc(root)
        self._client(proc, 1000, "/dev/dri/card0",
                     "drm-driver:\ti915\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-client-id:\t7\n"
                     "drm-engine-render:\t9000000000 ns\n"
                     "drm-resident-system:\t2 MiB\n")
        clock = FakeClock(0.0)
        intel = self._intel(root, proc, clock)
        all_gpus(lambda *a, **k: "", root, intel=intel)
        self._client(proc, 1000, "/dev/dri/card0",
                     "drm-driver:\ti915\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-client-id:\t7\n"
                     "drm-engine-render:\t10000000000 ns\n"
                     "drm-resident-system:\t2 MiB\n")
        self._client(proc, 2000, "/dev/dri/card0",
                     "drm-driver:\ti915\n"
                     "drm-pdev:\t0000:00:02.0\n"
                     "drm-client-id:\t8\n"
                     "drm-engine-render:\t9000000000 ns\n"
                     "drm-resident-system:\t2 MiB\n", fd="4")
        clock.t = 2.0
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertAlmostEqual(gpu.percent, 50.0)   # only the first client grew
        self.assertEqual(gpu.mem_used, 4 * 1024 ** 2)

    def test_other_users_processes_ignored(self, _count):
        """Only the current user's fdinfo is readable; foreign pids are skipped."""
        root = self.drm()
        card, device = self.intel_card(root, "card0")
        write(str(card / "power" / "rc6_residency_ms"), "1000\n")
        proc = self._proc(root)
        self._client(proc, 4000, "/dev/dri/card0", self.I915)
        intel = self._intel(root, proc)
        with patch("os.geteuid", return_value=4242):
            gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertFalse(gpu.per_user)
        self.assertIsNone(gpu.mem_used)
        self.assertIsNone(gpu.percent)       # rc6 fallback only primes


class TestCardLook(unittest.TestCase):
    """The Hardware page draws real readings, not "—", with the shared look."""

    def _snap(self, usage_note=None):
        gpu = GpuInfo(
            name="Intel UHD Graphics 630", percent=60.0, temp_c=52.0,
            power_w=9.9, mem_used=None, mem_total=self.RAM,
            device_id="/sys/.../0000:00:02.0", driver="i915",
            freq_mhz=350.0, freq_max_mhz=1100.0, shared=True,
            temp_label="(CPU package)", usage_note=usage_note,
        )
        cpu = CpuInfo(model="Intel Core i5-8500", percent=18.0, per_core=[10.0],
                      freq_mhz=3500.0, temp_c=52.0)
        mem = MemInfo(total=self.RAM, apps=1, cache=1, available=1,
                      swap_used=0, swap_total=0)
        disk = DiskInfo(read_bps=1000, write_bps=1000, used=1, total=2)
        net = NetInfo(rx_bps=10, tx_bps=20)
        snap = Snapshot(cpu=cpu, memory=mem, gpu=gpu, disk=disk, net=net,
                        fans=[], cpu_power_w=None, uptime_s=10.0, gpus=[gpu])
        return snap

    RAM = 16 * 1024**3

    def test_rows_show_readings_not_emdash(self):
        snap = self._snap()
        key = "gpu:" + snap.gpu.device_id
        rows = dict(device_rows(snap)[key][2])
        self.assertEqual(rows["Usage"], "60%")
        self.assertNotEqual(rows["Usage"], fmt.EMDASH)
        self.assertTrue(rows["Temperature"].endswith("(CPU package)"))
        self.assertNotEqual(rows["Temperature"], fmt.EMDASH)
        self.assertNotEqual(rows["Frequency"], fmt.EMDASH)     # 0.3-0.4 GHz scale
        self.assertEqual(rows["Shared memory (system RAM)"], "16.0 GB")
        # The iGPU has no discrete VRAM to report usage for.
        self.assertNotIn("VRAM used / total", rows)

    def test_usage_note_labels_the_rc6_estimate(self):
        """crhy/spaced#471: elapsed-minus-RC6 estimates time outside the
        low-power state, not engine busy; the figure must say so, and a GPU
        without a note (NVIDIA/AMD, or no rc6 counter) keeps the plain %.
        """
        snap = self._snap(usage_note="estimated from render-idle (RC6) residency, not engine busy")
        rows = dict(device_rows(snap)["gpu:" + snap.gpu.device_id][2])
        self.assertTrue(rows["Usage"].startswith("60%"))
        self.assertIn("render-idle (RC6)", rows["Usage"])
        plain = dict(device_rows(self._snap())["gpu:" + snap.gpu.device_id][2])
        self.assertEqual(plain["Usage"], "60%")

    def test_vram_row_is_shared_memory(self):
        snap = self._snap()
        key = "vram:" + snap.gpu.device_id
        title, summary, details = device_rows(snap)[key]
        self.assertTrue(title.startswith("Shared memory"))
        self.assertEqual(dict(details)["Used / total"], "16.0 GB")
        self.assertEqual(summary, "16.0 GB")

    def test_per_user_usage_is_labelled(self):
        """fdinfo usage counts only the current user's apps; say so plainly."""
        snap = self._snap()
        snap.gpu.mem_used = 2 * 1024**3
        snap.gpu.per_user = True
        key = "gpu:" + snap.gpu.device_id
        rows = dict(device_rows(snap)[key][2])
        self.assertIn("Shared memory used by your apps / total", rows)
        self.assertEqual(rows["Shared memory used by your apps / total"], "2.0 / 16 GB")

    def test_metrics_populated(self):
        snap = self._snap()
        key = "gpu:" + snap.gpu.device_id
        metrics = device_metrics(snap, key)
        self.assertEqual(metrics[0], ("Usage", 60.0, "%", 100))
        self.assertIn("Frequency", [m[0] for m in metrics])
        self.assertIn("Shared memory", [m[0] for m in metrics])
        vram = device_metrics(snap, "vram:" + snap.gpu.device_id)
        self.assertEqual(vram[0][0], "Shared memory")


if __name__ == "__main__":
    unittest.main()
