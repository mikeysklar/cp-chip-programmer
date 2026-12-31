# SPDX-FileCopyrightText: Copyright (c) 2026 Adafruit Industries
# SPDX-License-Identifier: BSD-3-Clause AND MIT
"""Control a CH32V407/CH32V467 over WCH single-wire debug (SWIO) from an RP2040.

Ported from Adafruit_DAP's CH32 driver, which takes its SWIO waveform and block
reader from Open Embedded Probe (MIT). The signal timing runs in PIO.

Wiring: SWIO to PA13, reset to NRST, GND to GND. Power the target separately.
Register numbers follow RISC-V debug: x0 is 0x1000, x31 is 0x101F, CSRs as is.
"""
import binascii
import time
from array import array

import digitalio
import rp2pio
from ulab import numpy

# Assembled from pio/swio.pio.txt.
_PROGRAM = array("H", (
    0x6028, 0x60CF, 0xE081, 0xE000, 0x6541, 0x007A, 0xE601, 0x0043, 0xA046, 0xA0C3,
    0x0078, 0xE700, 0xE080, 0xE201, 0xE081, 0xE380, 0x4001, 0xEF3F, 0xE081, 0xE080,
    0x00D6, 0x0054, 0xE581, 0x008B, 0xE02F, 0x0F59, 0x1206,
))

DATA0 = 0x04
DATA1 = 0x05
DMCONTROL = 0x10
DMSTATUS = 0x11
HARTINFO = 0x12
ABSTRACTCS = 0x16
COMMAND = 0x17
ABSTRACTAUTO = 0x18
PROGBUF0 = 0x20
DMCFGR = 0x7D
DMSHADOWCFGR = 0x7E

_SWIO_CONFIG = 0x5AA50400
_EXECUTE = 0x00240000
_SP, _S0, _S1 = 0x1002, 0x1008, 0x1009
_A0, _A1, _A2, _A3, _A4 = 0x100A, 0x100B, 0x100C, 0x100D, 0x100E
_BORROWED = (_S0, _S1, _A0, _A1, _A2, _A3)
PC = 0x7B1

CHIP_ID = 0x1FFFF704
CHIPS = {0x46720002: "CH32V407", 0x46750002: "CH32V467"}

FLASH_BASE = 0x08000000
FLASH_SIZE = 992 * 1024
SECTOR = 4096
PAGE = 256
_KEYR, _STATR, _CTLR = 0x40022004, 0x4002200C, 0x40022010
_ADDR, _MODEKEYR = 0x40022014, 0x40022024
_KEY1, _KEY2 = 0x45670123, 0xCDEF89AB
_LOCKED = 0x8080

_LOADER_BASE, _LOADER_BUFFER, _LOADER_STACK = 0x20000000, 0x20001000, 0x20002000
_LOADER_DONE = 0x43524332
_LOADER_ERRORS = {2: "page in SRAM is wrong", 3: "flash operation failed",
                  4: "flash does not match"}

# Small programs the target runs from its debug buffer.
_READ_WORD = (0x00042483, 0x00440413, 0x00100073)
_WRITE_WORD = (0x00942023, 0x00440413, 0x00100073)
_READ_BLOCK = (0x40044180, 0xC1040411, 0x9626C180, 0x00019002)
_WRITE_BLOCK = (0x76634180, 0x410400D4, 0x0411C004, 0x9002C180)
_CALL_A4 = (0x0000100F, 0x000700E7, 0x00100073)

