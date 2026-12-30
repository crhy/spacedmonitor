# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Offline guards for the never-tested name/desktop/flatpak helpers.

These helpers classify process names, derive app names from an exe path or a
cmdline, read a .desktop file, read a Flatpak app id and format a rate. They
are pure (stdlib only, no GPU, no live machine), so they are called directly
(f503). No test before this referenced them (per-function word-boundary grep
over tests/ showed zero refs).
"""

import builtins
import os
import tempfile
import unittest
from unittest import mock

from spaced_monitor import processes


class TestIsVersion(unittest.TestCase):
    def test_dotted_version(self):
        assert processes._is_version("2.1.287")

    def test_empty_is_false(self):
        assert not processes._is_version("")

    def test_has_letters_is_false(self):
        assert not processes._is_version("python3")

    def test_digits_only(self):
        assert processes._is_version("12")

    def test_leading_dot(self):
        assert processes._is_version(".1")


class TestIsInterpreter(unittest.TestCase):
    def test_python_with_version(self):
        assert processes._is_interpreter("python3.14")

    def test_python_space_tail_not_version(self):
        assert not processes._is_interpreter("python3 abc")

    def test_upper_python_lowered(self):
        assert processes._is_interpreter("PYTHON3.14")

    def test_generic_node(self):
        assert processes._is_interpreter("node")

    def test_generic_bash(self):
        assert processes._is_interpreter("bash")

    def test_plain_python(self):
        assert processes._is_interpreter("python")

    def test_plain_name_false(self):
        assert not processes._is_interpreter("foo")


class TestScriptOf(unittest.TestCase):
    def test_dash_m_module(self):
        assert processes._script_of(["python3", "-m", "MOD"]) == "-m MOD"

    def test_dash_c_code(self):
        assert processes._script_of(["python3", "-c", "CODE"]) == "-c CODE"

    def test_dash_c_missing_code(self):
        assert processes._script_of(["python3", "-c"]) == "-c "

    def test_value_option_skips_next(self):
        got = processes._script_of(["python3", "-W", "ignore", "script.py"])
        assert got == "script.py"

    def test_first_non_option_arg(self):
        assert processes._script_of(["python3", "script.py"]) == "script.py"

    def test_empty_cmdline(self):
        assert processes._script_of([]) == ""

    def test_none_cmdline(self):
        assert processes._script_of(None) == ""


class TestGroupKey(unittest.TestCase):
    def test_interpreter_groups_by_script(self):
        key = processes._group_key(
            "python3.14", "rhy", ["python3.14", "app.py"])
        assert key == ("python3.14\0app.py", "rhy")

    def test_interpreter_no_script(self):
        key = processes._group_key("python3.14", "rhy", ["python3.14"])
        assert key == ("python3.14\0", "rhy")

    def test_plain_name_key(self):
        key = processes._group_key("foo", "rhy", ["foo"])
        assert key == ("foo", "rhy")


class TestNameFromExe(unittest.TestCase):
    def test_skips_generic_dirs(self):
        assert processes._name_from_exe("/opt/MyApp/bin/myapp") == "MyApp"

    def test_first_letter_upper(self):
        assert processes._name_from_exe("/opt/app/bin/x") == "App"

    def test_backslash_normalised(self):
        got = processes._name_from_exe("C:\\Program Files\\App\\tool.exe")
        assert got == "App"

    def test_empty_exe(self):
        assert processes._name_from_exe("") == ""

    def test_all_skip_dirs(self):
        # every parent dir is in _SKIP_DIRS or empty -> ""
        assert processes._name_from_exe("/bin/x") == ""


class TestNameFromCmdline(unittest.TestCase):
    def test_dash_m_first_segment(self):
        got = processes._name_from_cmdline(["python3", "-m", "pkg.mod"])
        assert got == "Pkg"

    def test_dash_c_skipped(self):
        assert processes._name_from_cmdline(["python3", "-c", "print()"]) == ""

    def test_version_stem_skipped(self):
        assert processes._name_from_cmdline(["python3", "2.1.287"]) == ""

    def test_name_map(self):
        got = processes._name_from_cmdline(["python3", "pi"])
        assert got == "pi (coding agent)"

    def test_name_map_strata_py(self):
        got = processes._name_from_cmdline(["python3", "strata.py"])
        assert got == "Strata"

    def test_leading_dash_stem_skipped(self):
        assert processes._name_from_cmdline(["python3", "-m", "-x"]) == ""

    def test_plain_script_capitalised(self):
        got = processes._name_from_cmdline(["python3", "worker.py"])
        assert got == "Worker"

    def test_no_script(self):
        assert processes._name_from_cmdline(["python3"]) == ""


class TestReadDesktop(unittest.TestCase):
    def test_reads_keys(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "app.desktop")
            with open(path, "w", encoding="utf-8") as f:
                f.write("[Desktop Entry]\n"
                        "Exec=  /usr/bin/app --flag \n"
                        "Icon=app-icon\n"
                        "StartupWMClass=App\n")
            keys = processes._read_desktop(path)
        assert keys["Exec"] == "/usr/bin/app --flag"
        assert keys["Icon"] == "app-icon"
        assert keys["StartupWMClass"] == "App"

    def test_missing_path(self):
        assert processes._read_desktop("/no/such/file.desktop") == {}


class TestFlatpakAppId(unittest.TestCase):
    def test_nonexistent_pid(self):
        assert processes._flatpak_app_id(999999999) == ""

    def test_reads_flatpak_info(self):
        class FakeFile:
            def __enter__(self):
                return iter(["[Instance]\n", "FlatpakAppID=org.test.App\n"])

            def __exit__(self, *a):
                return False

        with mock.patch.object(builtins, "open", return_value=FakeFile()):
            assert processes._flatpak_app_id(1234) == "org.test.App"

    def test_reads_cgroup(self):
        def fake_open(path, *a, **k):
            if "cgroup" in path:
                return _FakeCgroup("10::/system.slice/flatpak/org.gnome.Text-Editor/app\n")
            raise OSError("no flatpak-info")

        class _FakeCgroup:
            def __init__(self, line):
                self._line = line

            def __enter__(self):
                return iter([self._line])

            def __exit__(self, *a):
                return False

        with mock.patch.object(builtins, "open", side_effect=fake_open):
            got = processes._flatpak_app_id(1234)
        assert got == "org.gnome.Text-Editor"


class TestFmtBps(unittest.TestCase):
    def test_zero(self):
        assert processes._fmt_bps(0) == "-"

    def test_negative(self):
        assert processes._fmt_bps(-5) == "-"

    def test_bytes(self):
        assert processes._fmt_bps(500) == "500B/s"

    def test_kibibyte(self):
        assert processes._fmt_bps(1024) == "1K/s"


if __name__ == "__main__":
    unittest.main()
