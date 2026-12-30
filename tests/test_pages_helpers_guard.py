# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Offline guards for the never-tested helpers of pages.py.

_fraction, system_only and _value_text touch no Gtk widget and no display,
so they are exercised directly and every expectation below pins what the
code measures at this tip (f544). visible_apps, core_meters, fan_rows,
core_summary and the Gtk builders (_muted, _title_label, _value,
_big_value, _flat_button, the *Card classes) are not re-tested here:
visible_apps and friends already have refs in tests/test_pages.py, and the
Gtk builders need widgets.
"""

import pytest

from spaced_monitor import pages
from spaced_monitor.processes import AppUsage


# --- _fraction ---------------------------------------------------------------

def test_fraction_negative_clamps_to_zero():
    assert pages._fraction(-5) == 0.0


def test_fraction_zero_stays_zero():
    assert pages._fraction(0.0) == 0.0


def test_fraction_mid_value_becomes_half():
    assert pages._fraction(50) == 0.5


def test_fraction_above_hundred_clamps_to_one():
    assert pages._fraction(150) == 1.0


def test_fraction_none_becomes_zero():
    assert pages._fraction(None) == 0.0


def test_fraction_exact_hundred_is_one():
    assert pages._fraction(100.0) == 1.0


def test_fraction_just_below_hundred_stays_below_one():
    assert pages._fraction(99.999) == pytest.approx(0.99999)


# --- system_only -------------------------------------------------------------

def _app(name, user):
    """Build one AppUsage owned by `user` for scope tests."""
    return AppUsage(name, [1], 0.0, 0, 0.0, 0, 0.0, user, "")


def test_system_only_keeps_only_root_apps():
    kept = pages.system_only([_app("a", "root"), _app("b", "bob"),
                              _app("c", "root")])
    assert len(kept) == 2
    assert all(a.user == "root" for a in kept)


def test_system_only_preserves_input_order():
    kept = pages.system_only([_app("first", "root"), _app("skip", "bob"),
                              _app("second", "root")])
    assert [a.name for a in kept] == ["first", "second"]


def test_system_only_empty_list_gives_empty():
    assert pages.system_only([]) == []


# --- _value_text -------------------------------------------------------------

def test_value_text_cpu_uses_percent_rounding():
    assert pages._value_text("cpu", 0.5) == "0%"
    assert pages._value_text("cpu", 0.0) == "0%"


def test_value_text_cpu_rounds_half_up_like_fmt_percent():
    assert pages._value_text("cpu", 42.6) == "43%"


def test_value_text_gpu_uses_percent_too():
    assert pages._value_text("gpu", 100.0) == "100%"


def test_value_text_ram_uses_bytes_gb():
    assert pages._value_text("ram", 1024 ** 3) == "1.0 GB"
    assert pages._value_text("ram", 0) == "0.0 GB"


def test_value_text_disk_uses_rate():
    assert pages._value_text("disk", 5.0) == "5 B/s"
    assert pages._value_text("disk", 0.0) == "0 B/s"


def test_value_text_unknown_column_falls_to_empty_string():
    assert pages._value_text("zzz", 1) == ""
