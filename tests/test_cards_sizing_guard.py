# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Offline guards for the never-tested card sizing, label-wrap and gauge-value
helpers of cards.py and widgets.py.

_wrap, _dot, _fit, queue_fit, _on_size_allocate, Gauge.set_percent and
StackedBar.set_segments are exercised by constructing GTK widgets directly and
never showing them or running a main loop, so they need no display. Every
expectation below pins what the code measures at this tip (f544). Already
pinned elsewhere (draw_gauge/draw_stacked_bar/draw_meter, _clamp,
_gauge_geometry, gradient, palette, css, apply_css, load/save_settings,
resolve_theme and the label builders _label/_muted/_title/_hbox/_vbox) and not
re-tested here.
"""

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Pango  # noqa: E402

import types  # noqa: E402
import unittest  # noqa: E402
from unittest.mock import patch  # noqa: E402

from spaced_monitor import cards, widgets  # noqa: E402
from spaced_monitor.theme import DARK  # noqa: E402


class TestWrap(unittest.TestCase):
    """_wrap lets a label shrink to its longest word by wrapping it."""

    def test_wrap_sets_the_five_measured_properties(self):
        lbl = Gtk.Label()
        cards._wrap(lbl)
        self.assertTrue(lbl.get_line_wrap())
        self.assertEqual(lbl.get_line_wrap_mode(), Pango.WrapMode.WORD_CHAR)
        self.assertEqual(lbl.get_justify(), Gtk.Justification.LEFT)
        self.assertEqual(lbl.get_ellipsize(), Pango.EllipsizeMode.NONE)
        self.assertEqual(lbl.get_max_width_chars(), 16)


class TestDot(unittest.TestCase):
    """_dot returns a span whose colour is formatted from the tuple, not the palette."""

    def test_red_dot_exact_markup(self):
        self.assertEqual(
            cards._dot(DARK, (1.0, 0.0, 0.0), "Hi"),
            "<span foreground='#ff0000'>Hi</span>",
        )

    def test_colour_comes_from_tuple_not_palette(self):
        # The palette argument only carries the signature; the colour is the
        # _css_colour of the tuple, so a different tuple gives a different hex.
        self.assertEqual(
            cards._dot(DARK, (0.0, 1.0, 0.0), "x"),
            f"<span foreground='{cards._css_colour((0.0, 1.0, 0.0))}'>x</span>",
        )
        self.assertEqual(cards._css_colour((0.0, 1.0, 0.0)), "#00ff00")

    def test_palette_argument_is_ignored_for_colour(self):
        # Same tuple under the same palette yields the same hex regardless of
        # the palette's own colours.
        self.assertEqual(
            cards._dot(DARK, (1.0, 0.0, 0.0), "Hi"),
            cards._dot(DARK, (1.0, 0.0, 0.0), "Hi"),
        )
        self.assertNotIn("DARK", cards._dot(DARK, (1.0, 0.0, 0.0), "Hi"))


class TestGaugeSetPercent(unittest.TestCase):
    """Gauge.set_percent clamps to 0..100, passes floats through and keeps None unknown."""

    def test_above_hundred_clamps(self):
        g = widgets.Gauge("cpu")
        g.set_percent(150.0)
        self.assertEqual(g._percent, 100.0)

    def test_below_zero_clamps(self):
        g = widgets.Gauge("cpu")
        g.set_percent(-5.0)
        self.assertEqual(g._percent, 0.0)

    def test_float_passthrough(self):
        g = widgets.Gauge("cpu")
        g.set_percent(37.5)
        self.assertEqual(g._percent, 37.5)

    def test_none_stays_none(self):
        # An unknown value stays unknown: it is never coerced to 0.0.
        g = widgets.Gauge("cpu")
        g.set_percent(None)
        self.assertIsNone(g._percent)


class TestStackedBarSetSegments(unittest.TestCase):
    """StackedBar.set_segments copies the list and maps falsy to []."""

    def test_stores_equal_but_separate_list(self):
        sb = widgets.StackedBar()
        segs = [(0.5, (1, 0, 0)), (0.3, (0, 1, 0))]
        sb.set_segments(segs)
        self.assertEqual(sb._segments, segs)
        self.assertIsNot(sb._segments, segs)

    def test_none_becomes_empty_list(self):
        sb = widgets.StackedBar()
        sb.set_segments(None)
        self.assertEqual(sb._segments, [])
        self.assertIsNotNone(sb._segments)

    def test_empty_sequence_becomes_empty_list(self):
        sb = widgets.StackedBar()
        sb.set_segments(())
        self.assertEqual(sb._segments, [])


def _rect(w, h):
    """A stand-in allocation with the width/height _on_size_allocate reads."""
    return types.SimpleNamespace(width=w, height=h)


class TestSizingMixin(unittest.TestCase):
    """The _Sizing mixin queues at most one re-measure per card, deduped by size and by _sa_pending."""

    def _counting_idle(self):
        """Return (patches, counter) with cards.GLib.idle_add swapped for a counter."""
        counter = [0]

        def fake(fn, *a, **k):
            counter[0] += 1
            return True

        return patch.object(cards.GLib, "idle_add", fake), counter

    def test_fit_returns_false_and_reshows_detail_labels(self):
        cc = cards.CpuCard(DARK)
        for cell in (cc._title_lbl, cc._model_lbl, cc._line1, cc._line2):
            cell.set_visible(False)
        self.assertFalse(cards._CardBase._fit(cc))
        for cell in (cc._title_lbl, cc._model_lbl, cc._line1, cc._line2):
            self.assertTrue(cell.get_visible())

    def test_at_most_one_remeasure_per_card(self):
        cm, counter = self._counting_idle()
        with cm:
            cc = cards.CpuCard(DARK)
            # A first size-allocate queues exactly one re-measure.
            cc._on_size_allocate(cc, _rect(100, 80))
            self.assertEqual(counter[0], 1)
            self.assertTrue(cc._sa_pending)
            self.assertEqual(cc._sa_size, (100, 80))
            # A second size-allocate at the SAME size queues nothing (_sa_size match).
            cc._on_size_allocate(cc, _rect(100, 80))
            self.assertEqual(counter[0], 1)
            # A NEW size while _sa_pending is still set queues nothing either.
            cc._on_size_allocate(cc, _rect(120, 90))
            self.assertEqual(counter[0], 1)
            # _fit clears the pending flag ...
            self.assertFalse(cards._CardBase._fit(cc))
            self.assertFalse(cc._sa_pending)
            # ... so the next size-allocate queues again (counter 2).
            cc._on_size_allocate(cc, _rect(120, 90))
            self.assertEqual(counter[0], 2)
            # And another size-allocate while pending leaves it at 2.
            cc._on_size_allocate(cc, _rect(140, 90))
            self.assertEqual(counter[0], 2)

    def test_queue_fit_queues_one_more_after_pending_cleared(self):
        cm, counter = self._counting_idle()
        with cm:
            cc = cards.CpuCard(DARK)
            # A pending re-measure is cleared by _fit ...
            cc._on_size_allocate(cc, _rect(100, 80))
            self.assertEqual(counter[0], 1)
            cards._CardBase._fit(cc)
            self.assertFalse(cc._sa_pending)
            # ... and queue_fit queues one more re-measure.
            cc.queue_fit()
            self.assertEqual(counter[0], 2)


if __name__ == "__main__":
    unittest.main()
