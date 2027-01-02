# SPDX-FileCopyrightText: Copyright (c) 2026 Adafruit Industries
# SPDX-License-Identifier: BSD-3-Clause
"""Find out which chip is on the debug cable, and program it.

Needs swio_ch32.py, swd_arm.py and swd_samd51.py next to it.
"""
from array import array

import swd_arm
import swd_samd51
import swio_ch32

_CH32V4_FAMILY = 0xF4B47471
_SAMD51_FAMILY = 0x55114460


class ChipError(Exception):
    """No chip that can be programmed, or a file made for a different one."""


def find(data, clock, reset):
    """Return the connected target, stopped and ready to program.

    ``data`` is the SWIO or SWDIO pin and ``clock`` is the SWCLK pin. The
    result is a `swio_ch32.CH32` or a `swd_samd51.SAMD51`. Call its `release`
    and `deinit` when you are done.
    """
    # SWIO goes first, without a reset: an ARM chip ignores it, because the
    # clock never moves.
    target = swio_ch32.CH32(swio=data, reset=reset)
    if _try_swio(target, False):
        return target
    target.deinit()

    target = swd_samd51.SAMD51(swdio=data, swclk=clock, reset=reset)
    answered = False
    try:
        target.connect()
        answered = True
        if target.identify()[1]:
            return target
    except swd_arm.SWDError:
        pass
    target.release()
    target.deinit()
    if not answered:
        answered = _is_arm(data, clock, reset)
    if answered:
        raise ChipError("found an ARM chip, but can only program a SAMD51")

    # Firmware can turn SWIO off, so try once more from a reset.
    target = swio_ch32.CH32(swio=data, reset=reset)
    if _try_swio(target, True):
        return target
    target.deinit()
    raise ChipError("no chip answered, check the wiring and the target's power")


def _try_swio(target, reset):
    try:
        target.connect(reset=reset)
        if not reset:
            target.connect()
    except swio_ch32.SWIOError:
        return False
    if target.identify()[1] is None:
        target.release()
        target.deinit()
        raise ChipError("found a CH32, but not one this can program")
    return True


def _is_arm(data, clock, reset):
    target = swd_arm.CortexM(swdio=data, swclk=clock, reset=reset)
    try:
        target.connect(reset=True)
        return True
    except swd_arm.SWDError:
        return False
    finally:
        target.deinit()


def flash_uf2(target, path, progress=None):
    """Write a ``.uf2`` file, if it is for this chip, and check it."""
    with open(path, "rb") as file:
        header = array("I", file.read(32))
    if len(header) != 8 or header[0] != 0x0A324655:
        raise ChipError("%s is not a UF2 file" % path)
    family = header[7] if header[2] & 0x2000 else None
    if isinstance(target, swio_ch32.CH32):
        matches = family == _CH32V4_FAMILY
    else:
        # CircuitPython's SAMD51 files don't say which chip they are for.
        matches = family in (None, _SAMD51_FAMILY)
    if not matches:
        raise ChipError("%s is for a different chip" % path)
    target.flash_uf2(path, progress)
