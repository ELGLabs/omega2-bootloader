#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run the exact RAM diagnostic against an offline model of an SDHC card."""

import hashlib
import struct
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from unicorn import (
    Uc,
    UC_ARCH_MIPS,
    UC_MODE_MIPS32,
    UC_MODE_LITTLE_ENDIAN,
    UC_HOOK_CODE,
)
from unicorn import mips_const as mips
from test import build_disk, run, synthetic

ENTRY = 0xA1000000
RETURN = 0x86001000
LOAD = 0x02000000


class Controller:
    """Model the subset of MSDC used by this board's read-only PIO path."""

    def __init__(self, card, fault):
        self.card = card
        self.fault = fault
        self.registers = {}
        self.fifo = b""
        self.ops = []
        self.counter = 0xFFE00000
        self.sectors = 0

    def ticks(self, cpu, address, size, target):
        # Only emulate the CP0 Count read. A clock near wrap tests the timeout
        # arithmetic without waiting for wall-clock time in the interpreter.
        self.counter = (self.counter + 290000) & 0xFFFFFFFF
        cpu.reg_write(target, self.counter)
        cpu.reg_write(mips.UC_MIPS_REG_PC, address + 4)

    def read(self, cpu, offset, size, user):
        assert size == 4
        if offset == 0x14:
            return min(64, len(self.fifo))
        if offset == 0x1C:
            assert len(self.fifo) >= 4
            word = int.from_bytes(self.fifo[:4], "little")
            self.fifo = self.fifo[4:]
            if not self.fifo:
                self.registers[0xC] |= 1 << 12
            return word
        return self.registers.get(offset, 0)

    def write(self, cpu, offset, size, value, user):
        assert size == 4
        reg = self.registers
        if offset == 0xC:
            reg[offset] = reg.get(offset, 0) & ~value
            return
        if offset == 0x14:
            assert value == 1 << 31
            self.fifo = b""
            return
        if offset == 0:
            value = (value & ~4) | 0x80
        if offset != 0x34:
            assert offset in (0, 4, 0x10, 0x30, 0x38, 0x50, 0xEC)
            reg[offset] = value
            return
        op, arg = value & 63, reg[0x38]
        assert not (value & (1 << 13)), "SD write requested"
        responses = {0: 0, 2: 2, 3: 1, 7: 7, 8: 1, 9: 2, 13: 1, 17: 1, 41: 3, 55: 1}
        assert op in responses and (value >> 7) & 7 == responses[op]
        self.ops.append(op)
        reg[0xC] = 1 << 8
        reg[0x40] = 0
        if op == 8:
            assert arg == 0x1AA
            if self.fault == "timeout":
                reg[0xC] = 0
            else:
                reg[0x40] = arg
        elif op == 41:
            assert self.ops[-2] == 55
            reg[0x40] = 0x80FF8000 if self.fault == "sdsc" else 0xC0FF8000
        elif op == 3:
            reg[0x40] = 0x12340000
        elif op in (7, 9, 13):
            assert arg == 0x12340000
            if op == 9:
                assert len(self.card) % (1024 * 512) == 0
                capacity = len(self.card) // (1024 * 512) - 1
                reg[0x4C] = 1 << 30
                reg[0x48] = capacity >> 16
                reg[0x44] = (capacity & 0xFFFF) << 16
            elif op == 13:
                reg[0x40] = 4 << 9
        elif op == 17:
            assert reg[0x50] == 1 and value == 0x02000891
            assert (reg[0] & 0x3FF0B) == 0x10B
            assert not self.fifo and arg < len(self.card) // 512
            self.sectors += 1
            self.fifo = self.card[arg * 512 : (arg + 1) * 512]
            if self.fault == "crc":
                reg[0xC] |= 1 << 15
            elif self.fault == "no-data":
                self.fifo = b""


