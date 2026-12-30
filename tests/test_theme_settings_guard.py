# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Offline guards for the never-tested colour and settings primitives in
spaced_monitor/theme.py: _hex, _css_colour, _settings_path, _gtk_preference
and _theme_from_environment, plus the resolve_theme('system') fallback that
uses _theme_from_environment when the gtk object has no GTK methods.

theme.py imports only stdlib at top level (configparser, json, os, tempfile,
dataclasses, pathlib); `import gi` happens only inside apply_css(), so these
run with no GTK. No test before this referenced the five helpers (a
word-boundary grep over tests/ showed zero refs). The Palette fields, css(),
resolve_theme('dark'/'light'/gtk-mock) and load_settings/save_settings are
already pinned by tests/test_theme.py and are not re-tested here.
"""

import configparser
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from unittest.mock import MagicMock

from spaced_monitor import theme


BUILD = Path(__file__).resolve().parent.parent / "build"


def tmp_home() -> Path:
    """A private tempdir under the repo's build/ tree."""
    return Path(tempfile.mkdtemp(dir=str(BUILD)))


class TestHexAndCssColour(unittest.TestCase):
    """_hex and _css_colour are exact inverse pairs with pinned quirks."""

    def test_hex_leading_hash_form(self):
        self.assertEqual(
            theme._hex("#0b1220"), (0x0B / 255, 0x12 / 255, 0x20 / 255))

    def test_hex_bare_form_same_as_hash_form(self):
        self.assertEqual(theme._hex("0b1220"), theme._hex("#0b1220"))

    def test_hex_upper_case_works(self):
        self.assertEqual(
            theme._hex("#ABCDEF"), (0xAB / 255, 0xCD / 255, 0xEF / 255))

    def test_hex_lstrip_strips_all_leading_hashes(self):
        # quirk: lstrip("#") strips EVERY leading '#', not just one...
        self.assertEqual(theme._hex("##0b1220"), theme._hex("#0b1220"))
        self.assertEqual(theme._hex("###0b1220"), theme._hex("#0b1220"))
        # ...so a '#' is only allowed as the first char; anywhere else it
        # reaches int(..., 16) and raises.
        with self.assertRaises(ValueError):
            theme._hex("#0b#1220")

    def test_css_colour_boundaries(self):
        self.assertEqual(theme._css_colour((0.0, 0.0, 0.0)), "#000000")
        self.assertEqual(theme._css_colour((1.0, 1.0, 1.0)), "#ffffff")

    def test_css_colour_truncates_never_raises(self):
        # int(0.999 * 255) == 254 (truncation, not rounding); no raise.
        self.assertEqual(theme._css_colour((0.999, 0.0, 1.0)), "#fe00ff")

    def test_css_colour_output_is_lower_case(self):
        out = theme._css_colour((0xAB / 255, 0xCD / 255, 0xEF / 255))
        self.assertEqual(out, "#abcdef")
        self.assertNotIn("ABCDEF", out)

    def test_round_trip_inverse_pair(self):
        self.assertEqual(theme._css_colour(theme._hex("#0b1220")), "#0b1220")
        for hex_code in ("#eef2f8", "#ffffff", "#ef4444", "#000000"):
            self.assertEqual(theme._css_colour(theme._hex(hex_code)), hex_code)


class TestSettingsPath(unittest.TestCase):
    """_settings_path: explicit passthrough, XDG join, ~/.config fallback."""

    def setUp(self):
        self.home = tmp_home()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.home, ignore_errors=True)

    def test_explicit_path_returned_unchanged(self):
        for given in ("/some/dir/settings.json", "rel.json"):
            self.assertEqual(theme._settings_path(given), Path(given))

    def test_xdg_config_home_is_joined(self):
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.home)},
                        clear=True):
            self.assertEqual(
                theme._settings_path(None),
                self.home / "spaced-monitor" / "settings.json")

    def test_unset_xdg_falls_back_to_dot_config(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                theme._settings_path(None),
                Path(os.path.expanduser("~/.config"))
                / "spaced-monitor" / "settings.json")


