# SPDX-FileCopyrightText: Copyright (c) 2026 Adafruit Industries
# SPDX-License-Identifier: BSD-3-Clause
"""Control an ARM Cortex-M chip over SWD from an RP2040.

This stops, starts and resets the chip and reads and writes its memory. The
signal timing runs in PIO.

Wiring: SWDIO, SWCLK, reset and GND. Power the target separately.
"""
import time
from array import array

import digitalio
import rp2pio

# Assembled from pio/swd.pio.txt.
_PROGRAM = array("H", (
    0x6028, 0x6048, 0xE081, 0x6101, 0x1143, 0x0060, 0x6068, 0xE080, 0xF122, 0x4101,
    0x1149, 0x8020, 0xE03F, 0x008E, 0x0075, 0xB142, 0xE081, 0x6101, 0x1151, 0xA102,
    0x1100, 0x4101, 0x1155, 0x8020, 0x4101, 0x9120, 0xA142, 0xB142,
))

_CLOCK_HIGH = array("H", (0xB042,))  # nop side 1

# Registers of the debug port (DP) and the memory access port (AP). The low
# bit marks an AP register.
DPIDR = 0x0  # read
ABORT = 0x0  # write
CTRL_STAT = 0x4
SELECT = 0x8  # write
RDBUFF = 0xC  # read
_TARGETSEL = 0xC  # write
CSW = 0x1
TAR = 0x5
DRW = 0xD
IDR = 0xD  # in the last register bank

CPUID = 0xE000ED00
_AIRCR = 0xE000ED0C
_DHCSR = 0xE000EDF0
_DCRSR = 0xE000EDF4
_DCRDR = 0xE000EDF8
_DEMCR = 0xE000EDFC

SP, LR, PC, XPSR = 13, 14, 15, 16

CORES = {0xC20: "Cortex-M0", 0xC60: "Cortex-M0+", 0xC23: "Cortex-M3", 0xC24: "Cortex-M4",
         0xC27: "Cortex-M7", 0xD20: "Cortex-M23", 0xD21: "Cortex-M33", 0xD22: "Cortex-M55"}

_OK = 1
_WAIT = 2
# Sent before connecting: wake a sleeping debug port, then select SWD.
_IDLE = 0x0000000F
_LINE_RESET = (0xFFFF004F, 0xFFFFFFFF, 0xFFFFFFFF)
_JTAG_TO_SWD = (0xE79E000F,)
_WAKE = (0xFFFF00AF, 0x392FFFFF, 0xD956209F, 0xFE986852, 0xEA2E3DDA, 0x1A019BC0)


class SWDError(Exception):
    """The target did not answer, or an answer failed a check."""


class _Busy(SWDError):
    """The target asked for more time."""


def _parity(value):
    value ^= value >> 16
    value ^= value >> 8
    value ^= value >> 4
    return 0x6996 >> (value & 15) & 1


def _request(register, read):
    port = register & 1
    address = register >> 2 & 3
    bits = port | read << 1 | address << 2
    return 0x81 | bits << 1 | _parity(bits) << 5


_READ = {r: 0x0107 | _request(r, 1) << 16 for r in range(16)}
_WRITE = {r: 0x0207 | _request(r, 0) << 16 for r in range(16)}


