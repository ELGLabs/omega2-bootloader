#!/bin/sh
# Compile only the read-only SD reader. This is not a bootloader image.
set -eu
cd "$(dirname "$0")"
prefix=${CROSS_COMPILE:-mipsel-linux-gnu-}
out=${1:-../build}
mkdir -p "$out"
"${prefix}gcc" -DOMEGA_RAM_PROBE -Os -G0 -mips32r2 -mabi=32 -msoft-float -mno-abicalls \
    -fno-pic -no-pie -fno-stack-protector -ffreestanding -nostdlib -static \
    -Wall -Wextra -Werror -Wl,--build-id=none,-T,ram.ld \
    entry.c msdc.c reader.c -o "$out/sd-read.elf"
"${prefix}objcopy" -O binary -j .text "$out/sd-read.elf" "$out/sd-read.bin"
"${prefix}readelf" -h "$out/sd-read.elf" | grep 'Entry point'
wc -c "$out/sd-read.bin"
