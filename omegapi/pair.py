#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Pin an already built, trusted OmegaPI image pair in the monitor build."""

import hashlib
import struct
import sys
import zlib
from pathlib import Path


def check_pair(root, kernel):
    if not (0 < len(root) <= 64 << 20 and not len(root) % 4096 and root[:4] == b"hsqs"):
        raise ValueError("Invalid SquashFS length or magic")
    if not (77 <= len(kernel) < 16 << 20):
        raise ValueError("Unsupported kernel size")
    magic, hdr_crc, _, size, load, entry, crc, flags, name = struct.unpack_from(
        ">8I32s", kernel
    )
    if magic != 0x27051956 or flags != 0x05050203 or size != len(kernel) - 64:
        raise ValueError("Expected a MIPS Linux LZMA uImage")
    if (
        zlib.crc32(kernel[:4] + bytes(4) + kernel[8:64]) != hdr_crc
        or zlib.crc32(kernel[64:]) != crc
    ):
        raise ValueError("uImage CRC mismatch")
    ident = hashlib.sha256(root).hexdigest()[:16]
    if name != f"OmegaPI-{ident}-{len(root) // 4096:06x}".encode() + b"\0":
        raise ValueError("Kernel and SquashFS are from different builds")
    properties, dictionary, length = struct.unpack_from("<BIQ", kernel, 64)
    if (
        properties != 0x5D
        or dictionary != 8 << 20
        or not 2 << 20 <= length < 16 << 20
        or load != 0x80000000
        or not load <= entry < load + length
        or entry % 4
    ):
        raise ValueError("Unsupported uImage load, entry or compression parameters")
    return ident, len(kernel), zlib.crc32(kernel)


def read(path, limit):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > limit:
        raise ValueError("Expected a regular input file within the board limit")
    return path.read_bytes()


def main():
    if len(sys.argv) != 3:
        sys.exit("Usage: pair.py debian12-mipsel.sqfs omega2s-7.4-ram.uImage")
    root = read(Path(sys.argv[1]), 64 << 20)
    kernel = read(Path(sys.argv[2]), 16 << 20)
    ident, size, checksum = check_pair(root, kernel)
    print(f'#define OMEGA_DEFAULT_ID "{ident}"')
    print(f"#define OMEGA_DEFAULT_SIZE {size}U")
    print(f"#define OMEGA_DEFAULT_CRC 0x{checksum:08x}U")


if __name__ == "__main__":
    main()
