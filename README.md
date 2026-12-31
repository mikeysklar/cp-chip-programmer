# CircuitPython chip programmer

Turn a QT Py RP2040 running CircuitPython into a programmer and debugger for other boards. Drop one file on its `CIRCUITPY` drive and go: no PC tools, no compiling, no separate debugger.

![Breakout board wired to a Metro CH32V407](images/breakout-with-metro.jpg)

*The photo shows a QT Py CH32V203. The same board works with a QT Py RP2040.*

| Protocol | File | Chips | What works |
|---|---|---|---|
| SWIO, WCH's one-wire debug | `swio_ch32.py` | CH32V407. CH32V467 should work but is untested | Read, write, halt, registers, program flash |
| SWD, ARM's two-wire debug | `swd_arm.py` | ARM Cortex-M | New: signals checked, not tried on a chip yet. No flash programming |

The RP2040's PIO makes the signals, so the timing stays exact while Python does the rest.

## Wiring

| QT Py RP2040 | 10-pin debug connector | Used by |
|---|---|---|
| A3 | pin 2, SWIO or SWDIO | both |
| A2 | pin 4, SWCLK | SWD |
| A0 | pin 10, reset | both |
| GND | pin 3, 5 or 9 | both |

Power each board from its own USB cable and leave 3.3 V unconnected. Disconnect any other debugger first.

## Program a CH32V407

1. Install CircuitPython 11 on the QT Py RP2040.
2. Copy `swio_ch32.py` to the `lib` folder on its `CIRCUITPY` drive.
3. Copy your `.uf2` to the drive as `firmware.uf2`.
4. Copy `examples/swio_program_uf2.py` to the drive as `code.py`.

It starts right away and shows its progress on the serial console. It runs again each time the QT Py restarts.

Use a `.uf2` made for the bootloader already on your board. Only the addresses in the file are written.

## Use it from your own code

Each protocol has a "halt and look" example that doesn't write any flash. It's the best way to check your wiring.

```python
import board
import swio_ch32

target = swio_ch32.CH32(swio=board.A3, reset=board.A0)
target.connect(reset=False)               # halt the chip where it is
print(target.identify())                  # chip ID and name
print(target.read_memory(0x08000000, 16))
target.resume()                           # carry on
```

| Method | What it does |
|---|---|
| `connect()`, `halt()`, `resume()` | Stop and start the chip |
| `reset()`, `release()` | Reset it, or reset it and let its firmware start |
| `identify()` | Chip ID and name |
| `read_memory()`, `read_word()`, `write_word()` | Memory and peripheral registers |
| `read_core()`, `write_core()` | Core registers, including the program counter |
| `flash()`, `flash_uf2()` | Erase, write and check flash |

## Tested

QT Py RP2040 with CircuitPython 11.0.1, connected to a Metro CH32V407:

| Test | Result |
|---|---|
| Program CircuitPython (742 KB), check it, boot it | 7 of 7, 66 seconds each |
| Read all 992 KB of flash twice | Both copies match, 31 seconds each |
| Halt, read memory, resume | 20 of 20, CircuitPython on the Metro kept running |

## Not supported

- Other CH32 chips. Some use a different two-wire debug connection
- Programming flash over SWD, which needs code for each chip family
- JTAG
- Clearing read protection or changing option bytes
- OpenOCD, GDB or other PC debugging tools

## Hardware

[`hardware`](hardware) has the KiCad and milling files for the breakout in the photo, which connects a QT Py to a 2x5 debug cable. They come from [Adafruit_CAD_Designs](https://github.com/adafruit/Adafruit_CAD_Designs/tree/main/5996%20QT%20Py%20CH32V203/SWD%20DAP%20Breakout), which also has the parts list.

## Credits

The CH32 support is ported from [Adafruit_DAP](https://github.com/adafruit/Adafruit_DAP) (BSD-3-Clause). Its SWIO timing comes from Open Embedded Probe (MIT). The hardware files are MIT. See [`LICENSES`](LICENSES).

Written and tested with help from Claude Code.