def emulate(code, card, kernel, fault, expected, request=None):
    cpu = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 | UC_MODE_LITTLE_ENDIAN)
    device = Controller(card, fault)
    # MIPS KSEG0/KSEG1 map to the same physical memory.
    cpu.mem_map(0x1000000, 0x4000)
    cpu.mem_write(0x1000000, code)
    cpu.mem_map(0x1800000, 0x3000)
    cpu.mem_map(LOAD, 16 << 20)
    cpu.mem_map(0x6000000, 0x100000)
    cpu.mem_map(0x10000000, 4096)
    previous = {0x30: 0x00000A01, 0x34: 0, 0x3C: 0x00E001FF, 0x60: 0x54054404}
    for offset, value in previous.items():
        cpu.mem_write(0x10000000 + offset, struct.pack("<I", value))
    cpu.mmio_map(0x10130000, 4096, device.read, None, device.write, None)
    cpu.reg_write(mips.UC_MIPS_REG_SP, 0x860FFFF0)
    cpu.reg_write(mips.UC_MIPS_REG_RA, RETURN)
    cpu.reg_write(mips.UC_MIPS_REG_A0, 2 if request is not None else 1)
    if request is not None:
        cpu.reg_write(mips.UC_MIPS_REG_A1, 0x86003000)
        cpu.mem_write(0x6003000, struct.pack("<II", 0x86003100, 0x86003200))
        cpu.mem_write(0x6003100, b"a1000000\0")
        cpu.mem_write(0x6003200, request + b"\0")
    for pos in range(0, len(code), 4):
        op = struct.unpack_from("<I", code, pos)[0]
        if op & 0xFFE0FFFF == 0x40004800:
            target = mips.UC_MIPS_REG_0 + ((op >> 16) & 31)
            cpu.hook_add(UC_HOOK_CODE, device.ticks, target, ENTRY + pos, ENTRY + pos)
    cpu.emu_start(ENTRY, RETURN, timeout=90_000_000)
    assert cpu.reg_read(mips.UC_MIPS_REG_PC) == RETURN, "monitor did not regain control"
    status = cpu.reg_read(mips.UC_MIPS_REG_V0)
    assert status == expected, (fault, status, expected, device.ops[:13])
    for offset, value in previous.items():
        assert cpu.mem_read(0x10000000 + offset, 4) == struct.pack("<I", value)
    if not status:
        assert cpu.mem_read(LOAD, len(kernel)) == kernel
        assert device.sectors > len(kernel) // 512
    print(f"{fault or 'valid'}: status {status}, sectors {device.sectors}", flush=True)


def main():
    binary = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("../build/sd-read.bin")
    data = binary.read_bytes()
    assert 0 < len(data) <= 16384 and len(data) % 4 == 0
    if len(sys.argv) == 4:
        root, kernel = (Path(name).read_bytes() for name in sys.argv[2:])
    else:
        root, kernel = synthetic()
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        contents = path / "files/omegapi-bookworm"
        contents.mkdir(parents=True)
        name = "debian12-" + hashlib.sha256(root).hexdigest()[:16] + ".sqfs"
        (contents / name).write_bytes(root)
        (contents / "omega.uimg").write_bytes(kernel)
        part = path / "part"
        disk = path / "card"
        run(
            "mkfs.ext4",
            "-q",
            "-m",
            "0",
            "-F",
            "-b",
            "4096",
            "-d",
            contents.parent,
            part,
            "24576",
        )
        build_disk(disk, part, True)
        card = disk.read_bytes()
        for fault, status in (
            ("timeout", 14),
            ("sdsc", 16),
            ("no-data", 1),
            ("crc", 1),
            ("", 0),
        ):
            emulate(data, card, kernel, fault, status)
        requested = bytes(kernel[40:56])
        sb = (2048 * 512) + 1024
        staged = bytearray(card)
        staged[sb + 96] |= 4  # RECOVER on a clean, journalled extroot
        emulate(data, staged, kernel, "unpaired", 2)
        emulate(data, staged, kernel, "invalid-id", 22, b"bad")
        mismatch = (b"0" if requested[:1] != b"0" else b"1") + requested[1:]
        emulate(data, staged, kernel, "wrong-id", 23, mismatch)
        emulate(data, staged, kernel, "paired", 0, requested)
        staged[sb + 58] |= 2
        emulate(data, staged, kernel, "errors", 2, requested)
        staged[sb + 58] &= ~2
        staged[sb + 92] &= ~4
        emulate(data, staged, kernel, "no-journal", 2, requested)
        # Build a new disk without a default path. Require the requested pair.
        (contents / "omega.uimg").rename(
            contents / ("omega-" + requested.decode() + ".uimg")
        )
        run(
            "mkfs.ext4",
            "-q",
            "-m",
            "0",
            "-F",
            "-b",
            "4096",
            "-d",
            contents.parent,
            part,
            "24576",
        )
        build_disk(disk, part, True)
        staged = bytearray(disk.read_bytes())
        emulate(data, staged, kernel, "no-default", 5)
        staged[sb + 96] |= 4
        emulate(data, staged, kernel, "versioned", 0, requested)


if __name__ == "__main__":
    main()
