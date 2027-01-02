# SPDX-FileCopyrightText: Copyright (c) 2026 Adafruit Industries
# SPDX-License-Identifier: BSD-3-Clause
"""Find the chip on the debug cable and write firmware.uf2 to it."""
import board

import chip_programmer

target = chip_programmer.find(data=board.A3, clock=board.A2, reset=board.A0)
try:
    chip_id, name = target.identify()
    print("Found %s, ID 0x%08x" % (name, chip_id))
    chip_programmer.flash_uf2(
        target, "/firmware.uf2",
        lambda done, total: print("%d%%" % (100 * done // total), end="\r"))
    print("Written and checked")
finally:
    target.release()  # resets the target, which starts its firmware
    target.deinit()
