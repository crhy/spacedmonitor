# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Contract tests for the spaced_monitor.suggestions pressure hints.

Hermetic: stdlib only, no GTK, no network, no live /sys. The Suggestions
contract that is pinned here - the warm-up until 5 samples, the averaging rule
(ignore None, need >=5 samples), the 90 vs 80 candidate thresholds, the ranked
ordering, the per-key advice variants, the "active time"/"usage" wording and the
trailing Limits row - is what decides the hardware advice a user sees. An edited
constant silently changes it, so each rule is pinned to a concrete value.
"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from spaced_monitor.suggestions import DiskActivity, Suggestions


def cpu_snap(cpu=0.0, memory=(1000, 1000), disk_devices=()):
    """A light fake Snapshot: only the fields Suggestions.update reads."""
    available, total = memory
    return SimpleNamespace(
        cpu=SimpleNamespace(percent=cpu),
        memory=SimpleNamespace(available=available, total=total),
        gpu=None,
        gpus=[],
        disk_devices=list(disk_devices),
    )


def gpu(name="RTX", device_id="GPU-0", percent=0.0, mem_used=0, mem_total=0):
    return SimpleNamespace(name=name, device_id=device_id, percent=percent,
                           mem_used=mem_used, mem_total=mem_total)


def gpu_snap(cpu=0.0, gpus=(), memory=(1000, 1000)):
    available, total = memory
    return SimpleNamespace(
        cpu=SimpleNamespace(percent=cpu),
        memory=SimpleNamespace(available=available, total=total),
        gpu=gpus[0] if len(gpus) == 1 else None,
        gpus=list(gpus),
        disk_devices=[],
    )


def feed(model, snaps):
    for snap in snaps:
        model.update(snap)
    return model


class WarmUp(unittest.TestCase):
    def test_fewer_than_five_samples_is_one_measuring_row(self):
        model = Suggestions()
        for _ in range(4):
            model.update(cpu_snap(cpu=99))
        rows = model.rows()
        self.assertEqual(len(rows), 1, "fewer than 5 samples must yield a single row")
        self.assertEqual(rows[0][0], "Measuring")

    def test_five_samples_escapes_warm_up(self):
        model = Suggestions()
        feed(model, [cpu_snap(cpu=0) for _ in range(5)])
        self.assertNotEqual(model.rows()[0][0], "Measuring")


class Ranking(unittest.TestCase):
    def test_ranked_is_descending_and_reports_top_candidate(self):
        model = Suggestions()
        feed(model, [gpu_snap(cpu=85, gpus=[gpu(percent=88)]) for _ in range(5)])
        rows = dict(model.rows())
        self.assertIn("Highest observed pressure", rows)
        self.assertEqual(rows["Highest observed pressure"], "GPU · RTX · GPU-0: 88%")

    def test_highest_pressure_percentage_is_zero_decimal(self):
        model = Suggestions()
        feed(model, [cpu_snap(cpu=85.4) for _ in range(5)])
        rows = dict(model.rows())
        self.assertEqual(rows["Highest observed pressure"], "CPU: 85%")


class Thresholds(unittest.TestCase):
    def test_cpu_needs_only_80_to_be_a_candidate(self):
        model = Suggestions()
        feed(model, [cpu_snap(cpu=85) for _ in range(5)])
        rows = dict(model.rows())
        self.assertIn("Highest observed pressure", rows)
        self.assertEqual(rows["Highest observed pressure"], "CPU: 85%")

    def test_ram_at_85_is_not_a_candidate(self):
        model = Suggestions()
        feed(model, [cpu_snap(memory=(150, 1000)) for _ in range(5)])  # RAM 85%
        rows = dict(model.rows())
        self.assertIn("Biggest bottleneck", rows)
        self.assertNotIn("Highest observed pressure", rows)

    def test_ram_at_92_is_a_candidate(self):
        model = Suggestions()
        feed(model, [cpu_snap(memory=(80, 1000)) for _ in range(5)])  # RAM 92%
        rows = dict(model.rows())
        self.assertEqual(rows["Highest observed pressure"], "RAM: 92%")

    def test_vram_at_85_is_not_a_candidate(self):
        model = Suggestions()
        g = gpu(percent=0, mem_used=850, mem_total=1000)  # VRAM 85%
        feed(model, [gpu_snap(gpus=[g]) for _ in range(5)])
        rows = dict(model.rows())
        self.assertIn("Biggest bottleneck", rows)
        self.assertNotIn("Highest observed pressure", rows)

    def test_vram_at_92_is_a_candidate(self):
        model = Suggestions()
        g = gpu(percent=0, mem_used=920, mem_total=1000)  # VRAM 92%
        feed(model, [gpu_snap(gpus=[g]) for _ in range(5)])
        rows = dict(model.rows())
        self.assertEqual(rows["Highest observed pressure"], "VRAM · RTX · GPU-0: 92%")


