# SPDX-FileCopyrightText: Copyright (c) 2026 Adafruit Industries
# SPDX-License-Identifier: BSD-3-Clause
"""Stop a running CH32, look at it, then let it run on. Nothing is changed."""
import board

import swio_ch32

target = swio_ch32.CH32(swio=board.A3, reset=board.A0)
try:
    target.connect(reset=False)
    print("Chip  %s" % target.identify()[1])
    print("PC    0x%08x" % target.read_core(swio_ch32.PC))
    print("Flash", target.read_memory(0x08000000, 16))
    print("SRAM ", target.read_memory(0x20000000, 16))
    target.resume()
finally:
    target.deinit()
