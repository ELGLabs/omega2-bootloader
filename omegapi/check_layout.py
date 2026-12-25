#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Verify the link map used by the MT7688 reset and relocation code."""

import struct
import sys
from pathlib import Path


def layout(blob, symbols):
    names = {}
    bss = []
    for line in symbols.splitlines():
        addr, kind, name = line.split()
        names[name] = int(addr, 16) & 0xFFFFFFFF
        if kind in ("B", "b") and name != "uboot_end":
            bss.append((name, names[name]))
    base = names["_start"]
    limit = names["uboot_end"]
    copied = names["uboot_end_data"]
    assert base == 0xBC000000 and len(blob) <= 0x30000
    assert copied - base == len(blob), "loadable sections outside relocation copy"
    assert limit > copied and not ((limit | copied) & 3)
    for name, addr in bss:
        assert copied <= addr < limit, f"{name} beyond zeroed BSS"
    assert names["_gp"] == names["__got_start"]
    assert names["__got_end"] - names["_gp"] == 4 * names["num_got_entries"]
    assert names["__u_boot_cmd_end"] == copied
    end_fields = struct.unpack_from("<III", blob, names["in_ram"] - base - 12)
    assert end_fields == (copied, limit, names["num_got_entries"])
    dest = (0x88000000 - (limit - base)) & ~0x3FFF
    assert dest >= 0x87000000
    print(f"MT7688: {len(blob)} bytes in SPI, {limit-copied} BSS bytes, {len(bss)} zeroed symbols, relocated to {dest:#x}")


if __name__ == "__main__":
    layout(Path(sys.argv[1]).read_bytes(), Path(sys.argv[2]).read_text())
