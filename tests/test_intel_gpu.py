# SPDX-License-Identifier: GPL-3.0-or-later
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

    def intel_card(self, root, name, vendor="0x8086"):
        """A DRM card whose device is a symlink named like its PCI slot."""
        card = Path(root) / name
        pci = Path(root) / f"{name}-pci"
        device = pci / "device"
        card.mkdir(parents=True, exist_ok=True)
        device.mkdir(parents=True, exist_ok=True)
        os.symlink(device, card / "device")
        write(str(device / "vendor"), vendor + "\n")
        return card, device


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
        # First sample primes the rc6 delta: busy 0, watts not yet known.
        first = all_gpus(lambda *a, **k: "", root, intel=intel)
        self.assertEqual(len(first), 1)
        gpu = first[0]
        self.assertTrue(gpu.shared)
        # No PCI device id file here: the id is unknown, so the name is plain.
        self.assertEqual(gpu.name, "Intel graphics")
        self.assertEqual(gpu.percent, 0.0)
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

    @unittest.skipIf(os.geteuid() == 0, "root can read anything")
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
        card, device = self.intel_card(root, "card0", vendor="0x1002")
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
    through /proc/<pid>/fdinfo; a normal user reads their own processes, so the
    desktop's GPU use is visible without root, for i915 and xe alike.
    """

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

    def test_i915_usage_and_memory(self, _count):
        root = self.drm()
        self.intel_card(root, "card0")
        proc = self._proc(root)
        self._client(proc, 1000, "/dev/dri/card0",
                     "pos: 0\n"
                     "drm-engine-rcs0: 1000000000\n"
                     "drm-engine-bcs0: 200000000\n"
                     "drm-resident-memory: 104857600\n"
                     "drm-total-memory: 209715200\n")
        # A non-DRM fd of the same process is never counted.
        self._client(proc, 1000, "/dev/null", "drm-resident-memory: 1\n", fd="3")
        clock = FakeClock(0.0)
        intel = IntelGpu(drm_root=root, power_root="no-such-powercap",
                         clock=clock, mem_total=self.RAM, proc_root=proc)
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertTrue(gpu.per_user)
        self.assertEqual(gpu.mem_used, 104857600)
        self.assertEqual(gpu.percent, 0.0)       # first sample primes the counters
        # Engines grew 1.6 s of busy over 2 s of wall clock: 80 %.
        self._client(proc, 1000, "/dev/dri/card0",
                     "drm-engine-rcs0: 2200000000\n"
                     "drm-engine-bcs0: 600000000\n"
                     "drm-resident-memory: 104857600\n")
        clock.t = 2.0
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertAlmostEqual(gpu.percent, 80.0)
        self.assertEqual(gpu.mem_used, 104857600)

    def test_render_node_maps_to_its_card(self, _count):
        root = self.drm()
        card, device = self.intel_card(root, "card0")
        render = Path(root) / "renderD128"
        render.mkdir(parents=True, exist_ok=True)
        os.symlink(device, render / "device")
        proc = self._proc(root)
        self._client(proc, 2000, "/dev/dri/renderD128",
                     "drm-engine-ccs0: 500000000\n"
                     "drm-resident-memory: 52428800\n")
        intel = IntelGpu(drm_root=root, power_root="no-such-powercap",
                         clock=FakeClock(0.0), mem_total=self.RAM, proc_root=proc)
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertTrue(gpu.per_user)
        self.assertEqual(gpu.mem_used, 52428800)

    def test_xe_driver_same_readers(self, _count):
        root = self.drm()
        card, device = self.intel_card(root, "card0")
        xe = Path(root) / "xe"
        xe.mkdir(parents=True, exist_ok=True)
        os.symlink(xe, device / "driver")
        proc = self._proc(root)
        self._client(proc, 3000, "/dev/dri/card0",
                     "drm-engine-ccs0: 300000000\n"
                     "drm-resident-memory: 26214400\n")
        intel = IntelGpu(drm_root=root, power_root="no-such-powercap",
                         clock=FakeClock(0.0), mem_total=self.RAM, proc_root=proc)
        gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertEqual(gpu.driver, "xe")
        self.assertTrue(gpu.per_user)
        self.assertEqual(gpu.mem_used, 26214400)

    def test_other_users_processes_ignored(self, _count):
        """Only the current user's fdinfo is readable; foreign pids are skipped."""
        root = self.drm()
        card, device = self.intel_card(root, "card0")
        write(str(card / "power" / "rc6_residency_ms"), "1000\n")
        proc = self._proc(root)
        self._client(proc, 4000, "/dev/dri/card0",
                     "drm-engine-rcs0: 900000000\n"
                     "drm-resident-memory: 999\n")
        intel = IntelGpu(drm_root=root, power_root="no-such-powercap",
                         clock=FakeClock(0.0), mem_total=self.RAM, proc_root=proc)
        with patch("os.geteuid", return_value=4242):
            gpu = all_gpus(lambda *a, **k: "", root, intel=intel)[0]
        self.assertFalse(gpu.per_user)
        self.assertIsNone(gpu.mem_used)
        self.assertEqual(gpu.percent, 0.0)       # rc6 fallback still primes


class TestCardLook(unittest.TestCase):
    """The Hardware page draws real readings, not "—", with the shared look."""

    def _snap(self):
        gpu = GpuInfo(
            name="Intel UHD Graphics 630", percent=60.0, temp_c=52.0,
            power_w=9.9, mem_used=None, mem_total=self.RAM,
            device_id="/sys/.../0000:00:02.0", driver="i915",
            freq_mhz=350.0, freq_max_mhz=1100.0, shared=True,
            temp_label="(CPU package)",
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
