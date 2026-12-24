#!/usr/bin/env python3
"""Exercise the freestanding reader on disposable GPT/MBR disks with real ext4."""

from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import lzma
import shutil
import struct
import subprocess
import sys
import zlib


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def synthetic():
    root = b"hsqs" + bytes(4092)
    name = b"OmegaPI-" + hashlib.sha256(root).hexdigest()[:16].encode() + b"-000001"
    raw = b"ARM-free MIPS test fixture" * 120000
    body = bytearray(lzma.compress(raw, format=lzma.FORMAT_ALONE))
    body[5:13] = struct.pack("<Q", len(raw))
    body.extend(b"\xaa" * 32768)
    return root, encode(name, body)


def encode(name, body):
    data = bytearray(
        struct.pack(
            ">7I4B32s",
            0x27051956,
            0,
            0,
            len(body),
            0x80000000,
            0x80100000,
            zlib.crc32(body),
            5,
            5,
            2,
            3,
            name,
        )
    )
    struct.pack_into(">I", data, 4, zlib.crc32(data))
    return data + body


def build_disk(path, part, gpt):
    first = 2048
    length = part.stat().st_size // 512
    count = first + length + 2048
    mbr = bytearray(512)
    mbr[450] = 0xEE if gpt else 0x83
    struct.pack_into("<II", mbr, 454, 1 if gpt else first, count - 1 if gpt else length)
    mbr[510:512] = b"\x55\xaa"
    with path.open("wb") as f:
        f.truncate(512 * count)
        f.write(mbr)
        if gpt:
            entries = bytearray(128 * 128)
            entries[:16] = bytes.fromhex("a2a0d0ebe5b9334487c068b6b72699c7")
            struct.pack_into("<QQ", entries, 32, first, first + length - 1)
            h = bytearray(
                struct.pack(
                    "<8s4I4Q16sQ3I",
                    b"EFI PART",
                    65536,
                    92,
                    0,
                    0,
                    1,
                    count - 1,
                    34,
                    count - 34,
                    bytes(16),
                    2,
                    128,
                    128,
                    zlib.crc32(entries),
                )
            )
            struct.pack_into("<I", h, 16, zlib.crc32(h))
            f.write(h)
            f.seek(1024)
            f.write(entries)
        f.seek(first * 512)
        with part.open("rb") as src:
            shutil.copyfileobj(src, f)


def test(tmp, root, image):
    exe = tmp / "host"
    run(
        "cc",
        "-std=c99",
        "-O2",
        "-Wall",
        "-Werror",
        "-Wextra",
        "host.c",
        "reader.c",
        "-o",
        exe,
    )
    folder = tmp / "content/omegapi-bookworm"
    folder.mkdir(parents=True)
    squash = folder / ("debian12-" + hashlib.sha256(root).hexdigest()[:16] + ".sqfs")
    squash.write_bytes(root)
    kernel = folder / "omega.uimg"
    kernel.write_bytes(image)
    part = tmp / "part.img"
    disk = tmp / "card.img"

    def expect(rc, block=4096, gpt=True, fresh=True):
        if fresh:
            run(
                "mkfs.ext4",
                "-q",
                "-m",
                "0",
                "-F",
                "-b",
                str(block),
                "-d",
                folder.parent,
                part,
                str(96 * 1024**2 // block),
                stdout=subprocess.DEVNULL,
            )
            build_disk(disk, part, gpt)
        ret = subprocess.run([exe, disk, kernel], check=False)
        if ret.returncode != rc:
            raise RuntimeError(f"Expected {rc}, got {ret.returncode}")

    for block in (1024, 2048, 4096):
        expect(0, block, False)
        expect(0, block, True)

    def flip(offset):
        with disk.open("r+b") as f:
            f.seek(offset)
            value = f.read(1)[0]
            f.seek(offset)
            f.write(bytes([value ^ 1]))

    for offset, status in [
        (512 + 16, 1),
        (1024 + 37, 1),
        (2048 * 512 + 1024 + 56, 2),
        (2048 * 512 + 1024 + 58, 2),
    ]:
        flip(offset)
        expect(status, fresh=False)
        flip(offset)
    bad = bytearray(image)
    bad[-1] ^= 1
    kernel.write_bytes(bad)
    expect(9)
    bad[16] ^= 1
    kernel.write_bytes(bad)
    expect(6)
    kernel.write_bytes(image)
    squash.unlink()
    expect(7)
    kernel.unlink()
    expect(5)
    kernel.symlink_to("missing")
    expect(5)
    print("All SD reader checks passed")


if __name__ == "__main__":
    files = tuple(Path(arg).read_bytes() for arg in sys.argv[1:])
    with TemporaryDirectory() as tmp:
        test(Path(tmp), *(files or synthetic()))
