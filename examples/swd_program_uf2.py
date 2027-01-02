# SPDX-FileCopyrightText: Copyright (c) 2026 Adafruit Industries
# SPDX-License-Identifier: BSD-3-Clause
"""Write firmware.uf2 from the CIRCUITPY drive to a SAMD51."""
import board

import swd_samd51

target = swd_samd51.SAMD51(swdio=board.A3, swclk=board.A2, reset=board.A0)
try:
    target.connect()
    chip_id, name = target.identify()
    print("Found %s, ID 0x%08x" % (name, chip_id))
    target.flash_uf2("/firmware.uf2",
                     lambda done, total: print("%d%%" % (100 * done // total), end="\r"))
    print("Written and checked")
finally:
    target.release()  # resets the target, which starts its firmware
    target.deinit()
