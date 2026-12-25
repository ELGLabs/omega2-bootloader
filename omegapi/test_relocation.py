#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run the MT7688 startup and relocation code on a 128 MiB memory model.

The DDR controller, caches, privileged CP0 setup, physical timers and external
peripherals are not hardware tests. No physical board or dump is needed.
"""

import sys
from pathlib import Path

from unicorn import (
    Uc,
    UC_ARCH_MIPS,
    UC_HOOK_CODE,
    UC_MODE_LITTLE_ENDIAN,
    UC_MODE_MIPS32,
    UC_PROT_EXEC,
    UC_PROT_READ,
)
from unicorn import mips_const as mips

from check_layout import layout
from test_monitor import u32, word, MASK


def check(directory, button):
    symbols = (directory / "System.map").read_text()
    code = (directory / "uboot-experimental.bin").read_bytes()
    layout(code, symbols)
    loc = {}
    for line in symbols.splitlines():
        address, _, name = line.split()
        loc[name] = int(address, 16) & 0xFFFFFFFF
    origin = loc["_start"]
    base = (0x88000000 - (loc["uboot_end"] - origin)) & ~0x3FFF
    delta = base - origin
    cpu = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 | UC_MODE_LITTLE_ENDIAN)
    cpu.mem_map(0, 128 << 20)
    # Avoid hiding a missing BSS clear behind emulator zero initialization.
    start = base - 0x100000
    cpu.mem_write(start & MASK, b"\xcd" * (0x88000000 - start))
    cpu.mem_map(0x10000000, 0x10000)
    cpu.mem_map(origin & MASK, 1 << 20)
    cpu.mem_write(origin & MASK, code + b"\xff" * (0x30000 - len(code)))
    cpu.mem_protect(origin & MASK, 1 << 20, UC_PROT_READ | UC_PROT_EXEC)
    for offset, value in {
        0x10: 0x40,
        0x28: 1,
        0x3C: 0xE001FF,
        0x60: 0x54054404,
        0x344: 0x200000,
        0x624: 64 if button else 0,
        0xC14: 0x60,
    }.items():
        cpu.mem_write(0x10000000 + offset, word(value))

    def read(a):
        return u32(cpu.mem_read(a & MASK, 4))

    def reg(name):
        return cpu.reg_read(getattr(mips, "UC_MIPS_REG_" + name))

    steps = []
    saved = []

    def hook(cpu, pc, size, name):
        a0, a1, a2 = reg("A0"), reg("A1"), reg("A2")
        result = 0
        if name == "initdram":
            result = 128 << 20
        elif name == "raspi_init":
            steps.append("spi")
            result = 32 << 20
        elif name == "raspi_read":
            assert (a1, a2) in ((0x40035, 1), (0x40004, 6), (0x30000, 4096))
            cpu.mem_write(a0 & MASK, b"\xff" * a2)
            result = a2
        elif name == "board_init_r":
            assert pc == loc[name] + delta
            assert a1 == base and read(a0 + 16) == 128 << 20
            assert reg("SP") < a0 < base
            assert reg("GP") == loc["_gp"] + delta
            size = loc["uboot_end"] - loc["uboot_end_data"]
            assert not any(cpu.mem_read((base & MASK) + len(code), size))
            for addr in range(loc["_gp"] + 8, loc["__got_end"], 4):
                old = read(addr)
                assert read(addr + delta) == (old + delta if old else 0)
            saved.append(a0)
            steps.append("relocated")
            return
        elif name == "detect_rst":
            gd = reg("K0")
            assert saved == [gd]
            assert read(gd + 16) == 128 << 20
            assert read(gd + 20) == delta & 0xFFFFFFFF
            assert read(gd + 8) == 115200
            steps.append("button")
            return
        elif name == "tstc":
            result = 1
        elif name == "getc":
            result = ord("1")
        elif name in ("main_loop", "omega_entry"):
            steps.append(name)
            cpu.emu_stop()
            return
        elif name == "cp0":
            op = read(pc)
            if op >> 21 == 512:  # MFC0 reads a modeled zero.
                cpu.reg_write(mips.UC_MIPS_REG_0 + ((op >> 16) & 31), 0)
            cpu.reg_write(mips.UC_MIPS_REG_PC, pc + 4)
            return
        elif name not in stubs:
            raise AssertionError((name, steps))
        cpu.reg_write(mips.UC_MIPS_REG_V0, result)
        cpu.reg_write(mips.UC_MIPS_REG_PC, reg("RA"))

    stubs = {
        "serial_putc", "serial_puts", "puts", "printf", "putc",
        "timer_init", "udelay", "rt305x_esw_init", "LANWANPartition",
    }
    for name in sorted(stubs | {
        "initdram", "raspi_init", "raspi_read", "raspi_write", "raspi_erase",
        "raspi_erase_write", "saveenv", "board_init_r", "detect_rst",
        "main_loop", "do_reset", "hang", "omega_entry", "tstc", "getc",
    }):
        for pc in (loc[name], loc[name] + delta):
            cpu.hook_add(UC_HOOK_CODE, hook, name, pc, pc)
    for pos in range(0, 0x700, 4):
        if u32(code, pos) >> 26 in (16, 47):  # COP0 or CACHE
            pc = origin + pos
            cpu.hook_add(UC_HOOK_CODE, hook, "cp0", pc, pc)
    cpu.emu_start(origin, 0, timeout=30_000_000)
    expected = "main_loop" if button else "omega_entry"
    assert steps == ["relocated", "spi", "button", expected], steps
    print("MT7688 startup model", " -> ".join(steps))


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) == 2 else Path("../build")
    for held in (False, True):
        check(target, held)