class TestGtkPreference(unittest.TestCase):
    """_gtk_preference: mock object, bare object, None theme name."""

    def test_full_mock_object(self):
        gs = MagicMock()
        gs.get_gtk_application_prefer_dark_theme.return_value = True
        gs.get_gtk_theme_name.return_value = "Adwaita-dark"
        self.assertEqual(theme._gtk_preference(gs), (True, "Adwaita-dark"))

    def test_bare_object_without_gtk_methods(self):
        self.assertEqual(theme._gtk_preference(SimpleNamespace()), (None, ""))

    def test_none_theme_name_pins_to_empty_string(self):
        gs = MagicMock()
        gs.get_gtk_application_prefer_dark_theme.return_value = False
        gs.get_gtk_theme_name.return_value = None
        self.assertEqual(theme._gtk_preference(gs), (False, ""))

    def test_prefer_is_booleanized(self):
        gs = MagicMock()
        gs.get_gtk_application_prefer_dark_theme.return_value = "yes"
        gs.get_gtk_theme_name.return_value = "Adwaita"
        self.assertEqual(theme._gtk_preference(gs), (True, "Adwaita"))


class TestThemeFromEnvironment(unittest.TestCase):
    """_theme_from_environment: GTK_THEME, gtk.ini prefer-dark, errors."""

    def setUp(self):
        self.home = tmp_home()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.home, ignore_errors=True)

    def _write_ini(self, body: str) -> None:
        d = self.home / "gtk-3.0"
        d.mkdir(parents=True, exist_ok=True)
        (d / "gtk.ini").write_text(body, encoding="utf-8")

    def test_gtk_theme_dark_hit_wins_without_any_ini(self):
        with mock.patch.dict(os.environ, {"GTK_THEME": "Adwaita:dark",
                                     "XDG_CONFIG_HOME": str(self.home)},
                        clear=True):
            self.assertEqual(theme._theme_from_environment(), "dark")

    def test_ini_prefer_dark_true(self):
        self._write_ini("[GTK]\ngtk-application-prefer-dark-theme = true\n")
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.home)},
                        clear=True):
            self.assertEqual(theme._theme_from_environment(), "dark")

    def test_ini_prefer_dark_false(self):
        self._write_ini("[GTK]\ngtk-application-prefer-dark-theme = false\n")
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.home)},
                        clear=True):
            self.assertEqual(theme._theme_from_environment(), "light")

    def test_ini_without_the_key_falls_back_false(self):
        self._write_ini("[GTK]\ngtk-theme-name = Adwaita\n")
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.home)},
                        clear=True):
            self.assertEqual(theme._theme_from_environment(), "light")

    def test_missing_ini_is_light(self):
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.home)},
                        clear=True):
            self.assertEqual(theme._theme_from_environment(), "light")

    def test_malformed_ini_is_swallowed(self):
        self._write_ini("this is not an ini file {{{\n")
        self.assertTrue((self.home / "gtk-3.0" / "gtk.ini").is_file())
        # sanity: the same content really does raise a configparser.Error
        with self.assertRaises(configparser.Error):
            configparser.ConfigParser().read_string("this is not ini {{{")
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.home)},
                        clear=True):
            self.assertEqual(theme._theme_from_environment(), "light")

    def test_unparseable_bool_value_is_swallowed(self):
        self._write_ini("[GTK]\ngtk-application-prefer-dark-theme = maybe\n")
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.home)},
                        clear=True):
            self.assertEqual(theme._theme_from_environment(), "light")


class TestResolveThemeSystemFallback(unittest.TestCase):
    """resolve_theme('system') falls through to the environment when the
    gtk object has no GTK methods (_gtk_preference yields (None, ''))."""

    def setUp(self):
        self.home = tmp_home()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.home, ignore_errors=True)

    def test_bare_object_with_gtk_theme_dark(self):
        with mock.patch.dict(os.environ, {"GTK_THEME": "Adwaita:dark",
                                     "XDG_CONFIG_HOME": str(self.home)},
                        clear=True):
            self.assertEqual(
                theme.resolve_theme("system", SimpleNamespace()), "dark")

    def test_bare_object_no_gtk_theme_no_ini_is_light(self):
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.home)},
                        clear=True):
            self.assertEqual(
                theme.resolve_theme("system", SimpleNamespace()), "light")


if __name__ == "__main__":
    unittest.main()
