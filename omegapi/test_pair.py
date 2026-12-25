#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run the optional pinned monitor build on disposable extroot-like media."""

import hashlib
import struct
import sys
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory

import test_monitor as monitor
from pair import check_pair
from test import build_disk, run, synthetic


def different_header(image):
    # Change only the timestamp, then update the legacy header CRC.
    changed = bytearray(image)
    changed[8] ^= 1
    changed[4:8] = bytes(4)
    struct.pack_into(">I", changed, 4, zlib.crc32(changed[:64]))
    return bytes(changed)


def main():
    if len(sys.argv) not in (1, 3):
        sys.exit("Expected either no arguments or a matching root and kernel")
    root, kernel = (
        synthetic()
        if len(sys.argv) == 1
        else (Path(arg).read_bytes() for arg in sys.argv[1:])
    )
    kernel = bytes(kernel)
    ident, _, _ = check_pair(root, kernel)
    assert hashlib.sha256(root).hexdigest().startswith(ident)
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        content = path / "content/omegapi-bookworm"
        content.mkdir(parents=True)
        root_file = content / f"debian12-{ident}.sqfs"
        kernel_file = content / f"omega-{ident}.uimg"
        default = content / "omega.uimg"
        root_file.write_bytes(root)
        kernel_file.write_bytes(kernel)
        default.write_bytes(different_header(kernel))
        part = path / "ext4"
        disk = path / "card"

        def card(pending=True, error=False):
            run(
                "mkfs.ext4",
                "-q",
                "-m",
                "0",
                "-F",
                "-b",
                "4096",
                "-d",
                content.parent,
                part,
                "24576",
            )
            build_disk(disk, part, True)
            media = bytearray(disk.read_bytes())
            sb = 2048 * 512 + 1024
            if pending:
                media[sb + 96] |= 4
            if error:
                media[sb + 58] |= 2
            return media

        # The generic build still rejects a pending journal.
        if (monitor.BUILD / "System.map").is_file():
            monitor.exercise(
                *monitor.relocated(), card(), kernel, "generic-pending", ["spi"]
            )
        run("./build.sh", "--pair", root_file, kernel_file)
        monitor.BUILD = monitor.BUILD / "paired"
        binary = monitor.relocated()

        def check(scenario, expected, **options):
            monitor.exercise(*binary, card(**options), kernel, scenario, expected)

        check("button", ["menu"])
        check("64MiB", ["spi"])
        check("timeout", ["spi"])
        check("errors", ["spi"], error=True)
        check("paired-pending", ["sd", "linux"])
        check("paired-clean", ["sd", "linux"], pending=False)
        check("bootm-returned", ["sd", "spi"])
        kernel_file.write_bytes(different_header(kernel))
        check("other-kernel-same-root", ["spi"])
        kernel_file.unlink()
        default.write_bytes(kernel)
        check("versioned-missing", ["spi"])
        kernel_file.write_bytes(kernel)
        root_file.unlink()
        check("root-missing", ["spi"])
        bad_root = bytearray(root)
        bad_root[-1] ^= 1
        try:
            check_pair(bad_root, kernel)
        except ValueError:
            pass
        else:
            raise RuntimeError("Mismatched build accepted")
        print("Pinned monitor checks passed")


if __name__ == "__main__":
    main()
