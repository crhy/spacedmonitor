# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Unit tests for the gauge cards in spaced_monitor.cards.

Every card is built headless with the real DARK palette and updated from a
real Snapshot built out of collect.py's dataclasses (the widgets construct
without a display, only rendering needs one).  Pins update(), the EMDASH
branches, the shared-iGPU branches, set_palette() and _fit().
"""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from spaced_monitor import format as fmt
from spaced_monitor.cards import (CpuCard, DiskCard, GpuCard, GpuMemoryCard,
                                  MemoryCard, NetworkCard, TemperatureCard)
from spaced_monitor.collect import (CpuInfo, DiskInfo, GpuInfo, MemInfo,
                                    NetInfo, Snapshot, Temperature)
from spaced_monitor.theme import DARK, LIGHT, _css_colour

GB = 1024 ** 3
EMDASH = fmt.EMDASH


def _cpu(model="Intel(R) Core(TM) i7-9700K CPU @ 3.60GHz", percent=38.0,
         freq_mhz=4600.0, temp_c=45.0):
    """A CpuInfo with sane defaults (113 °F, 4.6 GHz)."""
    return CpuInfo(model, percent, [], freq_mhz, temp_c)


def _mem(total=16 * GB, apps=10 * GB, cache=2 * GB, available=6 * GB):
    """A MemInfo (used 10 GB, free 4 GB with cache 2 GB)."""
    return MemInfo(total, apps, cache, available, 0, 0)


def _gpu(name="NVIDIA GeForce RTX 3080", percent=42.0, temp_c=90.0,
         power_w=235.0, mem_used=int(2.5 * GB), mem_total=10 * GB,
         shared=False, temp_label=""):
    """A GpuInfo: discrete 10 GB VRAM unless shared=True."""
    return GpuInfo(name, percent, temp_c, power_w, mem_used, mem_total,
                   shared=shared, temp_label=temp_label)


def _disk(read_bps=2048.0, write_bps=0.0, used=250 * GB, total=500 * GB):
    """A DiskInfo (2 KB/s reads, 50% of 500 GB used)."""
    return DiskInfo(read_bps, write_bps, used, total)


def _net(rx_bps=1024.0, tx_bps=0.0):
    """A NetInfo (1 KB/s down, 0 B/s up)."""
    return NetInfo(rx_bps, tx_bps)


def _snapshot(c=None, m=None, g=None, d=None, n=None, temps=()):
    """A real Snapshot; pass gpu=None explicitly for the no-GPU case."""
    return Snapshot(cpu=c if c is not None else _cpu(),
                    memory=m if m is not None else _mem(),
                    gpu=g,
                    disk=d if d is not None else _disk(),
                    net=n if n is not None else _net(),
                    fans=[], cpu_power_w=None, uptime_s=0.0,
                    temperatures=list(temps))


def _markup(pal, colour, text):
    """The markup cards._dot() produces for pal.colour and text."""
    return f"<span foreground='{_css_colour(getattr(pal, colour))}'>{text}</span>"


class TestCpuCardUpdate(unittest.TestCase):
    """CpuCard.update: gauge, model label, temp and frequency lines."""

    def test_update_fills_every_cell(self):
        card = CpuCard(DARK)
        card.update(_snapshot(g=None))
        self.assertEqual(card._title_lbl.get_text(), "CPU")
        self.assertEqual(card._model_lbl.get_text(),
                          "Intel(R) Core(TM) i7-9700K CPU @ 3.60GHz")
        self.assertEqual(card._line1.get_text(), "113 °F")
        self.assertEqual(card._line2.get_text(), "4.6 GHz")
        self.assertEqual(card._gauge._percent, 38.0)

    def test_missing_model_temp_freq_are_emdash(self):
        card = CpuCard(DARK)
        card.update(_snapshot(c=_cpu(model="", freq_mhz=None, temp_c=None),
                              g=None))
        self.assertEqual(card._model_lbl.get_text(), EMDASH)
        self.assertEqual(card._line1.get_text(), EMDASH)
        self.assertEqual(card._line2.get_text(), EMDASH)


class TestGpuCardUpdate(unittest.TestCase):
    """GpuCard.update: the no-GPU card is all EMDASH, gauge None."""

    def test_gpu_none(self):
        card = GpuCard(DARK)
        card.update(_snapshot(g=None))
        self.assertIsNone(card._gauge._percent)
        self.assertEqual(card._title_lbl.get_text(), "GPU")
        for lbl in (card._model_lbl, card._line1, card._line2):
            self.assertEqual(lbl.get_text(), EMDASH)

    def test_gpu_fills_gauge_name_temp_power(self):
        card = GpuCard(DARK)
        card.update(_snapshot(g=_gpu()))
        self.assertEqual(card._gauge._percent, 42.0)
        self.assertEqual(card._model_lbl.get_text(), "NVIDIA GeForce RTX 3080")
        self.assertEqual(card._line1.get_text(), "194 °F")
        self.assertEqual(card._line2.get_text(), "235 W")

    def test_gpu_missing_name_and_power(self):
        card = GpuCard(DARK)
        card.update(_snapshot(g=_gpu(name=None, power_w=None)))
        self.assertEqual(card._model_lbl.get_text(), EMDASH)
        self.assertEqual(card._line2.get_text(), EMDASH)


class TestMemoryCardUpdate(unittest.TestCase):
    """MemoryCard.update: gauge percent, pair, bar segments and legend."""

    def test_gauge_pair_segments_legend(self):
        card = MemoryCard(DARK)
        card.update(_snapshot(g=None))
        self.assertAlmostEqual(card._gauge._percent, 62.5)
        self.assertEqual(card._title_lbl.get_text(), "MEMORY")
        self.assertEqual(card._big_lbl.get_text(), "10.0 / 16 GB")
        self.assertEqual(card._bar._segments,
                          [(0.625, DARK.cpu_start),
                           (0.125, DARK.gpu_memory_start),
                           (0.25, DARK.cpu_end)])
        self.assertEqual(card._legend.get_text(),
                          "Apps 10.0 GB  Cache 2.0 GB\n"
                          "Free 4.0 GB · RAM " + EMDASH)
        self.assertEqual(card._legend.get_tooltip_text(),
                          "RAM temperature: hottest available RAM sensor; "
                          "— means unavailable.")

    def test_ram_sensor_appends_hottest_reading(self):
        card = MemoryCard(DARK)
        temps = [Temperature("jc42", "SOD1", 55.0),
                 Temperature("dram", "DIMM0", 60.0),
                 Temperature("coretemp", "Package id 0", 85.0)]
        card.update(_snapshot(g=None, temps=temps))
        self.assertEqual(card._legend.get_text(),
                          "Apps 10.0 GB  Cache 2.0 GB\n"
                          "Free 4.0 GB · RAM 140 °F")

    def test_zero_total_percent_is_zero(self):
        card = MemoryCard(DARK)
        card.update(_snapshot(g=None, m=_mem(total=0, apps=0, cache=0,
                                             available=0)))
        self.assertEqual(card._gauge._percent, 0)
        self.assertEqual(card._big_lbl.get_text(), "0.0 / 0 GB")

    def test_free_clamped_when_available_below_cache(self):
        card = MemoryCard(DARK)
        card.update(_snapshot(g=None,
                              m=_mem(total=16 * GB, apps=15 * GB,
                                     cache=2 * GB, available=1 * GB)))
        self.assertAlmostEqual(card._gauge._percent, 93.75)
        self.assertEqual(card._bar._segments[2][0], 0.0)
        self.assertEqual(card._legend.get_text(),
                          "Apps 15.0 GB  Cache 2.0 GB\n"
                          "Free 0.0 GB · RAM " + EMDASH)


class TestGpuMemoryCardUpdate(unittest.TestCase):
    """GpuMemoryCard.update: discrete VRAM, the shared-iGPU and empty branches."""

    def test_discrete_vram(self):
        card = GpuMemoryCard(DARK)
        card.update(_snapshot(g=_gpu()))
        self.assertEqual(card._title_lbl.get_text(),
                          "VRAM · NVIDIA GeForce RTX 3080")
        self.assertAlmostEqual(card._gauge._percent, 25.0)
        self.assertEqual(card._big_lbl.get_text(), "2.5 / 10 GB")
        self.assertEqual(card._bar._segments,
                          [(0.25, DARK.gpu_memory_start),
                           (0.75, DARK.cpu_end)])
        self.assertEqual(card._legend.get_text(), "Available 7.5 GB")

    def test_discrete_without_name_never_prints_none(self):
        card = GpuMemoryCard(DARK)
        card.update(_snapshot(g=_gpu(name=None)))
        self.assertEqual(card._title_lbl.get_text(), "VRAM")

    def test_discrete_without_usage_is_emdash(self):
        card = GpuMemoryCard(DARK)
        card.update(_snapshot(g=_gpu(mem_used=None)))
        self.assertIsNone(card._gauge._percent)
        self.assertEqual(card._big_lbl.get_text(), EMDASH)
        self.assertEqual(card._bar._segments, [])
        self.assertEqual(card._legend.get_text(), "")

    def test_gpu_none(self):
        card = GpuMemoryCard(DARK)
        card.update(_snapshot(g=None))
        self.assertEqual(card._title_lbl.get_text(), "VRAM")
        self.assertIsNone(card._gauge._percent)
        self.assertEqual(card._big_lbl.get_text(), EMDASH)
        self.assertEqual(card._bar._segments, [])
        self.assertEqual(card._legend.get_text(), "")

    def test_shared_igpu_shares_system_ram(self):
        card = GpuMemoryCard(DARK)
        card.update(_snapshot(g=_gpu(name="Intel UHD Graphics 630",
                                     shared=True, mem_used=None,
                                     mem_total=16 * GB)))
        self.assertEqual(card._title_lbl.get_text(),
                          "Shared memory · Intel UHD Graphics 630")
        self.assertIsNone(card._gauge._percent)
        self.assertEqual(card._big_lbl.get_text(), "16.0 GB")
        self.assertEqual(card._bar._segments,
                          [(1.0, DARK.gpu_memory_start)])
        self.assertEqual(card._legend.get_text(),
                          "Shared with system RAM (16.0 GB total); "
                          "usage is not reported without root")

    def test_shared_without_name_has_no_separator(self):
        card = GpuMemoryCard(DARK)
        card.update(_snapshot(g=_gpu(name="", shared=True, mem_used=None,
                                     mem_total=16 * GB)))
        self.assertEqual(card._title_lbl.get_text(), "Shared memory")


class TestTemperatureCard(unittest.TestCase):
    """TemperatureCard.update: recorded values, legend markup, unit switch."""

    def test_update_records_values_and_colours_legend(self):
        card = TemperatureCard(DARK)
        card.update(_snapshot(g=_gpu()))
        self.assertEqual(card._graph._series[0][1], [113.0])
        self.assertEqual(card._graph._series[1][1], [194.0])
        self.assertEqual(card._graph._y_min, 86.0)
        self.assertEqual(card._graph._y_max, 194.0)
        self.assertEqual(card._cpu_lbl.get_label(),
                          _markup(DARK, "cpu_temp", "● CPU 113 °F"))
        self.assertEqual(card._gpu_lbl.get_label(),
                          _markup(DARK, "gpu_temp", "● GPU 194 °F"))
        self.assertEqual(card._gpu_lbl.get_tooltip_text(),
                          "NVIDIA GeForce RTX 3080")

    def test_record_false_does_not_push_a_sample(self):
        card = TemperatureCard(DARK)
        card.update(_snapshot(g=_gpu()), record=False)
        self.assertEqual(card._graph._series[0][1], [])
        self.assertEqual(card._graph._series[1][1], [])

    def test_the_legend_says_when_the_temperature_is_the_cpu_packages(self):
        card = TemperatureCard(DARK)
        for label, name in (("(CPU package)", "GPU (CPU package)"), ("", "GPU")):
            card.update(_snapshot(g=_gpu(shared=True, mem_used=None, temp_label=label)))
            self.assertEqual(card._gpu_lbl.get_label(),
                              _markup(DARK, "gpu_temp", f"● {name} 194 °F"))

    def test_gpu_none_legend_shows_emdash_and_gap(self):
        card = TemperatureCard(DARK)
        card.update(_snapshot(g=None))
        self.assertEqual(card._gpu_lbl.get_label(),
                          _markup(DARK, "gpu_temp", "● GPU " + EMDASH))
        self.assertEqual(card._graph._series[1][1], [None])

    def test_unit_switch_converts_series_and_range(self):
        card = TemperatureCard(DARK)
        card.update(_snapshot(g=_gpu(temp_c=90.0)))
        with patch.object(fmt, "CELSIUS", True):
            card.update(_snapshot(c=_cpu(temp_c=40.0), g=_gpu(temp_c=80.0)))
        self.assertEqual(card._graph._unit, "°C")
        self.assertEqual(card._graph._y_min, 30.0)
        self.assertEqual(card._graph._y_max, 90.0)
        self.assertEqual(card._graph._series[0], [DARK.cpu_temp,
                                                   [45.0, 40.0]])
        self.assertEqual(card._graph._series[1], [DARK.gpu_temp,
                                                   [90.0, 80.0]])
        self.assertEqual(card._cpu_lbl.get_label(),
                          _markup(DARK, "cpu_temp", "● CPU 40 °C"))
        self.assertEqual(card._gpu_lbl.get_label(),
                          _markup(DARK, "gpu_temp", "● GPU 80 °C"))


class TestSetPalette(unittest.TestCase):
    """set_palette swaps the palette on the card and its gauge/bar/spark."""

    def test_card_base_swaps_gauge_palette(self):
        card = CpuCard(DARK)
        card.set_palette(LIGHT)
        self.assertIs(card._pal, LIGHT)
        self.assertIs(card._gauge._pal, LIGHT)

    def test_memory_like_swaps_gauge_and_bar_palette(self):
        for cls in (MemoryCard, GpuMemoryCard):
            card = cls(DARK)
            card.set_palette(LIGHT)
            self.assertIs(card._gauge._pal, LIGHT)
            self.assertIs(card._bar._pal, LIGHT)

    def test_temperature_recolours_graph_and_legend(self):
        light2 = replace(LIGHT, cpu_temp=(1.0, 0.2, 0.0),
                         gpu_temp=(0.0, 0.6, 0.4))
        card = TemperatureCard(DARK)
        card.set_palette(light2)
        self.assertIs(card._graph._pal, light2)
        self.assertEqual([entry[0] for entry in card._graph._series],
                          [light2.cpu_temp, light2.gpu_temp])
        self.assertEqual(card._cpu_lbl.get_label(),
                          _markup(light2, "cpu_temp", "● CPU " + EMDASH))
        self.assertEqual(card._gpu_lbl.get_label(),
                          _markup(light2, "gpu_temp", "● GPU " + EMDASH))

    def test_disk_re_renders_rates_after_update(self):
        light2 = replace(LIGHT, disk_read=(1.0, 0.0, 0.0),
                         disk_write=(0.0, 1.0, 0.0),
                         memory_start=(0.0, 0.0, 1.0))
        card = DiskCard(DARK)
        card.update(_snapshot(g=None))
        card.set_palette(light2)
        self.assertIs(card._bar._pal, light2)
        self.assertIs(card._spark._pal, light2)
        self.assertEqual([entry[0] for entry in card._spark._series],
                          [light2.disk_read, light2.disk_write])
        self.assertEqual(card._read_lbl.get_label(),
                          _markup(light2, "disk_read", "Read 2 KB/s"))
        self.assertEqual(card._write_lbl.get_label(),
                          _markup(light2, "disk_write", "Write 0 B/s"))

    def test_disk_no_re_render_before_first_update(self):
        card = DiskCard(DARK)
        card.set_palette(LIGHT)
        self.assertEqual(card._read_lbl.get_label(), "")
        self.assertEqual(card._write_lbl.get_label(), "")

    def test_network_re_renders_rates_after_update(self):
        light2 = replace(LIGHT, net_download=(0.0, 0.0, 1.0),
                         net_upload=(1.0, 1.0, 0.0))
        card = NetworkCard(DARK)
        card.update(_snapshot(g=None))
        card.set_palette(light2)
        self.assertIs(card._spark._pal, light2)
        self.assertEqual([entry[0] for entry in card._spark._series],
                          [light2.net_download, light2.net_upload])
        self.assertEqual(card._dl_lbl.get_label(),
                          _markup(light2, "net_download", "Download 1 KB/s"))
        self.assertEqual(card._ul_lbl.get_label(),
                          _markup(light2, "net_upload", "Upload 0 B/s"))

    def test_network_no_re_render_before_first_update(self):
        card = NetworkCard(DARK)
        card.set_palette(LIGHT)
        self.assertEqual(card._dl_lbl.get_label(), "")
        self.assertEqual(card._ul_lbl.get_label(), "")


class TestDiskCardRender(unittest.TestCase):
    """DiskCard._render: dot markup, storage fraction and percent label."""

    def test_storage_bar_and_rate_labels(self):
        card = DiskCard(DARK)
        card.update(_snapshot(g=None))
        self.assertEqual(card._read_lbl.get_label(),
                          _markup(DARK, "disk_read", "Read 2 KB/s"))
        self.assertEqual(card._write_lbl.get_label(),
                          _markup(DARK, "disk_write", "Write 0 B/s"))
        self.assertEqual(card._bar._fraction, 0.5)
        self.assertEqual(card._bar._colour, DARK.memory_start)
        self.assertEqual(card._storage_lbl.get_text(),
                          "Storage 250.0 / 500 GB")
        self.assertEqual(card._pct_lbl.get_text(), "50%")

    def test_total_unknown_zeroes_bar_and_blanks_percent(self):
        card = DiskCard(DARK)
        card.update(_snapshot(g=None, d=_disk(used=None, total=0)))
        self.assertEqual(card._bar._fraction, 0.0)
        self.assertEqual(card._storage_lbl.get_text(), "Storage " + EMDASH)
        self.assertEqual(card._pct_lbl.get_text(), "")


class TestNetworkCardRender(unittest.TestCase):
    """NetworkCard._render: dot-coloured Download/Upload rates."""

    def test_rate_labels(self):
        card = NetworkCard(DARK)
        card.update(_snapshot(g=None))
        self.assertEqual(card._dl_lbl.get_label(),
                          _markup(DARK, "net_download", "Download 1 KB/s"))
        self.assertEqual(card._ul_lbl.get_label(),
                          _markup(DARK, "net_upload", "Upload 0 B/s"))


class TestFit(unittest.TestCase):
    """_fit() re-shows every cell label and returns False (dequeues)."""

    def test_card_base_fit(self):
        card = CpuCard(DARK)
        card._sa_pending = True
        self.assertIs(card._fit(), False)
        self.assertFalse(card._sa_pending)
        for cell in (card._title_lbl, card._model_lbl,
                     card._line1, card._line2):
            self.assertTrue(cell.get_visible())

    def test_memory_like_fit(self):
        card = MemoryCard(DARK)
        card._sa_pending = True
        self.assertIs(card._fit(), False)
        self.assertFalse(card._sa_pending)
        for cell in (card._title_lbl, card._big_lbl, card._legend):
            self.assertTrue(cell.get_visible())

    def test_one_queue_per_card(self):
        card = CpuCard(DARK)
        with patch("spaced_monitor.cards.GLib") as glib:
            card._on_size_allocate(card, SimpleNamespace(width=200,
                                                          height=120))
            self.assertTrue(card._sa_pending)
            card._on_size_allocate(card, SimpleNamespace(width=200,
                                                          height=120))
            glib.idle_add.assert_called_once()
            card._sa_pending = False
            card._on_size_allocate(card, SimpleNamespace(width=300,
                                                          height=120))
            self.assertEqual(glib.idle_add.call_count, 2)


if __name__ == "__main__":
    unittest.main()