# Runs in target SRAM. Built from Adafruit_DAP's extras/ch32_loader.c.
_LOADER = array("I", (
    0xF8000737, 0x000F87B7, 0x17FD972E, 0x10E7ED63, 0x10060B63, 0x080F8737,
    0x47858F0D, 0x10C76663, 0xCC221101, 0xCE06C64E, 0xC84ACA26, 0xC256C452,
    0x842E89B6, 0x85B2E515, 0x00978522, 0x80E70000, 0x87AA0FE0, 0x446240F2,
    0x435245B7, 0x494244D2, 0x4A2249B2, 0x853E4A92, 0x33258593, 0x80826105,
    0xE969157D, 0xF0060613, 0xF713E671, 0x47850FF5, 0x0593FB71, 0x15371000,
    0x00972000, 0x80E70000, 0x47890BE0, 0xFD3510E3, 0x40022937, 0x0941450D,
    0x00092483, 0x00000097, 0x0DE080E7, 0x478DE119, 0x07B7B755, 0x8CFD0700,
    0x8FC567C1, 0x00F92023, 0x0097450D, 0x80E70000, 0xC1350C00, 0x20001937,
    0x41240AB3, 0x10090A13, 0x00092703, 0x012A87B3, 0xC3984509, 0x00000097,
    0x09E080E7, 0x0911C129, 0xFF4914E3, 0x002107B7, 0x40022937, 0x28238FC5,
    0x450D00F9, 0x00970941, 0x80E70000, 0xC10507C0, 0x00992023, 0x10000593,
    0x00978522, 0x80E70000, 0x07B302E0, 0x37B34135, 0x078A00F0, 0x27B7B725,
    0xCB844002, 0x4785BFAD, 0x435245B7, 0x8593853E, 0x80823325, 0xB7394785,
    0xEDB88737, 0x57FD95AA, 0x32070713, 0x00B51563, 0xFFF7C513, 0x46838082,
    0x06130005, 0x8FB50015, 0x981346A1, 0xD51301F7, 0x57930017, 0x8FF941F8,
    0x8FA916FD, 0x8532F6FD, 0x47B7BFD1, 0x2737000F, 0x87934002, 0x07312407,
    0x8EE94314, 0x4308E699, 0x89058111, 0x00154513, 0x17FD8082, 0x4501F7F5,
    0x00008082,
))


class SWIOError(Exception):
    """The target did not answer, or an answer failed a check."""


def _read_frame(register):
    return 0x08003F00 | register << 1


def _write_frame(register, value):
    return (0x28000101 | register << 1, value)


