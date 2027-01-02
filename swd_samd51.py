# SPDX-FileCopyrightText: Copyright (c) 2026 Adafruit Industries
# SPDX-License-Identifier: BSD-3-Clause
"""Program a SAMD51 over SWD from an RP2040. Needs swd_arm.py next to it.

Wiring: SWDIO, SWCLK, reset and GND. Power the target separately.
"""
import binascii
import time
from array import array

import digitalio
from ulab import numpy

import swd_arm
from swd_arm import SWDError

CHIPS = {0x6006: "SAMD51", 0x6181: "SAME51", 0x6183: "SAME53", 0x6184: "SAME54"}

BLOCK = 8192  # smallest erase
PAGE = 512  # largest write

_CTRLA, _CTRLB, _PARAM = 0x41004000, 0x41004004, 0x41004008
_INTFLAG, _ADDR = 0x41004010, 0x41004014  # the status is in the top half of INTFLAG
_ERASE_BLOCK, _CLEAR_BUFFER = 0xA501, 0xA515
_WRITE_FULL_PAGES = 0x30
_ERRORS = {2: "bad flash address", 4: "flash programming error", 8: "flash is locked"}

# The debugger's own view of the device service unit.
_DSU, _DSU_ADDR, _DSU_LENGTH, _DSU_DATA = 0x41002100, 0x41002104, 0x41002108, 0x4100210C
_DSU_DID = 0x41002118

_WORDS = PAGE // 4
_ALL_OK = bytes((0, 0, 0, 0x20)) * (_WORDS + 1)


class SAMD51(swd_arm.CortexM):
    """One SAMD51. ``swdio``, ``swclk`` and ``reset`` are board pins."""

    def __init__(self, swdio, swclk, reset, *, frequency=2_000_000):
        super().__init__(swdio, swclk, reset, frequency=frequency)
        # One page as SWD frames: the address, then a header and data per word.
        write = swd_arm._WRITE[swd_arm.DRW]
        self._frames = array("I", [0, 0] + [write, 0] * _WORDS + [swd_arm._IDLE])
        self._halves = numpy.frombuffer(self._frames, dtype=numpy.uint16)
        self._replies = array("I", bytes(4 * (_WORDS + 1)))

    def connect(self):
        """Reset the chip and stop it before its first instruction."""
        # A SAMD51 waits for the debugger if the clock is low during reset.
        # The bootloader then never sees these resets as a double-tap.
        self._reset.switch_to_output(False, digitalio.DriveMode.OPEN_DRAIN)
        time.sleep(0.02)
        self._reset.switch_to_input()
        time.sleep(0.02)
        dpidr = super().connect()
        self.write_word(swd_arm._DHCSR, 0xA05F0003)
        demcr = self.read_word(swd_arm._DEMCR)
        self.write_word(swd_arm._DEMCR, demcr | 1)
        self.write_word(_DSU, 0x200)  # let the core out of reset
        self._wait_core(1 << 17, "core did not halt")
        self.write_word(swd_arm._DEMCR, demcr)
        return dpidr

    def release(self):
        """Reset the chip and let its firmware start."""
        self.reset()

    def identify(self):
        """Return the chip ID and name. The name is None if it is unknown."""
        chip_id = self.read_word(_DSU_DID)
        return chip_id, CHIPS.get(chip_id >> 16)

    def checksum(self, address, size):
        """Return the CRC-32 of flash, worked out by the chip itself."""
        self.write_word(_DSU, 0x1D00)  # clear old results
        self.write_word(_DSU_ADDR, address)
        self.write_word(_DSU_LENGTH, size)
        self.write_word(_DSU_DATA, 0xFFFFFFFF)
        self.write_word(_DSU, 4)
        deadline = time.monotonic() + 2
        while not (status := self.read_word(_DSU)) & 0x100:
            if time.monotonic() > deadline:
                raise SWDError("checksum timed out")
        if status & 0x400:
            raise SWDError("checksum could not read flash")
        return self.read_word(_DSU_DATA) ^ 0xFFFFFFFF

    def _wait_flash(self):
        deadline = time.monotonic() + 2
        while not (status := self.read_word(_INTFLAG)) & 0x10000:
            if time.monotonic() > deadline:
                raise SWDError("flash timed out")
        for bit, message in _ERRORS.items():
            if status & bit:
                raise SWDError(message)

    def _send_page(self, address, page):
        """Send one page in a single PIO transfer. The chip then writes it."""
        frames = self._frames
        frames[0] = swd_arm._WRITE[swd_arm.TAR] + 0x100 * (1 - swd_arm._parity(address))
        frames[1] = address
        halves = self._halves
        data = numpy.frombuffer(page, dtype=numpy.uint16)
        halves[6:-2:4] = data[0::2]
        halves[7:-2:4] = data[1::2]
        # Work out all the parity bits at once.
        bits = data[0::2] ^ data[1::2]
        for shift in (8, 4, 2, 1):
            bits = bits ^ numpy.right_shift(bits, shift)
        halves[4:-2:4] = 0x0307 - 0x100 * (bits & 1)
        self._sm.write_readinto(frames, self._replies)
        if bytes(self._replies) != _ALL_OK:
            raise SWDError("page at 0x%x was not accepted" % address)
        self._check()

    def flash(self, stream, size, address=0, progress=None):
        """Erase, write and check ``size`` bytes from a binary stream.

        Anything after the image in its last 8 KB block is kept. Call `release`
        afterwards to start the new firmware.
        """
        if self.identify()[1] is None:
            raise SWDError("unknown chip, not writing")
        if self.read_word(_DSU) & 0x10000:
            raise SWDError("the chip is read protected")
        flash_size = PAGE * (self.read_word(_PARAM) & 0xFFFF)
        if address & (BLOCK - 1) or size <= 0 or size & 3 or address + size > flash_size:
            raise ValueError("image does not fit in flash on an 8 KB boundary")
        end = address + size
        tail = b""
        if end & (BLOCK - 1):
            tail = self.read_memory(end, BLOCK - (end & (BLOCK - 1)))
        total = size + len(tail)
        crc = 0
        control = self.read_word(_CTRLA) & 0xFFFF
        self.write_word(_INTFLAG, 0xFF)
        self.write_word(_CTRLA, control | _WRITE_FULL_PAGES)
        try:
            self._wait_flash()
            self.write_word(_CTRLB, _CLEAR_BUFFER)
            for offset in range(0, total, PAGE):
                if not offset & (BLOCK - 1):
                    self._wait_flash()
                    self.write_word(_ADDR, address + offset)
                    self.write_word(_CTRLB, _ERASE_BLOCK)
                page = b""
                while len(page) < PAGE and offset + len(page) < size:
                    data = stream.read(min(256, size - offset - len(page)))
                    if not data:
                        raise ValueError("image ended early")
                    page += data
                if len(page) < PAGE:
                    start = offset + len(page) - size
                    page += tail[start:start + PAGE - len(page)]
                crc = binascii.crc32(page, crc)
                self._wait_flash()
                self._send_page(address + offset, page)
                if progress:
                    progress(min(offset + PAGE, size), size)
            self._wait_flash()
        finally:
            self.write_word(_CTRLA, control)
        if self.checksum(address, total) != crc:
            raise SWDError("flash checksum does not match the image")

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
        self.address, blocks = self._header()
        self.size = 256 * blocks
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
        if size != 256 or address != self.address + 256 * self._block:
            raise ValueError("UF2 blocks are not in order")
        data = self._file.read(256)
        self._file.read(224)
        self._block += 1
        return data
