#!/bin/bash
# Test the reader, check both MIPS artifacts, leave the source tree intact.
set -euo pipefail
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
make CROSS_COMPILE=mipsel-linux-gnu- -j1 >"$root/build/compile.log" 2>&1 || {
    tail -40 "$root/build/compile.log"
    exit 1
}
size=$(stat -c %s uboot.bin)
[[ "$size" -gt 131072 && "$size" -le $((0x30000)) ]]
grep -q ' T omega_entry$' System.map
grep -q ' T omega_load$' System.map
grep -q ' T omega_read_sector$' System.map
mipsel-linux-gnu-readelf -h u-boot | grep -q 'little endian'
mipsel-linux-gnu-readelf -h u-boot | grep -q '0xbc000000'
cp uboot.bin "$root/build/uboot-experimental.bin"
cp System.map "$root/build/"
echo "Experimental SPI build $size / 196608 bytes"
cd "$root/build"
sha256sum sd-read.bin uboot-experimental.bin > SHA256SUMS
cat SHA256SUMS
