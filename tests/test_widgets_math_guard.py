# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Offline guards for the never-tested pure math helpers in widgets.py.

_clamp, _arc_point, _graph_area, _value_y, _interp_y, _envelope and
_spark_points touch no cairo context, no GTK widget and no filesystem, so
they are exercised directly and every expectation below pins what the
code measures at this tip (f535). The cairo-context helpers (_arc_path,
_rounded_rect, _draw_gauge_text, _polyline, _fill_under, _series_points)
and the GTK classes are not re-tested here.
"""

import pytest

from spaced_monitor import widgets


# --- _clamp -----------------------------------------------------------------

def test_clamp_passes_inrange_value():
    assert widgets._clamp(0.5) == 0.5


def test_clamp_below_lo_pins_to_lo():
    assert widgets._clamp(-1) == 0.0


def test_clamp_above_hi_pins_to_hi():
    assert widgets._clamp(5) == 1.0


def test_clamp_none_becomes_lo():
    assert widgets._clamp(None) == 0.0
    assert widgets._clamp(None, 0.3, 0.8) == 0.3


def test_clamp_explicit_lo_hi_bounds():
    assert widgets._clamp(0.25, 0.3, 0.8) == 0.3
    assert widgets._clamp(-1, 0.3, 0.8) == 0.3
    assert widgets._clamp(9, 0.3, 0.8) == 0.8


# --- _arc_point --------------------------------------------------------------

def test_arc_point_zero_degrees_is_east():
    assert widgets._arc_point(0, 0, 1, 0) == (1.0, 0.0)


def test_arc_point_90_degrees_is_down_y_cairo_ydown():
    x, y = widgets._arc_point(0, 0, 1, 90)
    assert x == pytest.approx(0.0, abs=1e-12)
    assert y == pytest.approx(1.0)


def test_arc_point_180_degrees_is_west_of_offset_center():
    assert widgets._arc_point(10, 20, 2, 180) == pytest.approx((8.0, 20.0))


# --- _graph_area -------------------------------------------------------------

def test_graph_area_fixed_margins():
    # x0=34.0, y0=6.0, x1=w-8.0, y1=h-16.0
    assert widgets._graph_area(100, 60) == (34.0, 6.0, 92.0, 44.0)


# --- _value_y ----------------------------------------------------------------

def test_value_y_maps_mid_to_mid():
    assert widgets._value_y(50, 0, 100, 0, 100) == 50.0


def test_value_y_min_maps_to_bottom_y1():
    assert widgets._value_y(0, 0, 100, 0, 100) == 100.0


def test_value_y_max_maps_to_top_y0():
    assert widgets._value_y(100, 0, 100, 0, 100) == 0.0


def test_value_y_degenerate_range_returns_y1():
    assert widgets._value_y(5, 0, 10, 5, 5) == 10


# --- _interp_y ---------------------------------------------------------------

def test_interp_y_empty_returns_zero():
    assert widgets._interp_y([], 5) == 0.0


def test_interp_y_flat_before_first_point():
    pts = [(0, 10), (10, 20), (20, 30)]
    assert widgets._interp_y(pts, -1) == 10


def test_interp_y_linear_in_middle():
    pts = [(0, 10), (10, 20), (20, 30)]
    assert widgets._interp_y(pts, 5) == 15.0


def test_interp_y_flat_after_last_point():
    pts = [(0, 10), (10, 20), (20, 30)]
    assert widgets._interp_y(pts, 25) == 30


def test_interp_y_zero_span_pair_returns_last_y():
    assert widgets._interp_y([(0, 1), (0, 2)], 5) == 2


# --- _envelope ---------------------------------------------------------------

def test_envelope_empty_a_returns_copy_of_b():
    b = [(1, 2)]
    got = widgets._envelope([], b)
    assert got == b
    assert got is not b


def test_envelope_empty_b_returns_copy_of_a():
    a = [(1, 3)]
    got = widgets._envelope(a, [])
    assert got == a
    assert got is not a


def test_envelope_merges_on_x_with_smaller_y_winning():
    a = [(0, 10), (10, 5)]
    b = [(0, 6), (10, 12)]
    assert widgets._envelope(a, b) == [(0, 6), (10, 5)]


# --- _spark_points -----------------------------------------------------------

def test_spark_points_empty_returns_empty():
    assert widgets._spark_points([], 0, 10, 0, 10, 100) == []


def test_spark_points_single_value_plotted_at_x1():
    assert widgets._spark_points([50], 0, 10, 0, 10, 100) == [(10, 5.0)]


def test_spark_points_evenly_spaced_with_clamp_at_maxv():
    # 200/100 = 2 goes through _clamp and pins to the top y0.
    assert widgets._spark_points([0, 100, 200], 0, 10, 0, 20, 100) == [
        (0.0, 20.0),
        (5.0, 0.0),
        (10.0, 0.0),
    ]


def test_spark_points_negative_value_pins_to_y1():
    assert widgets._spark_points([-50, 0], 0, 10, 0, 20, 100) == [
        (0.0, 20.0),
        (10.0, 20.0),
    ]
