# OmegaPI SD-first boot for the 128 MiB Onion Omega2 family

This fork of [Onion's monitor](https://github.com/OnionIoT/omega2-bootloader) adds an experimental read-only SD boot path for [OmegaPI Debian 12](https://github.com/ELGLabs/OmegaPI). The normal power-on branch checks SD first and hands the verified uImage to the existing `bootm`. A held SW_RST at power-up still enters Onion's original menu. Missing, incompatible or damaged boot files detected by the loader fall through to the existing SPI system. This does not roll back a kernel which has already started.

**Do not install this build in SPI flash for a trial.** Building this fork or running the RAM diagnostic leaves the installed bootloader unchanged. Changing the actual board's standalone power-on default requires a separate, high-risk bootloader installation. A failed bootloader can also take away serial and web recovery. Keep an externally verified SPI backup and a tested physical recovery path.

## Boot media

Use a trusted SDHC or SDXC card. The generic build requires a clean, unencrypted ext4 filesystem on the first GPT or MBR partition with extents and 1, 2 or 4 KiB blocks. No partition resizing, journal replay or filesystem repair takes place. This reader uses 32-bit sector addresses and conventional ext4 group descriptors. It rejects unsupported features, sparse kernels, links and directories larger than 256 KiB. The only paths examined are in `/omegapi-bookworm/` at the partition root.

| File | Meaning |
| --- | --- |
| `omega.uimg` | Unmodified OmegaPI hardware uImage from the same build as the SquashFS |
| `debian12-<id>.sqfs` | Debian root image, where `<id>` is the first 16 lowercase hex characters of the file's SHA-256 |

The legacy uImage name field uses `OmegaPI-<id>-<blocks>`, with six hex digits for the number of 4096-byte root blocks. The loader checks header and kernel CRCs, architecture, LZMA parameters and RAM ranges, then confirms the root file's type, size and SquashFS magic. The initramfs checks the complete root payload before starting Debian. These checks detect accidental corruption. They do not authenticate untrusted media. The default Debian console is for physically controlled lab use.

## Build and check

On Debian Bookworm, install `build-essential gcc-mipsel-linux-gnu libc6-dev-mipsel-cross binutils-mipsel-linux-gnu python3 bc xxd e2fsprogs file zlib1g-dev`. Run from the checkout root.

```sh
./omegapi/build.sh
# Optionally exercise the reader on real, paired OmegaPI artifacts.
(cd omegapi && python3 test.py /path/debian12-mipsel.sqfs /path/omega2s-7.4-ram.uImage)
```

The build operates on a disposable source copy. It runs positive and negative ext4 tests, compiles the diagnostic and the full monitor and enforces the board's 192 KiB boot partition ceiling. The upstream vendor sources emit warnings with modern GCC. A successful build is not certification of early DRAM initialization or flash boot. CI publishes only the RAM diagnostic and its corresponding source.

## Select a versioned Debian pair at build time

To target an existing OmegaPI boot set by its ID, build a separate monitor with the trusted local SquashFS and uImage as inputs. The two files must be from the same build.

```sh
./omegapi/build.sh --pair /path/debian12-mipsel.sqfs /path/omega2s-7.4-ram.uImage
cat build/paired/monitor-pair.h
```

This experimental build stores the 16-digit root ID, complete kernel size and CRC in the monitor. It looks for `omega-<id>.uimg` and `debian12-<id>.sqfs` in `/omegapi-bookworm/`. A missing, changed or mismatched kernel returns to the original SPI path. It never selects an older unversioned kernel by accident. A different Debian pair requires a new monitor build. The original menu remains accessible with SW_RST.

The explicit pair allows an otherwise clean, journalled ext4 volume with the recovery flag left on by OpenWrt. The reader uses only the existing on-disk view. It does not replay or edit the journal. It rejects a filesystem marked with errors. The default generic build keeps the stricter clean-journal requirement. CRCs protect against accidental changes only. Continue to use trusted media and keep the local console private.

The output under `build/paired/` is for evaluation. Building and emulating it require no physical board, and no installation step is included. For a board with UART as its only recovery method, keep the original bootloader and use the RAM diagnostic.

## Run the MIPS diagnostic in a hardware model

On Debian Bookworm with `python3-unicorn python3-distutils python3-pkg-resources` installed, run the following after building.

```sh
cd omegapi
python3 test_mips.py
python3 test_monitor.py
python3 test_pair.py
python3 test_relocation.py
python3 test_relocation.py ../build/paired
# Optional real image pair from the same OmegaPI build
python3 test_mips.py ../build/sd-read.bin /path/debian12-mipsel.sqfs /path/omega2s-7.4-ram.uImage
python3 test_monitor.py /path/debian12-mipsel.sqfs /path/omega2s-7.4-ram.uImage
python3 test_pair.py /path/debian12-mipsel.sqfs /path/omega2s-7.4-ram.uImage
```

The test runs the compiled RAM diagnostic in a MIPS32 emulator, supplies a simulated SDHC controller backed by a disposable GPT/ext4 disk, and checks the kernel in RAM byte for byte. It models a command timeout, an unsupported standard-capacity card, missing FIFO data and a data CRC error. Each case must return to the monitor and restore the system control registers. A simulated controller cannot establish physical signal integrity, clock timing or reliable power-on operation on a particular board.

The second test executes the compiled monitor from the reset-button decision in `board_init_r`. It models the relocated memory, ABI state, timer, SD controller, console, allocator and empty environment. It checks that SW_RST reaches the menu, that a 64 MiB board skips SD, and that an SD timeout, invalid card or returned SD `bootm` reaches the original SPI address. For a valid boot set, it runs the monitor's own SD reader, `bootm`, CRC checks and LZMA decoder. The emulator stops at the Linux entry point, compares every decompressed byte with the host decoder and checks the memory argument. It stops before a real SPI read on fallback.

The third test builds a pinned monitor, boots it on clean and pending-journal media, and checks that a changed kernel with the same root ID and valid uImage checksums is rejected. It also exercises a missing versioned file with an older default image present, a missing root and the recovery menu.

The relocation test starts at the reset vector for both builds. It fills the destination with nonzero bytes, checks the relocated global offset table and BSS, and follows the live global data pointer through the reset-button decision. A held button must reach the command line through option 1. A normal startup must reach the SD reader. Attempted SPI writes or environment saves fail the test.

The model substitutes register values for privileged CPU operations and simulates the memory and peripheral responses. It cannot verify electrical timing, physical DRAM initialization or a board's ability to start from SPI.

## RAM diagnostic

The separate `build/sd-read.bin` is a MIPS32r2 function linked at `0xa1000000`, called with the original monitor in RAM. It uses scratch RAM at `0x81800000`, loads the validated kernel at `0x82000000`, then returns. The operator or host must confirm the loaded CRC before calling `bootm`. This probe never updates the environment, MCU or flash. Do not substitute the SPI binary for the diagnostic.

The [OmegaPI serial helper](https://github.com/ELGLabs/OmegaPI/blob/main/docs/boot.md#optional-sd-kernel) supplies an optional 16-digit root ID as the sole argument after the RAM address. In that paired RAM mode, the diagnostic searches for `omega-<id>.uimg` first and tries `omega.uimg` if absent. The uImage header must reference the requested root. This lets a new pair coexist with the old one.

When given this explicit ID, the RAM probe permits `needs_recovery` on an otherwise clean, journalled ext4 volume. It reads only the on-disk view, as Linux does with `ro,noload`. The host must compare the entire RAM image with its local CRC before booting it. The diagnostic neither replays the journal nor clears that flag. Inconsistent metadata can still prevent loading. The generic monitor and a diagnostic without the argument both reject a pending journal.

| Return code, decimal | Meaning |
| --- | --- |
| 0 | Valid kernel in RAM and matching root file found |
| 1–3 | Partition, superblock or root inode rejected |
| 4–5 | Directory or uImage missing or unsupported |
| 6–7 | Bad uImage header or mismatched root |
| 8–9 | Kernel read failure or payload CRC mismatch |
| 10–12 | Controller reset, FIFO or clock |
| 13–16 | SD card initialization |
| 17–21 | Card identity, capacity, selection or transfer clock |
| 22–23 | Malformed host ID or a different kernel/root pair |
| 24 | Pinned monitor size or full-image CRC differs |

The new reader uses single-sector PIO on a one-bit 12 MHz bus. It follows the [Linux MTK controller definitions](https://github.com/torvalds/linux/blob/master/drivers/mmc/host/mtk-sd.c) and [ext4 format documentation](https://www.kernel.org/doc/html/latest/filesystems/ext4/). It does not link the separate legacy vendor MSDC implementation. The new code is GPL-2.0-only. Original files retain their licenses.

---

## Original Onion project notes

# U-Boot for Onion Omega2

## SETUP BUILD ENVIRONMENT

```
sh setup_env.sh
```

Part of the setup is unpacking the MTK built tool. These tools require 32bit gcc libs.

## MORE INFO

* Version changelog: [OMEGA2-CHANGELOG.md](./OMEGA2-CHANGELOG.md)
* Repository of Released Bootloader Binaries: http://repo.onioniot.com/omega2/bootloader/
* Instructions on flashing bootloader binary to Omega2 device: http://docs.onion.io/omega2-docs/Web-Recovery-flash-bootloader.html


## MEMORY MAPS AND BOARD CONFIGURATION
SoC spaicifc configuration are located in `/include/configs/rt2880.h`.
Web recovery tool can be configured with:
```
#define CONFIG_SERVERIP 192.168.8.1
#define CONFIG_IPADDR   192.168.8.8
#define CONFIG_ETHADDR "00:AA:BB:CC:DD:10"
```
Max uboot upload size can be configured with:
```
#define WEBFAILSAFE_UPLOAD_UBOOT_SIZE_IN_BYTES		( 1024 * 1024 )
```


## NOTE THAT YOU NEED A WIRE
(Only applies to early Omega2 sample firmware)
You need a wire connecting 3.3V pin and 2.5V pin to make the following code getting the WPS button state work
```
val=RALINK_REG(0xb0000624);
```

NOTE ON UBOOT PARTITION SIZE

In case you Omega2 already has a loader installed that supports only upto 128K in web update please switch off some functionality in config.mk that takes up lots of space, for example RALINK_EHCI and/or RALINK_OHCI (except the web update functionality obviously) in order to keep the size withing the limits, compile the limited functionality executable and burn that.

As this version supports up to 192k (don't push the limits) then you will be able to burn the whole complete thing as it is, usually >170k in size. Credits to Zheng Han for coming up with this procedure.


FILENAMES OF IMAGES

The usual name by convention for firmware images is
```
root_uImage
```

Support for files produced by the de facto official buildroot environment exist that will allow you to burn files without renaming them, provided they are named
```
lede-ramips-mt7688-Omega2-squashfs-sysupgrade.bin
```

The latter depends on USB support working perfectly always and that might prove an overconfident assumption. For more on that, see below


CAVEATS ABOUT USING USB STORAGE DEVICES

USB support in the current version is a bit temperamental, so USB sticks are supported at what the USB spec calls "High Speed" ("maximum transfer rate of 480 Mbit/s"), which is on the slower side of today's expectations, so be patient. Furthermore, after testing different sticks from different bottom shelf Chinese manufactures, it was revealed that not all (even Chinese brand name) work as expected. The general rule of thumb would be, keep it simple, the more complicated the USB storage device is, that is, more additional functionality your "U-Disk" has, the higher the chances something might go wrong. With this particular HUB controller timing issues such as communication timeouts, could be observed in the current version of the code that may cropping up in certain situations.


MISCELLANEOUS WEIRDNESS

Sometimes burning stalls and the process hangs. Oddly enough, the only common denominator seems to be the presence of symbol '6' in the string representation of the size of the executable. Thank GOD, it's not '666' :) If that happens to you, don't panic. Just add (or remove) some unimportant functionality, such as printouts for example, that will change the size, and chances are the process of burning will proceed as expected.  