class Averaging(unittest.TestCase):
    def test_key_needs_five_non_none_samples_to_be_ranked(self):
        model = Suggestions()
        for _ in range(4):
            model.update(cpu_snap(disk_devices=[("sda", "HDD", 50), ("sdb", "HDD", 40)]))
        model.update(cpu_snap(disk_devices=[("sda", "HDD", None), ("sdb", "HDD", 40)]))
        rows = dict(model.rows())
        self.assertNotIn("Drive · sda · HDD", rows, "4 non-None samples must not be ranked")
        self.assertIn("Drive · sdb · HDD", rows)

    def test_average_ignores_none_values(self):
        model = Suggestions()
        for busy in (10, 20, 30, 40, 50):
            model.update(cpu_snap(disk_devices=[("sda", "HDD", busy)]))
        rows = dict(model.rows())
        self.assertIn("Drive · sda · HDD", rows)
        self.assertEqual(rows["Drive · sda · HDD"], "30% average active time")

    def test_absent_key_is_never_ranked(self):
        model = Suggestions()
        feed(model, [cpu_snap(cpu=85) for _ in range(5)])
        rows = dict(model.rows())
        self.assertNotIn("Drive · gone · SSD / non-NVMe", rows)


class Advice(unittest.TestCase):
    def suggestion_for(self, snaps):
        model = feed(Suggestions(), snaps)
        rows = dict(model.rows())
        self.assertIn("Suggestion", rows)
        return rows["Suggestion"]

    def test_nvme_drive_advice(self):
        advice = self.suggestion_for([cpu_snap(disk_devices=[("nvme0n1", "NVMe", 95)]) for _ in range(5)])
        self.assertIn("NVMe drive is frequently active", advice)

    def test_non_nvme_drive_advice(self):
        advice = self.suggestion_for([cpu_snap(disk_devices=[("sda", "SSD / non-NVMe", 95)]) for _ in range(5)])
        self.assertIn("an NVMe SSD may help", advice)

    def test_hdd_drive_advice_matches_non_nvme(self):
        advice = self.suggestion_for([cpu_snap(disk_devices=[("sda", "HDD", 95)]) for _ in range(5)])
        self.assertIn("an NVMe SSD may help", advice)

    def test_nvme_and_non_nvme_advice_differ(self):
        nvme = self.suggestion_for([cpu_snap(disk_devices=[("nvme0n1", "NVMe", 95)]) for _ in range(5)])
        non_nvme = self.suggestion_for([cpu_snap(disk_devices=[("sda", "SSD / non-NVMe", 95)]) for _ in range(5)])
        self.assertNotEqual(nvme, non_nvme)

    def test_vram_advice(self):
        g = gpu(percent=0, mem_used=920, mem_total=1000)
        advice = self.suggestion_for([gpu_snap(gpus=[g]) for _ in range(5)])
        self.assertIn("Video memory is nearly full", advice)

    def test_ram_advice(self):
        advice = self.suggestion_for([cpu_snap(memory=(80, 1000)) for _ in range(5)])
        self.assertIn("Available RAM is low", advice)

    def test_cpu_advice(self):
        advice = self.suggestion_for([cpu_snap(cpu=85) for _ in range(5)])
        self.assertIn("CPU usage is sustained", advice)

    def test_gpu_advice(self):
        g = gpu(percent=85)
        advice = self.suggestion_for([gpu_snap(gpus=[g]) for _ in range(5)])
        self.assertIn("The GPU is busy", advice)

    def test_every_branch_gives_distinct_advice(self):
        variants = [
            self.suggestion_for([cpu_snap(disk_devices=[("nvme0n1", "NVMe", 95)]) for _ in range(5)]),
            self.suggestion_for([cpu_snap(disk_devices=[("sda", "SSD / non-NVMe", 95)]) for _ in range(5)]),
            self.suggestion_for([gpu_snap(gpus=[gpu(percent=0, mem_used=920, mem_total=1000)]) for _ in range(5)]),
            self.suggestion_for([cpu_snap(memory=(80, 1000)) for _ in range(5)]),
            self.suggestion_for([cpu_snap(cpu=85) for _ in range(5)]),
            self.suggestion_for([gpu_snap(gpus=[gpu(percent=85)]) for _ in range(5)]),
        ]
        self.assertEqual(len(set(variants)), len(variants), "advice variants must all differ")