class CortexM:
    """One target. ``swdio``, ``swclk`` and ``reset`` are board pins.

    ``targetsel`` picks one core on chips that share the wire between several,
    such as 0x01002927 for core 0 of an RP2040.
    """

    def __init__(self, swdio, swclk, reset=None, *, frequency=2_000_000, targetsel=None):
        self._sm = rp2pio.StateMachine(
            _PROGRAM,
            frequency=4 * frequency,
            first_out_pin=swdio, out_pin_count=1,
            first_in_pin=swdio, in_pin_count=1, pull_in_pin_up=1,
            first_set_pin=swdio, set_pin_count=1,
            first_sideset_pin=swclk, sideset_pin_count=1,
            initial_out_pin_direction=0, initial_set_pin_direction=0,
            auto_pull=True, pull_threshold=32, out_shift_right=True,
            auto_push=False, push_threshold=32, in_shift_right=True,
            wrap_target=0, wrap=27,
        )
        self._reset = None
        if reset:
            self._reset = digitalio.DigitalInOut(reset)
            self._reset.switch_to_input()
        self._targetsel = targetsel

    def deinit(self):
        """Release the pins."""
        self._sm.deinit()
        if self._reset:
            self._reset.deinit()

    # Debug port and access port

    def _transfer(self, *steps):
        """Run (register, value) writes and (register, None) reads in one go."""
        frames = []
        replies = 0
        after_write = False
        for register, value in steps:
            if value is None:
                if after_write:
                    # The target needs some clocks to finish the write first.
                    frames.append(_IDLE)
                    after_write = False
                frames.append(_READ[register])
                replies += 3
            else:
                frames.append(_WRITE[register] + 0x100 * (1 - _parity(value)))
                frames.append(value)
                replies += 1
                after_write = True
        frames.append(_IDLE)
        result = array("I", bytes(4 * replies))
        self._sm.write_readinto(array("I", frames), result)
        values = []
        index = 0
        for register, value in steps:
            ack = result[index] >> 29
            if ack != _OK:
                error = _Busy if ack == _WAIT else SWDError
                raise error("no OK from register 0x%x (ACK %d)" % (register, ack))
            if value is None:
                if _parity(result[index + 1]) != result[index + 2] >> 31:
                    raise SWDError("parity error reading register 0x%x" % register)
                values.append(result[index + 1])
                index += 3
            else:
                index += 1
        return values

    def _check(self):
        """Raise if any transfer since the last check went wrong."""
        status = self._transfer((CTRL_STAT, None))[0]
        if status & 0xB2:
            self._transfer((ABORT, 0x1E))
            # Bit 5 is a real memory error. The others mean a missed transfer.
            error = SWDError if status & 0x20 else _Busy
            raise error("memory access failed (status 0x%08x)" % status)

    def _access(self, *steps):
        """Run one memory access, trying again while the target is busy.

        A chip that has just started can be busy for a few milliseconds.
        """
        deadline = time.monotonic() + 0.5
        while True:
            try:
                values = self._transfer(*steps)
                self._check()
                return values
            except SWDError as error:
                self._transfer((ABORT, 0x1E))
                if not isinstance(error, _Busy) or time.monotonic() > deadline:
                    raise

    def connect(self, reset=False):
        """Start SWD and power up the debug port. Returns the DP's ID."""
        if reset:
            self.reset()
        self._sm.write(array("I", _LINE_RESET + _JTAG_TO_SWD + _LINE_RESET + (_IDLE,)))
        try:
            dpidr = self._identify_port()
        except SWDError:
            self._sm.write(array("I", _WAKE + _LINE_RESET + (_IDLE,)))
            dpidr = self._identify_port()
        # Clear old errors, then let errors build up and check for them after
        # each block. The target then always takes part in the data phase,
        # which is what lets PIO run whole blocks without stopping.
        self._transfer((ABORT, 0x1E), (SELECT, 0), (CTRL_STAT, 0x50000001))
        deadline = time.monotonic() + 0.5
        while self._transfer((CTRL_STAT, None))[0] & 0xA0000000 != 0xA0000000:
            if time.monotonic() > deadline:
                raise SWDError("debug port did not power up")
        self._transfer((SELECT, 0xF0))
        port = self._transfer((IDR, None), (RDBUFF, None))[1]
        self._transfer((SELECT, 0))
        if port >> 13 & 0xF != 8:
            raise SWDError("AP 0 is not a memory port (ID 0x%08x)" % port)
        csw = self._transfer((CSW, None), (RDBUFF, None))[1]
        # 32-bit accesses, moving on to the next word after each one.
        self._transfer((CSW, csw & ~0x37 | 0x12))
        self._check()
        return dpidr

    def _identify_port(self):
        if self._targetsel is not None:
            # Nobody answers this one, by design, so the reply is ignored.
            frames = _LINE_RESET + (_IDLE, _WRITE[_TARGETSEL] + 0x100 * (
                1 - _parity(self._targetsel)), self._targetsel)
            self._sm.write_readinto(array("I", frames), array("I", (0,)))
        return self._transfer((DPIDR, None))[0]

    # Memory

    def read_memory(self, address, size):
        """Read memory as bytes. ``address`` and ``size`` are multiples of 4."""
        if address & 3 or size & 3 or size <= 0:
            raise ValueError("address and size must be multiples of 4")
        output = bytearray(size)
        done = 0
        while done < size:
            # The target's address counter only covers 1 KB at a time.
            chunk = min(size - done, 0x400 - (address + done & 0x3FF))
            self._transfer((TAR, address + done))
            count = chunk // 4
            # Each read returns the word before it, so ask for one extra.
            frames = array("I", [_READ[DRW]] * count + [_READ[RDBUFF], _IDLE])
            result = array("I", bytes(12 * (count + 1)))
            self._sm.write_readinto(frames, result)
            words = array("I", bytes(chunk))
            for index in range(count):
                base = 3 * index
                word = result[base + 4]
                if result[base + 3] >> 29 != _OK or _parity(word) != result[base + 5] >> 31:
                    raise SWDError("bad reply reading 0x%08x" % (address + done + 4 * index))
                words[index] = word
            self._check()
            output[done:done + chunk] = bytes(words)
            done += chunk
        return bytes(output)

    def write_memory(self, address, data):
        """Write bytes to RAM or registers, in whole words."""
        if address & 3 or len(data) & 3 or not data:
            raise ValueError("address and size must be multiples of 4")
        words = array("I", data)
        done = 0
        while done < len(words):
            start = address + 4 * done
            count = min(len(words) - done, (0x400 - (start & 0x3FF)) // 4)
            steps = [(TAR, start)]
            steps.extend((DRW, word) for word in words[done:done + count])
            self._transfer(*steps)
            self._check()
            done += count

    def read_word(self, address):
        """Read one aligned 32-bit word."""
        return self._access((TAR, address), (DRW, None), (RDBUFF, None))[1]

    def write_word(self, address, value):
        """Write one aligned 32-bit word."""
        self._access((TAR, address), (DRW, value))

    # Core control

    def _wait_core(self, bit, message):
        deadline = time.monotonic() + 0.5
        while not self.read_word(_DHCSR) & bit:
            if time.monotonic() > deadline:
                raise SWDError(message)

    def reset(self):
        """Pulse the target's reset pin."""
        if not self._reset:
            raise SWDError("no reset pin was given")
        # Hold the clock high: a SAMD51 stays stopped if it is low here.
        self._sm.stop()
        self._sm.run(_CLOCK_HIGH)
        self._reset.switch_to_output(False, digitalio.DriveMode.OPEN_DRAIN)
        time.sleep(0.02)
        self._reset.switch_to_input()
        time.sleep(0.02)
        self._sm.restart()

    def halt(self):
        """Stop the core where it is."""
        self.write_word(_DHCSR, 0xA05F0003)
        self._wait_core(1 << 17, "core did not halt")

    def resume(self):
        """Let the core run on, and turn halting debug off."""
        self.write_word(_DHCSR, 0xA05F0001)
        self.write_word(_DHCSR, 0xA05F0000)

    def reset_and_halt(self):
        """Restart the chip and stop it before its first instruction."""
        self.halt()
        demcr = self.read_word(_DEMCR)
        self.write_word(_DEMCR, demcr | 1)
        try:
            self._transfer((TAR, _AIRCR), (DRW, 0x05FA0004))
            time.sleep(0.05)
            self._wait_core(1 << 17, "core did not halt after reset")
        finally:
            self.write_word(_DEMCR, demcr)

    def read_core(self, register):
        """Read a register of the halted core: 0 to 15, or `XPSR`."""
        self.write_word(_DCRSR, register)
        self._wait_core(1 << 16, "core register read timed out")
        return self.read_word(_DCRDR)

    def write_core(self, register, value):
        """Write a register of the halted core: 0 to 15, or `XPSR`."""
        self.write_word(_DCRDR, value)
        self.write_word(_DCRSR, 0x10000 | register)
        self._wait_core(1 << 16, "core register write timed out")

    def identify(self):
        """Return the CPU ID and core name. The name is None if it is unknown."""
        cpuid = self.read_word(CPUID)
        return cpuid, CORES.get(cpuid >> 4 & 0xFFF)
