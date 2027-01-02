# SPDX-License-Identifier: GPL-3.0-or-later
"""Let a laptop's NVIDIA card sleep while Spaced Monitor is open.

An open NVML connection keeps the card powered, which costs a laptop several
watts. Where the kernel may switch the card off, an idle card is released after
one reading and left alone long enough to fall asleep. While it sleeps it is
only looked at through sysfs, which does not wake it.
"""
from __future__ import annotations

import glob
import os
import time
from dataclasses import replace
from typing import Callable, Optional

from spaced_monitor import nvml

# A card that is still awake after this long is in use by another program: read it again.
REST_S = 30.0


def _read(path: str) -> str:
    try:
        with open(path, encoding="ascii", errors="replace") as fh:
            return fh.read().strip()
    except OSError:
        return ""


class NvidiaRest:
    """Decide when the NVIDIA cards may be asked for readings."""

    def __init__(self, root: str = "/sys/bus/pci/devices",
                 clock: Callable[[], float] = time.monotonic,
                 release: Callable[[], None] = nvml.release) -> None:
        self._clock = clock
        self._release = release
        self._power = [os.path.join(dev, "power") for dev in sorted(glob.glob(os.path.join(root, "*")))
                       if _read(os.path.join(dev, "vendor")) == "0x10de"
                       and _read(os.path.join(dev, "class")).startswith("0x03")]
        self._last: list = []
        self._rest_until: Optional[float] = None

    def _may_sleep(self) -> bool:
        """True when the kernel may switch off every NVIDIA card (usual on laptops)."""
        return bool(self._power) and all(_read(os.path.join(p, "control")) == "auto" for p in self._power)

    def _asleep(self) -> bool:
        return all(_read(os.path.join(p, "runtime_status")) == "suspended" for p in self._power)

    def may_ask(self) -> bool:
        """False while a question to the driver would wake the card or keep it awake."""
        if not self._last or not self._may_sleep():
            return True
        if self._asleep():
            self._rest_until = None     # once it wakes, something uses it: read at once
            return False
        return self._rest_until is None or self._clock() >= self._rest_until

    def gpus(self, read: Callable[[], list]) -> list:
        """The NVIDIA cards from *read*, or what is known of them while they rest."""
        if not self.may_ask():
            if self._rest_until is None:
                return [replace(g, percent=None, temp_c=None, power_w=None, mem_used=None,
                                memory_processes=None, asleep=True) for g in self._last]
            return list(self._last)
        self._last = read()
        self._rest_until = None
        if self._last and self._may_sleep() and not any(g.percent for g in self._last):
            self._release()
            self._rest_until = self._clock() + REST_S
        return list(self._last)


# The hardware cards and the app list must agree on when the card rests.
shared = NvidiaRest()
