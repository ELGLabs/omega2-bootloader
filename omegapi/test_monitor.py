#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the relocated monitor's normal boot decision through Linux handoff.

Start within board_init_r at the call to detect_rst. Use an isolated 128 MiB
MIPS guest with a model of the SD peripheral, never mapped physical devices.
This intentionally skips the reset vector, DRAM initialisation and relocation.
"""

import hashlib
import lzma
import struct
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from test import build_disk, run, synthetic
from test_mips import Controller
from unicorn import (
    UC_ARCH_MIPS,
    UC_HOOK_CODE,
    UC_MODE_LITTLE_ENDIAN,
    UC_MODE_MIPS32,
    Uc,
)
from unicorn import mips_const as mips

BASE = 0x87E00000
SP = 0x87B00000
GD = 0x87C00000
BD = GD + 0x100
PARAMS = 0x87D00000
HEAP = 0x87000000
MASK = 0x1FFFFFFF
BUILD = Path("../build")


def word(value):
    return struct.pack("<I", value & 0xFFFFFFFF)


def u32(buf, offset=0):
    return struct.unpack_from("<I", buf, offset)[0]


def relocated():
    symbols = {}
    for row in (BUILD / "System.map").read_text().splitlines():
        adr, _, name = row.split()
        symbols[name] = int(adr, 16) & 0xFFFFFFFF
    image = bytearray((BUILD / "uboot-experimental.bin").read_bytes())
    origin = symbols["_start"]
    assert origin == 0xBC000000
    got = symbols["_gp"] - origin
    count = symbols["num_got_entries"]
    assert got + count * 4 == symbols["__got_end"] - origin
    # Mirror the GOT adjustment in cpu/ralink_soc/start.S.
    for off in range(got + 8, got + 4 * count, 4):
        value = u32(image, off)
        if value:
            image[off : off + 4] = word(value - origin + BASE)
    loc = {name: pc - origin + BASE for name, pc in symbols.items() if pc >= origin}
    # The Bookworm cross compiler emits a relative BAL into detect_rst.
    # Enter immediately before that call with the normal ABI frame installed.
    calls = []
    for pos in range(loc["board_init_r"] - BASE, loc["omega_load"] - BASE, 4):
        op = u32(image, pos)
        if op >> 16 == 0x0411:
            distance = struct.unpack_from("<h", image, pos)[0]
            if BASE + pos + 4 + 4 * distance == loc["detect_rst"]:
                calls.append(BASE + pos)
    assert len(calls) == 1
    return bytes(image), loc, calls[0]


def exercise(image, loc, start, card, kernel, scenario, expected):
    cpu = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 | UC_MODE_LITTLE_ENDIAN)
    dev = Controller(card, "timeout" if scenario == "timeout" else "")
    cpu.mem_map(0, 128 << 20)
    cpu.mem_map(0x10000000, 4096)
    cpu.mmio_map(0x10130000, 4096, dev.read, None, dev.write, None)
    cpu.mem_write(BASE & MASK, image)
    cpu.mem_write(0x10000624, word(64 if scenario == "button" else 0))
    cpu.mem_write(GD & MASK, word(BD))
    cpu.mem_write((GD & MASK) + 16, word((64 if scenario == "64MiB" else 128) << 20))
    cpu.mem_write((BD & MASK) + 20, word(PARAMS))
    cpu.mem_write((BD & MASK) + 32, word(0xBC000000) + word(32 << 20))
    cpu.mem_write((SP & MASK) + 24, word(loc["_gp"]))
    cpu.reg_write(mips.UC_MIPS_REG_GP, loc["_gp"])
    cpu.reg_write(mips.UC_MIPS_REG_SP, SP)
    cpu.reg_write(mips.UC_MIPS_REG_K0, GD)
    cpu.reg_write(mips.UC_MIPS_REG_S2, SP + 32)  # argv in board_init_r
    cpu.reg_write(mips.UC_MIPS_REG_S1, 5)  # boot delay
    cpu.reg_write(mips.UC_MIPS_REG_T9, loc["detect_rst"])
    entry = struct.unpack_from(">I", kernel, 20)[0]
    steps = []
    trace = []

    def cstr(addr):
        return bytes(cpu.mem_read(addr & MASK, 100)).split(b"\0", 1)[0]

    def hook(cpu, pc, size, name):
        a0 = cpu.reg_read(mips.UC_MIPS_REG_A0)
        v0 = 0
        if name in ("puts", "printf"):
            trace.append(cstr(a0))
        elif name == "getenv":
            assert cstr(a0) in (b"verify", b"bootargs")
        elif name == "malloc":
            assert 0 < a0 <= 0x100000
            v0 = HEAP
        elif name == "free":
            assert a0 == HEAP
        elif name == "do_bootm":
            assert cpu.reg_read(mips.UC_MIPS_REG_A2) == 2
            argv = cpu.reg_read(mips.UC_MIPS_REG_A3) & MASK
            address = int(cstr(u32(cpu.mem_read(argv + 4, 4))), 16)
            if address == 0xBC050000:
                steps.append("spi")
                cpu.emu_stop()
                return
            assert address == 0x82000000
            assert cstr(u32(cpu.mem_read(argv, 4))) == b"bootm"
            assert cpu.mem_read(address & MASK, len(kernel)) == kernel
            steps.append("sd")
            if scenario != "bootm-returned":
                return  # execute the monitor's real bootm, CRC and decompressor
            v0 = 1
        elif name in ("OperationSelect", "kernel"):
            steps.append("menu" if name == "OperationSelect" else "linux")
            cpu.emu_stop()
            return
        else:
            raise AssertionError((name, trace[-3:]))
        cpu.reg_write(mips.UC_MIPS_REG_V0, v0)
        cpu.reg_write(mips.UC_MIPS_REG_PC, cpu.reg_read(mips.UC_MIPS_REG_RA))

    for name in (
        "puts",
        "printf",
        "getenv",
        "malloc",
        "free",
        "do_bootm",
        "do_reset",
        "OperationSelect",
        "raspi_read",
        "kernel",
    ):
        address = entry if name == "kernel" else loc[name]
        cpu.hook_add(UC_HOOK_CODE, hook, name, address, address)
    for pos in range(0, len(image), 4):
        op = u32(image, pos)
        if op & 0xFFE0FFFF == 0x40004800:
            target = mips.UC_MIPS_REG_0 + ((op >> 16) & 31)
            cpu.hook_add(UC_HOOK_CODE, dev.ticks, target, BASE + pos, BASE + pos)
    try:
        cpu.emu_start(start, 0, timeout=120_000_000)
    except Exception:
        print("Stopped near", hex(cpu.reg_read(mips.UC_MIPS_REG_PC)), trace[-4:])
        raise
    assert steps == expected, (scenario, steps, expected, trace[-4:])
    if scenario in ("button", "64MiB"):
        assert not dev.ops
    if steps[-1] == "linux":
        load = struct.unpack_from(">I", kernel, 16)[0]
        decoder = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
        raw = decoder.decompress(kernel[64:])
        assert len(raw) == struct.unpack_from("<Q", kernel, 69)[0]
        assert cpu.mem_read(load & MASK, len(raw)) == raw
        assert cpu.reg_read(mips.UC_MIPS_REG_A0) == 1
        assert cpu.reg_read(mips.UC_MIPS_REG_A1) == PARAMS
        env = cpu.reg_read(mips.UC_MIPS_REG_A2)
        assert cstr(u32(cpu.mem_read(env & MASK, 4))) in (
            b"memsize=128",
            b"memsize=134217728",
        )
    print(scenario, "->", " -> ".join(steps), "sectors", dev.sectors, flush=True)


def main():
    image, loc, start = relocated()
    if len(sys.argv) == 3:
        root, kernel = (Path(name).read_bytes() for name in sys.argv[1:])
    else:
        root, kernel = synthetic()
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        folder = path / "boot/omegapi-bookworm"
        folder.mkdir(parents=True)
        name = "debian12-" + hashlib.sha256(root).hexdigest()[:16] + ".sqfs"
        (folder / name).write_bytes(root)
        (folder / "omega.uimg").write_bytes(kernel)
        part, disk = path / "part", path / "card"
        run(
            "mkfs.ext4",
            "-q",
            "-m",
            "0",
            "-F",
            "-b",
            "4096",
            "-d",
            folder.parent,
            part,
            "24576",
        )
        build_disk(disk, part, True)
        card = disk.read_bytes()
        for scenario, expected in (
            ("button", ["menu"]),
            ("64MiB", ["spi"]),
            ("timeout", ["spi"]),
            ("invalid-card", ["spi"]),
            ("bootm-returned", ["sd", "spi"]),
            ("normal", ["sd", "linux"]),
        ):
            source = bytes(1024 * 1024 * 8) if scenario == "invalid-card" else card
            exercise(image, loc, start, source, kernel, scenario, expected)


if __name__ == "__main__":
    main()
