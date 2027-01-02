# CircuitPython chip programmer

Turn a QT Py RP2040 running CircuitPython into a programmer and debugger for other boards. Drop a few files on its `CIRCUITPY` drive and go: no PC tools, no compiling, no separate debugger.

![Breakout board wired to a Metro CH32V407](images/breakout-with-metro.jpg)

*The photo shows a QT Py CH32V203. The same board works with a QT Py RP2040.*

| Protocol | File | Chips | What works |
|---|---|---|---|
| SWIO, WCH's one-wire debug | `swio_ch32.py` | CH32V407. CH32V467 should work but is untested | Read, write, halt, registers, program flash |
| SWD, ARM's two-wire debug | `swd_arm.py` | ARM Cortex-M | Read, write RAM, halt, registers, reset. Tested on a SAMD51 |
| SWD | `swd_samd51.py` and `swd_arm.py` | SAMD51. SAME51, SAME53 and SAME54 should work but are untested | Program flash, plus everything above |

The RP2040's PIO makes the signals, so the timing stays exact while Python does the rest.

## Wiring

| QT Py RP2040 | 10-pin debug connector | Used by |
|---|---|---|
| A3 | pin 2, SWIO or SWDIO | both |
| A2 | pin 4, SWCLK | SWD |
| A0 | pin 10, reset | both |
| GND | pin 3, 5 or 9 | both |

Power each board from its own USB cable and leave 3.3 V unconnected. Disconnect any other debugger first.

## Program a chip

This is for a CH32V407 or a SAMD51. The sketch finds out which one is connected.

So far this sketch has only been tested on a SAMD51. For a CH32V407, `examples/swio_program_uf2.py` is the tested one.

1. Install CircuitPython 11 on the QT Py RP2040.
2. Copy these four files to the `lib` folder on its `CIRCUITPY` drive: `chip_programmer.py`, `swio_ch32.py`, `swd_arm.py` and `swd_samd51.py`.
3. Connect A3, A2, A0 and GND.
4. Copy the `.uf2` for your target board to the drive as `firmware.uf2`.
5. Copy `examples/program_uf2.py` to the drive as `code.py`.

It starts right away and shows its progress on the serial console. It runs again each time the QT Py restarts.

Use a `.uf2` made for your board and the bootloader already on it. A CH32V4 file won't be written to a SAMD51, or the other way around, but the sketch can't tell two boards with the same chip apart.

## Use one protocol

To save space, or to look at a chip without programming it, copy only what you need:

| Your chip | Copy to `lib` | Copy to the drive as `code.py` | What it does |
|---|---|---|---|
| CH32V407 | `swio_ch32.py` | `examples/swio_program_uf2.py` | Programs a `.uf2` file |
| CH32V407 | `swio_ch32.py` | `examples/swio_halt_and_look.py` | Reads the chip, writes no flash |
| SAMD51 | `swd_arm.py` and `swd_samd51.py` | `examples/swd_program_uf2.py` | Programs a `.uf2` file |
| ARM Cortex-M | `swd_arm.py` | `examples/swd_halt_and_look.py` | Reads the chip, writes no flash |

### WCH chips (SWIO)

1. Connect A3, A0 and GND.
2. Run `swio_halt_and_look.py` to check your wiring. It prints the chip's name.
3. To program the chip, copy your `.uf2` to the drive as `firmware.uf2` and switch to `swio_program_uf2.py`.

Use a `.uf2` made for the bootloader already on your board. Only the addresses in the file are written.

### ARM chips (SWD)

1. Connect A3, A2, A0 and GND.
2. Run `swd_halt_and_look.py`. It restarts the chip, then prints its core, program counter and first bytes of memory.
3. To program a SAMD51, copy its `.uf2` to the drive as `firmware.uf2` and switch to `swd_program_uf2.py`.

- On an RP2040, add `targetsel=0x01002927` where the example creates `CortexM`. This is untested. The RP2350 is not supported.
- Two resets close together can start the board's UF2 bootloader, like a double-tap of its button. Reset it once more to get back.

## Use it from your own code

For a WCH chip:

```python
import board
import swio_ch32

target = swio_ch32.CH32(swio=board.A3, reset=board.A0)
target.connect(reset=False)               # halt the chip where it is
print(target.identify())                  # chip ID and name
print(target.read_memory(0x08000000, 16))
target.resume()                           # carry on
```

For an ARM chip:

```python
import board
import swd_arm

target = swd_arm.CortexM(swdio=board.A3, swclk=board.A2, reset=board.A0)
target.connect(reset=True)                # restart the chip and connect
print(target.identify())                  # CPU ID and core name
target.halt()
print(target.read_memory(0x00000000, 16))
target.resume()                           # carry on
```

| Method | What it does |
|---|---|
| `connect()`, `halt()`, `resume()` | Stop and start the chip |
| `reset()` | Reset it |
| `release()` | CH32 and SAMD51 only: reset it and let its firmware start |
| `reset_and_halt()` | SWD only: reset it and stop at its first instruction |
| `identify()` | Chip ID and name |
| `read_memory()`, `read_word()`, `write_word()` | Memory and peripheral registers |
| `write_memory()` | SWD only: write a block of RAM |
| `read_core()`, `write_core()` | Core registers, including the program counter |
| `flash()`, `flash_uf2()` | CH32 and SAMD51 only: erase, write and check flash |

## Tested

QT Py RP2040 with CircuitPython 11.0.1, connected to a Metro CH32V407:

| Test | Result |
|---|---|
| Program CircuitPython (742 KB), check it, boot it | 7 of 7, 66 seconds each |
| Read all 992 KB of flash twice | Both copies match, 31 seconds each |
| Halt, read memory, resume | 20 of 20, CircuitPython on the Metro kept running |

The same QT Py connected to a Metro M4 Express (SAMD51) over SWD:

| Test | Result |
|---|---|
| Reset, connect, identify at 100 kHz, 500 kHz and 2 MHz | 20 of 20 at each speed |
| Read 468 KB of flash | Matches the CircuitPython file on it, 18 seconds |
| Write 1 KB of RAM and read it back | 50 of 50 |
| Halt, then resume | 30 of 30 |
| Reset and halt, then resume | 50 of 50 |
| Program CircuitPython (472 KB), check it, boot it | 6 of 6, 15 seconds each |

## Not supported

- Other CH32 chips. Some use a different two-wire debug connection
- Programming flash over SWD on chips other than the SAMD51 family. Each family needs its own code
- JTAG
- Clearing read protection or changing option bytes
- OpenOCD, GDB or other PC debugging tools

## Hardware

[`hardware`](hardware) has the KiCad and milling files for the breakout in the photo, which connects a QT Py to a 2x5 debug cable. They come from [Adafruit_CAD_Designs](https://github.com/adafruit/Adafruit_CAD_Designs/tree/main/5996%20QT%20Py%20CH32V203/SWD%20DAP%20Breakout), which also has the parts list.

## Credits

The CH32 support is ported from [Adafruit_DAP](https://github.com/adafruit/Adafruit_DAP) (BSD-3-Clause). Its SWIO timing comes from Open Embedded Probe (MIT). The hardware files are MIT. See [`LICENSES`](LICENSES).

Written and tested with help from Claude Code.
