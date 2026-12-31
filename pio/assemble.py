# SPDX-FileCopyrightText: Copyright (c) 2026 Adafruit Industries
# SPDX-License-Identifier: BSD-3-Clause
"""Print the numbers for a PIO program. Needs adafruit-circuitpython-pioasm."""
import sys

import adafruit_pioasm

program = adafruit_pioasm.Program(open(sys.argv[1]).read())
print(len(program.assembled), "instructions", program.pio_kwargs)
for start in range(0, len(program.assembled), 10):
    print("    " + " ".join("0x%04X," % word for word in program.assembled[start:start + 10]))
