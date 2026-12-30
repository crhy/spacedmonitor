# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Offline guards for the never-tested process-ownership and signal helpers.

_current_user, _safe_exe, _safe_cmdline, _oneshot, _refusal and _signal_all
were never referenced by any test (per-function word-boundary grep over
tests/ showed zero refs).  Everything here is offline: fake proc objects, an
injected kill callable, no signals sent, no psutil, no live processes (f521).
"""

import contextlib
import os
import pwd
import unittest
from unittest import mock

from spaced_monitor import processes
from spaced_monitor.processes import AppUsage


def app(name="Xkill", pids=None, user=""):
    return AppUsage(name, list(pids or []), 1.0, 0, 0.0, 0, 0.0, user, "")


class FakeProc:
    """A psutil.Process stand-in whose exe()/cmdline() can be set or raised."""

    def __init__(self, exe=None, cmdline=None, exe_raises=None,
                 cmdline_raises=None):
        self._exe = exe
        self._cmdline = cmdline
        self._exe_raises = exe_raises
        self._cmdline_raises = cmdline_raises

    def exe(self):
        if self._exe_raises is not None:
            raise self._exe_raises
        return self._exe

    def cmdline(self):
        if self._cmdline_raises is not None:
            raise self._cmdline_raises
        return self._cmdline


class TestCurrentUser(unittest.TestCase):
    def test_matches_pwd_lookup_of_uid(self):
        assert processes._current_user() == pwd.getpwuid(os.getuid()).pw_name

    def test_unknown_uid_returns_empty(self):
        with mock.patch.object(processes.pwd, "getpwuid",
                               side_effect=KeyError("no such uid")):
            assert processes._current_user() == ""


class TestSafeExe(unittest.TestCase):
    def test_normal_exe(self):
        got = processes._safe_exe(FakeProc(exe="/usr/bin/x"))
        assert got == "/usr/bin/x"

    def test_permission_error_yields_empty(self):
        got = processes._safe_exe(FakeProc(exe_raises=PermissionError()))
        assert got == ""

    def test_none_exe_yields_empty(self):
        assert processes._safe_exe(FakeProc(exe=None)) == ""


class TestSafeCmdline(unittest.TestCase):
    def test_normal_cmdline(self):
        got = processes._safe_cmdline(FakeProc(cmdline=["x", "y"]))
        assert got == ["x", "y"]

    def test_raising_yields_empty_list(self):
        got = processes._safe_cmdline(FakeProc(cmdline_raises=PermissionError()))
        assert got == []

    def test_none_cmdline_yields_empty_list(self):
        assert processes._safe_cmdline(FakeProc(cmdline=None)) == []


class TestOneshot(unittest.TestCase):
    def test_fake_without_oneshot_gets_nullcontext(self):
        got = processes._oneshot(FakeProc())
        assert isinstance(got, contextlib.nullcontext)
        with got:
            pass

    def test_fake_with_oneshot_calls_it_once_and_returns_context(self):
        ctx = object()
        calls = []

        class WithOneshot(FakeProc):
            def oneshot(self):
                calls.append(1)
                return ctx

        got = processes._oneshot(WithOneshot())
        assert calls == [1]
        assert got is ctx


class TestRefusal(unittest.TestCase):
    def test_pid_1_protected(self):
        got = processes._refusal(app(pids=[1]), 4242, os.getuid())
        assert got == "refusing to end Xkill: protected process 1"

    def test_pid_2_protected(self):
        got = processes._refusal(app(pids=[2]), 4242, os.getuid())
        assert got == "refusing to end Xkill: protected process 2"

    def test_own_pid_protected(self):
        got = processes._refusal(app(pids=[4242]), 4242, os.getuid())
        assert got == "refusing to end Xkill: protected process 4242"

    def test_essential_name(self):
        got = processes._refusal(app(name="Xorg", pids=[9]), 4242, os.getuid())
        assert got == ("System display (Xorg) is essential to the system or "
                      "desktop session: ending it could make the session "
                      "unusable.")

    def test_wrong_owner_refused(self):
        got = processes._refusal(app(pids=[7], user="someone"), 4242,
                                 os.getuid())
        assert got == ("Xkill belongs to someone: ending it needs an "
                       "administrator.")

    def test_root_uid_never_owner_refused(self):
        got = processes._refusal(app(pids=[7], user="someone"), 4242, 0)
        assert got is None

    def test_unknown_uid_owner_allows(self):
        with mock.patch.object(processes.pwd, "getpwuid",
                               side_effect=KeyError("no such uid")):
            got = processes._refusal(app(pids=[7], user="someone"), 4242,
                                     987654)
        assert got is None

    def test_plain_app_allowed(self):
        got = processes._refusal(app(pids=[7]), 4242, os.getuid())
        assert got is None


class TestSignalAll(unittest.TestCase):
    def test_success_message_and_kill_calls(self):
        sent = []
        got = processes._signal_all(app(pids=[11, 12]), 9,
                                    lambda pid, sig: sent.append((pid, sig)))
        assert got == (True, "ended Xkill (2 process(es))")
        assert sent == [(11, 9), (12, 9)]

    def test_all_already_gone(self):
        def kill(pid, sig):
            raise ProcessLookupError()

        got = processes._signal_all(app(pids=[11, 12]), 9, kill)
        assert got == (True, "Xkill was already gone")

    def test_permission_error_refuses(self):
        def kill(pid, sig):
            raise PermissionError()

        got = processes._signal_all(app(pids=[11], user="someone"), 9, kill)
        assert got == (False, "Xkill belongs to someone: ending it needs an "
                              "administrator.")

    def test_partial_success_counts_kills(self):
        def kill(pid, sig):
            if pid == 11:
                raise ProcessLookupError()

        got = processes._signal_all(app(pids=[11, 12]), 15, kill)
        assert got == (True, "ended Xkill (1 process(es))")


if __name__ == "__main__":
    unittest.main()
