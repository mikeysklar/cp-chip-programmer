# SPDX-FileCopyrightText: Copyright (c) 2026 Adafruit Industries
# SPDX-License-Identifier: BSD-3-Clause
"""Restart an ARM Cortex-M chip, stop it, look at it, then let it run on.

Nothing is written to the chip's flash.
"""
import board

import swd_arm

target = swd_arm.CortexM(swdio=board.A3, swclk=board.A2, reset=board.A0)
# An RP2040 needs its core picked by adding targetsel=0x01002927 above.
try:
    # Firmware can switch the debug pins off, so start with a reset.
    print("Debug port 0x%08x" % target.connect(reset=True))
    cpuid, name = target.identify()
    print("CPU        0x%08x %s" % (cpuid, name))
    target.halt()
    print("PC         0x%08x" % target.read_core(swd_arm.PC))
    print("SP         0x%08x" % target.read_core(swd_arm.SP))
    print("Address 0 ", target.read_memory(0x00000000, 16))
    target.resume()
finally:
    target.deinit()