class SummaryWording(unittest.TestCase):
    def test_drive_rows_say_active_time_and_others_usage(self):
        model = feed(Suggestions(), [cpu_snap(cpu=20, disk_devices=[("sda", "HDD", 30)]) for _ in range(5)])
        rows = dict(model.rows())
        self.assertIn("active time", rows["Drive · sda · HDD"])
        self.assertNotIn("usage", rows["Drive · sda · HDD"])
        self.assertIn("usage", rows["CPU"])
        self.assertNotIn("active time", rows["CPU"])

    def test_last_row_is_always_limits(self):
        model = feed(Suggestions(), [cpu_snap(cpu=85) for _ in range(5)])
        self.assertEqual(model.rows()[-1][0], "Limits")

    def test_no_candidate_still_ends_with_limits(self):
        model = feed(Suggestions(), [cpu_snap(cpu=5) for _ in range(5)])
        rows = model.rows()
        self.assertEqual(rows[-1][0], "Limits")
        self.assertIn("Biggest bottleneck", dict(rows))


class DiskActivitySample(unittest.TestCase):
    def build_tree(self, root, devices):
        for name, rotational, ticks in devices:
            dev = Path(root) / name
            (dev / "queue").mkdir(parents=True)
            (dev / "queue/rotational").write_text(str(rotational))
            dev_stat = "0 " * 9 + f"{ticks} 0"
            (dev / "stat").write_text(dev_stat)

    def rewrite_ticks(self, root, name, ticks):
        (Path(root) / name / "stat").write_text("0 " * 9 + f"{ticks} 0")

    def test_skips_virtual_devices_and_reports_kinds_and_busy(self):
        with tempfile.TemporaryDirectory() as root:
            self.build_tree(root, [
                ("sda", 1, 100),        # HDD
                ("sdb", 0, 100),        # SSD / non-NVMe
                ("nvme0n1", 0, 100),    # NVMe
                ("loop0", 0, 100),
                ("ram0", 0, 100),
                ("zram0", 0, 100),
                ("dm-0", 0, 100),
                ("md0", 0, 100),
                ("sr0", 0, 100),
            ])
            times = iter([0, 1])
            probe = DiskActivity(root, lambda: next(times))

            first = {name: (kind, busy) for name, kind, busy in probe.sample()}
            self.assertEqual(set(first), {"sda", "sdb", "nvme0n1"}, "virtual devices must be skipped")
            self.assertEqual(first["sda"][0], "HDD")
            self.assertEqual(first["sdb"][0], "SSD / non-NVMe")
            self.assertEqual(first["nvme0n1"][0], "NVMe")
            for _, busy in first.values():
                self.assertIsNone(busy, "first sample has no previous tick, busy must be None")

            self.rewrite_ticks(root, "sda", 600)
            self.rewrite_ticks(root, "sdb", 600)
            self.rewrite_ticks(root, "nvme0n1", 600)
            second = {name: (kind, busy) for name, kind, busy in probe.sample()}
            self.assertEqual(set(second), {"sda", "sdb", "nvme0n1"})
            for name in ("sda", "sdb", "nvme0n1"):
                self.assertEqual(second[name][1], 50, "(600-100)/(1-0)/10 must be 50")

    def test_reset_ticks_reports_none_busy(self):
        with tempfile.TemporaryDirectory() as root:
            self.build_tree(root, [("sda", 1, 600)])
            times = iter([0, 1, 2])
            probe = DiskActivity(root, lambda: next(times))
            probe.sample()
            self.rewrite_ticks(root, "sda", 100)
            second = probe.sample()
            self.assertEqual(second, [("sda", "HDD", None)], "decreasing ticks must reset busy")


if __name__ == "__main__":
    unittest.main()