class CH32:
    """One target. ``swio`` and ``reset`` are board pins."""

    def __init__(self, swio, reset):
        self._sm = rp2pio.StateMachine(
            _PROGRAM,
            frequency=31_250_000,
            first_in_pin=swio, in_pin_count=1, pull_in_pin_up=1,
            first_set_pin=swio, set_pin_count=1,
            initial_set_pin_state=1, initial_set_pin_direction=0,
            jmp_pin=swio,
            auto_pull=True, pull_threshold=32, out_shift_right=False,
            auto_push=True, push_threshold=32, in_shift_right=False,
            wrap_target=0, wrap=25,
        )
        self._reset = digitalio.DigitalInOut(reset)
        self._reset.switch_to_input()
        self._mailbox = None
        self._saved = {}
        self._page = None
        self._call = None

    def deinit(self):
        """Release both pins."""
        self._sm.deinit()
        self._reset.deinit()

    # Debug registers

    def write_register(self, register, value):
        """Write a debug module register. The wire has no acknowledgement."""
        self._sm.write(array("I", _write_frame(register, value)))

    def read_register_once(self, register):
        """Read a debug module register without checking it."""
        result = array("I", (0,))
        self._sm.write_readinto(array("I", (_read_frame(register),)), result)
        return result[0]

    def read_register(self, register):
        """Read a debug module register twice, with a different read between."""
        other = DMCONTROL if register == DMSTATUS else DMSTATUS
        frame = _read_frame(register)
        frames = array("I", (frame, _read_frame(other), frame))
        result = array("I", (0, 0, 0))
        for _ in range(3):
            self._sm.write_readinto(frames, result)
            if result[0] == result[2]:
                return result[0]
        raise SWIOError("SWIO reads did not agree")

    def _write_checked(self, register, value):
        self.write_register(register, value)
        if self.read_register(register) != value:
            raise SWIOError("SWIO write to 0x%02x did not stick" % register)

    def _wait_status(self, mask, value, message, timeout=0.2):
        deadline = time.monotonic() + timeout
        while True:
            status = self.read_register(DMSTATUS)
            if status & mask == value:
                return
            if time.monotonic() > deadline:
                raise SWIOError("%s (status 0x%08x)" % (message, status))

    def _wait_command(self, timeout=0.2):
        deadline = time.monotonic() + timeout
        while True:
            status = self.read_register(ABSTRACTCS)
            if not status & 0x1000:
                if status & 0x700:
                    self.write_register(ABSTRACTCS, 0x700)
                    raise SWIOError("debug command failed (0x%08x)" % status)
                return
            if time.monotonic() > deadline:
                raise SWIOError("debug command timed out")

    # Core control

    def reset(self):
        """Pulse the target's reset pin."""
        self._reset.switch_to_output(False, digitalio.DriveMode.OPEN_DRAIN)
        time.sleep(0.02)
        self._reset.switch_to_input()

    def connect(self, reset=True):
        """Turn on SWIO and halt the core, after a reset unless told not to."""
        if reset:
            self.reset()
        for _ in range(2):
            self.write_register(DMSHADOWCFGR, _SWIO_CONFIG)
            self.write_register(DMCFGR, _SWIO_CONFIG)
        self.write_register(DMCONTROL, 1)
        self.write_register(DMCONTROL, 1)
        config = self.read_register(DMCFGR)
        if config >> 16 != _SWIO_CONFIG >> 16:
            raise SWIOError("no CH32 answered (read 0x%08x)" % config)
        self.halt()

    def halt(self):
        """Stop the core where it is."""
        self.write_register(DMCONTROL, 0x90000001)
        self._wait_status(0x28F, 0x282, "core did not halt")
        self._write_checked(ABSTRACTAUTO, 0)
        self.write_register(ABSTRACTCS, 0x700)
        self._wait_command()
        # Where the target sees DATA0 and DATA1 in its own memory.
        self._mailbox = 0xE0000000 | (self.read_register(HARTINFO) & 0x7FF)
        # Memory access borrows these, so resume() has to put them back.
        self._saved = {}
        self._saved = {register: self._read_core(register) for register in _BORROWED}

    def resume(self):
        """Let the core run on from where it stopped. Not for use after `flash`."""
        self._write_core(*self._saved.items())
        self._saved = {}
        self.write_register(DMCONTROL, 1)
        self.write_register(DMCONTROL, 0x40000001)
        self._wait_status(0x20000, 0x20000, "core did not resume")
        self.write_register(DMCONTROL, 1)

    def release(self):
        """Reset the target and let its firmware start."""
        self.write_register(ABSTRACTAUTO, 0)
        self.write_register(DMCONTROL, 1)
        time.sleep(0.001)
        self.reset()

    def read_core(self, register):
        """Read a core register or CSR as the halted program left it."""
        if register in self._saved:
            return self._saved[register]
        return self._read_core(register)

    def write_core(self, register, value):
        """Change a core register or CSR of the halted program."""
        if register in self._saved:
            self._saved[register] = value
        else:
            self._write_core((register, value))

    def _read_core(self, register):
        values = []
        for marker in (0, 0xFFFFFFFF):
            self.write_register(DATA0, marker)
            self.write_register(COMMAND, 0x00220000 | register)
            self._wait_command()
            values.append(self.read_register(DATA0))
        if values[0] != values[1]:
            raise SWIOError("core register reads did not agree")
        return values[0]

    def _write_core(self, *pairs):
        frames = []
        for register, value in pairs:
            frames.extend(_write_frame(DATA0, value))
            frames.extend(_write_frame(COMMAND, 0x00230000 | register))
        for register, _ in pairs:
            frames.extend(_write_frame(COMMAND, 0x00220000 | register))
            frames.append(_read_frame(DATA0))
        self._send_checked(frames, [value for _, value in pairs], "core register")
        self._wait_command()

    def _send_checked(self, frames, expected, name):
        """Send frames that write and then read back. Safe to repeat."""
        if not isinstance(frames, array):
            frames = array("I", frames)
        result = array("I", bytes(4 * len(expected)))
        for _ in range(3):
            self._sm.write_readinto(frames, result)
            if list(result) == list(expected):
                return
        raise SWIOError("%s write did not stick" % name)

    # Memory

    def _load(self, program):
        frames = []
        for index, word in enumerate(program):
            frames.extend(_write_frame(PROGBUF0 + index, word))
        for index in range(len(program)):
            frames.append(_read_frame(PROGBUF0 + index))
        self._send_checked(frames, program, "debug program")

    def _step_word(self, program, address):
        self._load(program)
        self.write_register(COMMAND, _EXECUTE)
        self._wait_command()
        # The target moves the address on, which proves the access ran once.
        if self._read_core(_S0) != address + 4:
            raise SWIOError("memory access did not run once")

    def read_word(self, address):
        """Read one aligned 32-bit word."""
        if address & 3:
            raise ValueError("address must be a multiple of 4")
        self._write_core((_S0, address))
        self._step_word(_READ_WORD, address)
        return self._read_core(_S1)

    def write_word(self, address, value):
        """Write one aligned 32-bit word exactly once."""
        if address & 3:
            raise ValueError("address must be a multiple of 4")
        self._write_core((_S0, address), (_S1, value))
        self._step_word(_WRITE_WORD, address)

    def _load_block(self, program, address, *registers):
        mailbox = self._mailbox
        self._write_core((_A0, mailbox), (_A1, mailbox + 4), *registers)
        self._load(program)
        self._write_checked(DATA1, address)

    def read_memory(self, address, size):
        """Read memory as bytes. The target adds up the words as a check."""
        if address & 3 or size & 3 or size <= 0:
            raise ValueError("address and size must be multiples of 4")
        words = array("I", bytes(size))
        count = len(words)
        self._load_block(_READ_BLOCK, address, (_A2, 0))
        self.write_register(COMMAND, _EXECUTE)
        self._wait_command()
        if count > 1:
            # Each DATA0 read now also fetches the next word. That is turned
            # off before the last word, so nothing past the end is read.
            self._write_checked(ABSTRACTAUTO, 1)
            try:
                frames = array("I", (_read_frame(DATA0),)) * min(count - 1, 256)
                view = memoryview(words)
                for start in range(0, count - 1, 256):
                    chunk = min(256, count - 1 - start)
                    self._sm.write_readinto(memoryview(frames)[:chunk],
                                            view[start:start + chunk])
            finally:
                self._write_checked(ABSTRACTAUTO, 0)
        words[count - 1] = self.read_register(DATA0)
        self._wait_command()
        if self.read_register(DATA1) != address + size:
            raise SWIOError("block read did not run once per word")
        if self._read_core(_A2) != sum(words) & 0xFFFFFFFF:
            raise SWIOError("block read checksum does not match")
        return bytes(words)

    def _write_sram(self, address, words):
        self._load_block(_WRITE_BLOCK, address, (_A3, address + 4 * len(words)))
        frames = []
        for word in words:
            frames.extend(_write_frame(DATA0, word))
            frames.extend(_write_frame(COMMAND, _EXECUTE))
        self._sm.write(array("I", frames))
        self._wait_command()
        if self.read_register(DATA1) != address + 4 * len(words):
            raise SWIOError("SRAM write did not finish")

    def _send_page(self, page):
        """Put one page in the loader's buffer with a single PIO transfer.

        Nothing is checked on the way, because the loader compares the page's
        checksum before it touches flash.
        """
        if self._page is None:
            setup = [(DATA0, self._mailbox), (COMMAND, 0x00230000 | _A0),
                     (DATA0, self._mailbox + 4), (COMMAND, 0x00230000 | _A1),
                     (DATA0, _LOADER_BUFFER + PAGE), (COMMAND, 0x00230000 | _A3)]
            setup.extend((PROGBUF0 + i, word) for i, word in enumerate(_WRITE_BLOCK))
            # After the first word, each one is stored as soon as it arrives.
            setup += [(DATA1, _LOADER_BUFFER), (DATA0, 0), (COMMAND, _EXECUTE),
                      (ABSTRACTAUTO, 1)]
            frames = []
            for register, value in setup:
                frames.extend(_write_frame(register, value))
            self._first = len(frames)
            frames.extend(_write_frame(DATA0, 0) * (PAGE // 4 - 1))
            frames.extend(_write_frame(ABSTRACTAUTO, 0))
            self._page = array("I", frames)
            self._halves = numpy.frombuffer(self._page, dtype=numpy.uint16)
        frames = self._page
        first = self._first
        data = numpy.frombuffer(page, dtype=numpy.uint16)
        # Drop the data between the headers, 16 bits at a time.
        end = 2 * first + 4 * (PAGE // 4 - 1)
        self._halves[2 * first + 2:end:4] = data[2::2]
        self._halves[2 * first + 3:end:4] = data[3::2]
        frames[first - 5] = int(data[0]) | int(data[1]) << 16
        self._sm.write(frames)
        self._wait_command()

    # Identity

    def identify(self):
        """Return the chip ID and name. The name is None if it is unknown."""
        chip_id = self.read_word(CHIP_ID)
        return chip_id, CHIPS.get(chip_id & 0xFFFFFF0F)

    # Flash

    def _run_loader(self, operation, address, size, crc=0):
        values = (_LOADER_STACK, operation, address, size, crc, _LOADER_BASE) + _CALL_A4
        if self._call is None:
            registers = (_SP, _A0, _A1, _A2, _A3, _A4)
            frames = []
            for register in registers:
                frames.extend(_write_frame(DATA0, 0))
                frames.extend(_write_frame(COMMAND, 0x00230000 | register))
            for index, word in enumerate(_CALL_A4):
                frames.extend(_write_frame(PROGBUF0 + index, word))
            for register in registers:
                frames.extend(_write_frame(COMMAND, 0x00220000 | register))
                frames.append(_read_frame(DATA0))
            for index in range(len(_CALL_A4)):
                frames.append(_read_frame(PROGBUF0 + index))
            self._call = array("I", frames)
        for index in range(6):
            self._call[4 * index + 1] = values[index]
        # Everything is read back before the call, so a bad address can't run.
        self._send_checked(self._call, values, "loader call")
        self._wait_command()
        self.write_register(COMMAND, _EXECUTE)
        self._wait_command(5)
        if self._read_core(_A1) != _LOADER_DONE:
            raise SWIOError("SRAM loader did not finish")
        return self._read_core(_A0)

    def _wait_flash(self):
        deadline = time.monotonic() + 2
        while True:
            status = self.read_word(_STATR)
            if not status & 3:
                if status & 0x10:
                    raise SWIOError("flash is write protected")
                return
            if time.monotonic() > deadline:
                raise SWIOError("flash timed out")

    def flash(self, stream, size, address=FLASH_BASE, progress=None):
        """Erase, write and check ``size`` bytes from a binary stream.

        The last 4 KB sector is erased in full. Option bytes are never touched.
        Call `release` afterwards to start the new firmware.
        """
        if self.identify()[1] is None:
            raise SWIOError("unknown chip, not writing")
        if address & (SECTOR - 1) or size <= 0 or not (
                FLASH_BASE <= address and address + size <= FLASH_BASE + FLASH_SIZE):
            raise ValueError("image does not fit in flash on a 4 KB boundary")
        self._write_sram(_LOADER_BASE, _LOADER)
        if self.read_memory(_LOADER_BASE, 4 * len(_LOADER)) != bytes(_LOADER):
            raise SWIOError("SRAM loader did not verify")

        control = self.read_word(_CTLR)
        settings = control & 0x07000000
        if control & 0x80:
            self.write_word(_KEYR, _KEY1)
            self.write_word(_KEYR, _KEY2)
        if control & 0x8000:
            self.write_word(_MODEKEYR, _KEY1)
            self.write_word(_MODEKEYR, _KEY2)
        if self.read_word(_CTLR) & _LOCKED:
            raise SWIOError("flash stayed locked")
        self.write_word(_STATR, 0x30)
        try:
            for sector in range(address, address + size, SECTOR):
                self._wait_flash()
                self.write_word(_CTLR, settings | 2)
                self.write_word(_ADDR, sector)
                self.write_word(_CTLR, settings | 0x42)
                self._wait_flash()
                self.write_word(_CTLR, settings)
            crc = 0
            for offset in range(0, size, PAGE):
                page = stream.read(min(PAGE, size - offset))
                if len(page) != min(PAGE, size - offset):
                    raise ValueError("image ended early")
                crc = binascii.crc32(page, crc)
                page = page + b"\xff" * (PAGE - len(page))
                self._send_page(page)
                error = self._run_loader(1, address + offset, PAGE, binascii.crc32(page))
                if error:
                    raise SWIOError(_LOADER_ERRORS.get(error, "loader error %d" % error))
                if progress:
                    progress(offset + PAGE, size)
            if self._run_loader(0, address, size) != crc:
                raise SWIOError("flash checksum does not match the image")
        finally:
            self.write_word(_CTLR, settings | _LOCKED)

    def flash_uf2(self, path, progress=None):
        """Write a ``.uf2`` file to the addresses it names, and check it."""
        with open(path, "rb") as file:
            image = _UF2(file)
            self.flash(image, image.size, image.address, progress)


class _UF2:
    """Reads the data out of a UF2 file made of 256-byte blocks in order."""

    def __init__(self, file):
        self._file = file
        self._block = 0
        self.address, self.blocks = self._header()
        self.size = 256 * self.blocks
        if self.address < FLASH_SIZE:
            self.address += FLASH_BASE
        file.seek(0)

    def _header(self):
        header = array("I", self._file.read(32))
        if len(header) != 8 or header[0] != 0x0A324655 or header[1] != 0x9E5D5157:
            raise ValueError("not a UF2 file")
        if header[4] != 256 or header[5] != self._block:
            raise ValueError("unsupported UF2 layout")
        return header[3], header[6]

    def read(self, size):
        """Return the next 256 bytes."""
        address, _ = self._header()
        if address < FLASH_SIZE:
            address += FLASH_BASE
        if size != 256 or address != self.address + 256 * self._block:
            raise ValueError("UF2 blocks are not in order")
        data = self._file.read(256)
        self._file.read(224)
        self._block += 1
        return data
