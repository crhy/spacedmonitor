"""The window must identify as org.spacedlinux.Monitor so docks match it to the launcher
(rhY's Cairo-Dock showed a second, icon-less "?" entry: class "spaced-monitor", no icon)."""
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / "spaced_monitor" / "app.py").read_text(encoding="utf-8")
DESKTOP = (Path(__file__).resolve().parents[1] / "packaging" / "org.spacedlinux.Monitor.desktop").read_text(encoding="utf-8")


def test_program_name_class_and_icon_match_the_desktop_file():
    assert 'APP_ID = "org.spacedlinux.Monitor"' in SOURCE
    assert "GLib.set_prgname(APP_ID)" in SOURCE
    assert "Gdk.set_program_class(APP_ID)" in SOURCE
    assert "Gtk.Window.set_default_icon_name(APP_ID)" in SOURCE
    # both are set before GTK is initialised, or WM_CLASS keeps the script name
    assert SOURCE.index("Gdk.set_program_class(APP_ID)") < SOURCE.index("Gtk.init_check()")
    assert "StartupWMClass=org.spacedlinux.Monitor" in DESKTOP
