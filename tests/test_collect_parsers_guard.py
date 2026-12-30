# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Offline guards for the never-tested text parsers in spaced_monitor.collect.

These helpers parse text or a sysfs path only: no GPU, no NVML, no live
machine. Call the pure helpers directly (f493).
"""

import tempfile
import unittest

from spaced_monitor.collect import (
    _clean_model, _num, _read_num, _mib_to_bytes, _gpu_name, _text,
    _parse_nvidia, _parse_nvidia_extra, _as_int, _fmt_bytes, _fmt,
)


class TestCleanModel(unittest.TestCase):
    def test_intel_full_form(self):
        raw = "Intel(R) Core(TM) i7-9700 CPU @ 3.00GHz"
        assert _clean_model(raw) == "i7-9700"

    def test_amd_ryzen(self):
        assert _clean_model("AMD Ryzen 7 5800X") == "Ryzen 7 5800X"

    def test_amd_core_processor_suffix(self):
        raw = "AMD Ryzen 7 7800X3D 8-Core Processor"
        assert _clean_model(raw) == "Ryzen 7 7800X3D"

    def test_intel_core_prefix(self):
        assert _clean_model("Intel Core i9-13900K") == "i9-13900K"

    def test_trailing_cpu_stripped(self):
        assert _clean_model("Intel Xeon W-2123 CPU @ 3.60GHz") == "Xeon W-2123"

    def test_spaces_collapsed(self):
        assert _clean_model("AMD  Ryzen   9  3950X") == "Ryzen 9 3950X"


class TestNum(unittest.TestCase):
    def test_plain_int_string(self):
        assert _num("42") == 42.0

    def test_trailing_space(self):
        assert _num("3.5 ") == 3.5

    def test_empty_is_none(self):
        assert _num("") is None
        assert _num("   ") is None

    def test_na_is_none(self):
        assert _num("[N/A]") is None

    def test_junk_is_none(self):
        assert _num("abc") is None

    def test_inf_is_none(self):
        assert _num("inf") is None

    def test_nan_is_none(self):
        assert _num("nan") is None


class TestReadNum(unittest.TestCase):
    def test_tmp_file_number(self):
        with tempfile.TemporaryDirectory() as d:
            path = f"{d}/value"
            with open(path, "w") as f:
                f.write(" 123\n")
            assert _read_num(path) == 123.0

    def test_tmp_file_na(self):
        with tempfile.TemporaryDirectory() as d:
            path = f"{d}/value"
            with open(path, "w") as f:
                f.write("[N/A]\n")
            assert _read_num(path) is None

    def test_missing_path_is_none(self):
        assert _read_num("/nonexistent/spacedmonitor-f493") is None

    def test_directory_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            assert _read_num(d) is None


class TestMibToBytes(unittest.TestCase):
    def test_none_stays_none(self):
        assert _mib_to_bytes(None) is None

    def test_8192_mib(self):
        assert _mib_to_bytes(8192.0) == 8589934592

    def test_zero(self):
        assert _mib_to_bytes(0.0) == 0

    def test_2048_mib(self):
        assert _mib_to_bytes(2048.0) == 2147483648


class TestGpuName(unittest.TestCase):
    def test_nvidia_geforce_prefix_dropped(self):
        assert _gpu_name("NVIDIA GeForce RTX 4070") == "RTX 4070"

    def test_nvidia_prefix_dropped(self):
        assert _gpu_name("NVIDIA Tesla V100") == "Tesla V100"

    def test_geforce_without_nvidia_left_alone(self):
        assert _gpu_name("GeForce GTX 1650 ") == "GeForce GTX 1650"

    def test_plain_name_stripped(self):
        assert _gpu_name("  Radeon RX 6800  ") == "Radeon RX 6800"


class TestText(unittest.TestCase):
    def test_keeps_trimmed_string(self):
        assert _text(" 550.54.14 ") == "550.54.14"

    def test_empty_is_none(self):
        assert _text("") is None
        assert _text("   ") is None

    def test_na_is_none(self):
        assert _text("[N/A]") is None

    def test_none_input_is_none(self):
        assert _text(None) is None


class TestParseNvidia(unittest.TestCase):
    def test_well_formed_csv_line(self):
        out = "NVIDIA GeForce RTX 4070, 45, 62, 120.5, 2048, 8192"
        info = _parse_nvidia(out)
        assert info.name == "RTX 4070"
        assert info.percent == 45.0
        assert info.temp_c == 62.0
        assert info.power_w == 120.5
        assert info.mem_used == 2147483648
        assert info.mem_total == 8589934592

    def test_na_power_gives_none(self):
        out = "NVIDIA GeForce RTX 4070, 45, 62, [N/A], 2048, 8192"
        info = _parse_nvidia(out)
        assert info.power_w is None
        assert info.percent == 45.0

    def test_first_line_used(self):
        out = "NVIDIA GeForce RTX 3060, 10, 55, 100, 512, 12288\nGeForce GTX 1050, 1, 2, 3, 4, 5"
        info = _parse_nvidia(out)
        assert info.name == "RTX 3060"
        assert info.percent == 10.0

    def test_empty_is_none(self):
        assert _parse_nvidia("") is None
        assert _parse_nvidia("   \n") is None
        assert _parse_nvidia(None) is None

    def test_short_row_is_none(self):
        assert _parse_nvidia("RTX 4070, 45, 62") is None


class TestParseNvidiaExtra(unittest.TestCase):
    def test_well_formed_csv_line(self):
        extra = _parse_nvidia_extra("550.54.14, 4, 16")
        assert extra.driver == "550.54.14"
        assert extra.link_gen == "4"
        assert extra.link_width == "16"

    def test_missing_columns_padded(self):
        extra = _parse_nvidia_extra("550.54.14")
        assert extra.driver == "550.54.14"
        assert extra.link_gen is None
        assert extra.link_width is None

    def test_two_columns(self):
        extra = _parse_nvidia_extra("550.54.14, [N/A]")
        assert extra.driver == "550.54.14"
        assert extra.link_gen is None
        assert extra.link_width is None

    def test_na_maps_to_none(self):
        extra = _parse_nvidia_extra("[N/A], [N/A], [N/A]")
        assert extra.driver is None
        assert extra.link_gen is None
        assert extra.link_width is None

    def test_empty_is_none(self):
        assert _parse_nvidia_extra("") is None
        assert _parse_nvidia_extra("  ") is None
        assert _parse_nvidia_extra(None) is None


class TestAsInt(unittest.TestCase):
    def test_none_stays_none(self):
        assert _as_int(None) is None

    def test_truncates(self):
        assert _as_int(4.7) == 4

    def test_zero(self):
        assert _as_int(0) == 0


class TestFmtBytes(unittest.TestCase):
    def test_none_is_dash(self):
        assert _fmt_bytes(None) == "-"

    def test_zero(self):
        assert _fmt_bytes(0) == "0B"

    def test_below_1024(self):
        assert _fmt_bytes(1023) == "1023B"

    def test_rounds_to_k(self):
        assert _fmt_bytes(1536) == "2K"

    def test_gigabytes(self):
        assert _fmt_bytes(5 * 1024**3) == "5G"

    def test_petebytes(self):
        assert _fmt_bytes(1024**5) == "1.0P"


class TestFmt(unittest.TestCase):
    def test_none_is_dash(self):
        assert _fmt(None) == "-"

    def test_unit_appended(self):
        assert _fmt(63.4, "W") == "63W"

    def test_zero_no_unit(self):
        assert _fmt(0.0) == "0"


if __name__ == "__main__":
    unittest.main()
