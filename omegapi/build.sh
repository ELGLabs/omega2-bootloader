#!/bin/bash
# Test the reader, check both MIPS artifacts, leave the source tree intact.
set -euo pipefail
case $# in
    0) ;;
    3) [[ $1 == --pair ]] || exit 2
       squash=$(realpath -s -- "$2")
       kernel=$(realpath -s -- "$3")
       ;;
    *) echo 'Usage: ./omegapi/build.sh [--pair ROOT.sqfs KERNEL.uImage]' >&2; exit 2 ;;
esac
cd "$(dirname "$0")/.."
root=$PWD
mkdir -p "$root/build"
temp=$(mktemp -d)
trap 'test -n "$temp" && rm -r -- "$temp"' EXIT
mkdir "$temp/src"
tar --exclude=.git --exclude=./build -cf - . | tar -C "$temp/src" -xf -
cd "$temp/src"
# Use the original makefsdatac shell fallback in place of the optional JAR.
mv httpd/vendors/yuicompressor-*.jar "$temp/"
(cd omegapi && python3 test.py)
sh omegapi/build-ram.sh "$root/build"
output="$root/build"
if [[ $# == 3 ]]; then
    # Only edit the isolated copy and only after building the standard probe.
    python3 omegapi/pair.py "$squash" "$kernel" >omegapi/monitor-pair.h
    sed -i '/^#define OMEGA_SD_BOOT_H$/a#include "monitor-pair.h"' omegapi/boot.h
    output="$root/build/paired"
    mkdir -p "$output"
    cp omegapi/monitor-pair.h "$output/"
fi
make CROSS_COMPILE=mipsel-linux-gnu- -j1 >"$output/compile.log" 2>&1 || {
    tail -40 "$output/compile.log"
    exit 1
}
size=$(stat -c %s uboot.bin)
[[ "$size" -gt 131072 && "$size" -le $((0x30000)) ]]
grep -q ' T omega_entry$' System.map
grep -q ' T omega_load$' System.map
grep -q ' T omega_read_sector$' System.map
mipsel-linux-gnu-readelf -h u-boot | grep -q 'little endian'
mipsel-linux-gnu-readelf -h u-boot | grep -q '0xbc000000'
# Validate the storage that the relocation loop actually copies and clears.
# The BSS limit must cover common symbols emitted by newer GCC releases.
python3 omegapi/check_layout.py uboot.bin System.map
cp uboot.bin "$output/uboot-experimental.bin"
cp System.map "$output/"
echo "Experimental SPI build $size / 196608 bytes"
cd "$output"
if [[ $# == 3 ]]; then
    sha256sum monitor-pair.h uboot-experimental.bin >SHA256SUMS
else
    sha256sum sd-read.bin uboot-experimental.bin >SHA256SUMS
fi
cat SHA256SUMS
