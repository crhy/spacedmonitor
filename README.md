# Spaced Monitor

The system monitor for Spaced Linux: CPU, GPU, memory, temperatures, disks, network and
the programs using them, in one window that is easy to read at a glance. Rich colours on
the gauges, clear temperature graphs, dark and light themes.

Current version: **0.1.9**. Published packages are on the
[releases page](https://github.com/crhy/spacedmonitor/releases).
This version adds an About dialog with the installed version, makes card focus and
restore consistently use a double-click, and fits three compact cards across the
Hardware page at the default window size.
Further work is tracked in [crhy/spaced#385](https://github.com/crhy/spaced/issues/385).

![Overview mockup](docs/mockup-overview.png)

## What you get

- **Overview**: CPU, GPU, memory and GPU-memory gauges; a five-minute Fahrenheit CPU/GPU temperature
  graph; disk and network activity; "What is using your computer?" with per-program CPU,
  RAM, GPU and disk use, and a button to end a program; fans, CPU/GPU power and uptime.
- **Processes**: the full process list, searchable and sortable. Red X buttons
  identify essential protected processes; ordinary processes use an orange X.
- **Hardware**: per-core, per-sensor and per-device detail.
- **Focus**: double-click any card to make it fill the window; double-click again to restore.

Native Debian package (Python, GTK 3), published on each GitHub release; the Spaced Linux
APT repository also distributes the package. No systemd. rhY License 1.0
(LicenseRef-rhY-1.0 OR GPL-3.0-or-later).

## Install

Download the prebuilt package from the latest release, then install it with apt:

```sh
curl -LO https://github.com/crhy/spacedmonitor/releases/download/v0.1.9/spaced-monitor_0.1.9_all.deb
sudo apt install ./spaced-monitor_0.1.9_all.deb
```

Or build it yourself (see Build below) and install that:

```sh
sudo apt install ./build/spaced-monitor_*.deb
```

## Run

```sh
spaced-monitor
```

The launcher finds the package whether it is installed (`/usr/lib/spaced-monitor`)
or run from a checkout. `spaced-monitor --version` prints the version and exits.

## Build

```sh
bash scripts/build-deb.sh
```

Produces `build/spaced-monitor_<version>_all.deb` with `dpkg-deb` (no debhelper, no
systemd). The version comes from `spaced_monitor/__init__.py`.

## Test

```sh
bash scripts/check.sh          # the gate: compile, unit tests, UI smoke, no systemd
bash scripts/test-deb.sh       # the package: layout, deps, headless run (sudo adds dpkg -i)
```

Unit tests live in `tests/test_*.py` and run headless; `tests/ui_smoke.py` renders
every page under `xvfb-run` and writes screenshots to `build/screenshots/`.
