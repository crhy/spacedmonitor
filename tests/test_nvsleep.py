# SPDX-License-Identifier: GPL-3.0-or-later
"""An open Spaced Monitor must let a laptop's idle NVIDIA card sleep."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from spaced_monitor import nvml, processes
from spaced_monitor.collect import GpuInfo, all_gpus
from spaced_monitor.nvsleep import REST_S, NvidiaRest


class NvidiaRestTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dev = Path(tmp.name) / "0000:01:00.0"
        (self.dev / "power").mkdir(parents=True)
        (self.dev / "vendor").write_text("0x10de\n")
        (self.dev / "class").write_text("0x030200\n")
        self.card("auto", "active")
        self.now, self.reads, self.released, self.load = 0.0, 0, 0, 0.0
        self.rest = NvidiaRest(tmp.name, clock=lambda: self.now, release=self.release)

    def card(self, control, status):
        (self.dev / "power/control").write_text(control + "\n")
        (self.dev / "power/runtime_status").write_text(status + "\n")

    def release(self):
        self.released += 1

    def read(self):
        self.reads += 1
        return [GpuInfo("RTX", self.load, 50.0, 9.0, 1, 4, "GPU-1")]

    def sample(self, after=1.0):
        self.now += after
        return self.rest.gpus(self.read)[0]

    def test_an_idle_card_is_released_and_left_alone(self):
        self.assertEqual(self.sample().temp_c, 50.0)
        self.assertEqual((self.reads, self.released), (1, 1))
        for _ in range(5):
            self.assertEqual(self.sample().temp_c, 50.0)
            self.assertFalse(self.rest.may_ask())
        self.assertEqual(self.reads, 1)

    def test_a_sleeping_card_is_never_asked(self):
        self.sample()
        self.card("auto", "suspended")
        gpu = self.sample(after=10 * REST_S)
        self.assertTrue(gpu.asleep)
        self.assertEqual((gpu.name, gpu.device_id, gpu.mem_total), ("RTX", "GPU-1", 4))
        self.assertEqual((gpu.percent, gpu.temp_c, gpu.power_w, gpu.mem_used), (None,) * 4)
        self.assertEqual(self.reads, 1)

    def test_a_card_woken_by_another_program_is_read_at_once(self):
        self.sample()
        self.card("auto", "suspended")
        self.sample()
        self.card("auto", "active")
        self.load = 80.0
        self.assertEqual(self.sample().percent, 80.0)
        self.sample()
        self.assertEqual((self.reads, self.released), (3, 1), "a busy card is read every time")

    def test_a_card_that_stays_awake_is_read_again_later(self):
        self.sample()
        self.sample(after=REST_S)
        self.assertEqual(self.reads, 2)

    def test_a_card_that_may_not_sleep_is_read_every_time(self):
        self.card("on", "active")
        for _ in range(3):
            self.sample()
        self.assertEqual((self.reads, self.released), (3, 0))

    def test_a_machine_without_a_card_looks_every_time(self):
        for _ in range(2):
            self.assertEqual(self.rest.gpus(lambda: []), [])
        self.assertTrue(self.rest.may_ask())

    def test_the_app_list_does_not_wake_the_card(self):
        self.sample()
        with patch.object(processes.nvsleep, "shared", self.rest), \
                patch.object(processes, "_gpu_mem_by_pid") as mem, patch.object(processes, "_gpu_sm_by_pid") as sm:
            processes.ProcessSampler().sample()
        mem.assert_not_called()
        sm.assert_not_called()

    def test_the_collector_uses_it(self):
        self.sample()
        self.card("auto", "suspended")
        with patch.object(nvml, "device_count") as count:
            gpus = all_gpus(run=lambda *a, **k: self.fail("woke the card"), drm_root="/nonexistent", rest=self.rest)
        count.assert_not_called()
        self.assertTrue(gpus[0].asleep)


if __name__ == "__main__":
    unittest.main()
