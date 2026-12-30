# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Offline guards for the never-tested ProcessSampler helpers in processes.py.

_has_exe, _is_kernel_thread and _io_delta are only ever driven indirectly
through ProcessSampler.sample(); a word-boundary grep over tests/ shows zero
refs for their names. They are pure functions of an injected fake proc object,
so they run here against a fake ps (ProcessSampler(ps=<fake>) never imports
psutil) - no live /proc, no psutil (f530). The public sampler
(tests/test_processes.py) and the signal path (tests/test_processes_signal_guard.py,
f521) are not re-tested here, and no expectation is invented: every assert pins
what the code measures at this tip.
"""

import types
import unittest

from spaced_monitor.processes import ProcessSampler


class NoSuchProcess(Exception):
    """psutil.NoSuchProcess stand-in."""


class AccessDenied(Exception):
    """psutil.AccessDenied stand-in."""


def fake_ps():
    """Fake ps namespace exposing only the exception classes the helpers touch."""
    return types.SimpleNamespace(NoSuchProcess=NoSuchProcess,
                                 AccessDenied=AccessDenied)


def fake_proc(pid=7, exe_ret="/usr/bin/x", exe_exc=None, ppid_ret=1,
              io_ret=None, io_exc=None):
    """Fake psutil.Process: only what _has_exe/_is_kernel_thread/_io_delta call."""

    def exe():
        if exe_exc is not None:
            raise exe_exc
        return exe_ret

    def ppid():
        return ppid_ret

    def io_counters():
        if io_exc is not None:
            raise io_exc
        return io_ret

    return types.SimpleNamespace(pid=pid, exe=exe, ppid=ppid,
                                 io_counters=io_counters)


def counters(read_bytes, write_bytes):
    """A psutil io_counters() stand-in with read_bytes/write_bytes."""
    return types.SimpleNamespace(read_bytes=read_bytes, write_bytes=write_bytes)


class TestHasExe(unittest.TestCase):
    """ProcessSampler._has_exe(): a real path True, empty False, denied True, gone False."""

    def setUp(self):
        self.s = ProcessSampler(ps=fake_ps())

    def test_real_exe_path_is_true(self):
        self.assertTrue(self.s._has_exe(fake_proc(exe_ret="/usr/bin/x")))

    def test_empty_exe_string_is_false(self):
        self.assertFalse(self.s._has_exe(fake_proc(exe_ret="")))

    def test_access_denied_still_counts_as_exe(self):
        self.assertTrue(self.s._has_exe(fake_proc(exe_exc=AccessDenied())))

    def test_gone_process_has_no_exe(self):
        self.assertFalse(self.s._has_exe(fake_proc(exe_exc=NoSuchProcess())))


class TestIsKernelThread(unittest.TestCase):
    """ProcessSampler._is_kernel_thread(): pid 1/2 and children of kthreadd (ppid 2)."""

    def setUp(self):
        self.s = ProcessSampler(ps=fake_ps())

    def test_pid_1_is_kernel_thread(self):
        self.assertTrue(self.s._is_kernel_thread(fake_proc(pid=1)))

    def test_pid_2_kthreadd_is_kernel_thread(self):
        self.assertTrue(self.s._is_kernel_thread(fake_proc(pid=2)))

    def test_child_of_kthreadd_is_kernel_thread(self):
        self.assertTrue(self.s._is_kernel_thread(fake_proc(pid=99, ppid_ret=2)))

    def test_normal_process_is_not_kernel_thread(self):
        self.assertFalse(self.s._is_kernel_thread(fake_proc(pid=7, ppid_ret=1)))


class TestIoDelta(unittest.TestCase):
    """ProcessSampler._io_delta(): first sample 0, deltas summed, clamped, errors 0."""

    def setUp(self):
        self.s = ProcessSampler(ps=fake_ps())

    def test_first_sample_for_a_new_pid_is_zero_and_stores_counters(self):
        self.assertEqual(self.s._io_delta(fake_proc(io_ret=counters(100, 10)), 1), 0)
        self.assertEqual(self.s._io[1], (100, 10))

    def test_second_sample_sums_read_and_write_growth(self):
        p = fake_proc(io_ret=counters(100, 10))
        self.assertEqual(self.s._io_delta(p, 1), 0)
        p.io_counters = lambda: counters(150, 15)
        self.assertEqual(self.s._io_delta(p, 1), 55)  # (150-100) + (15-10)

    def test_equal_counters_yield_zero(self):
        p = fake_proc(io_ret=counters(100, 10))
        self.assertEqual(self.s._io_delta(p, 1), 0)
        self.assertEqual(self.s._io_delta(p, 1), 0)

    def test_access_denied_yields_zero_without_raising(self):
        self.assertEqual(
            self.s._io_delta(fake_proc(io_exc=AccessDenied()), 2), 0)

    def test_gone_process_yields_zero(self):
        self.assertEqual(
            self.s._io_delta(fake_proc(io_exc=NoSuchProcess()), 3), 0)

    def test_no_io_counters_attribute_yields_zero(self):
        self.assertEqual(self.s._io_delta(types.SimpleNamespace(pid=4), 4), 0)

    def test_dropping_counters_never_yield_negative(self):
        p = fake_proc(io_ret=counters(100, 10))
        self.assertEqual(self.s._io_delta(p, 1), 0)
        p.io_counters = lambda: counters(50, 5)
        self.assertEqual(self.s._io_delta(p, 1), 0)  # max(0, ...) clamp


if __name__ == "__main__":
    unittest.main()
