/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef OMEGA_SD_BOOT_H
#define OMEGA_SD_BOOT_H

typedef unsigned char octet;
typedef unsigned int word;
#define KERNEL_ADDRESS 0x82000000U
#define MAX_IMAGE (16U << 20)
#define MAX_BLOCK 4096U

/* read_sector returns zero for success and writes exactly 512 bytes.
 * The board supplies aligned, caller-owned scratch RAM for these buffers.
 */
struct omega_fs {
	word first, count, capacity;
#if defined(OMEGA_RAM_PROBE) || defined(OMEGA_DEFAULT_ID)
	/* NULL selects the stock filename and a clean filesystem only. */
	const char *requested_id;
#endif
	word blocks, block_size, inode_size, inodes, per_group, desc_size;
	word cache_sector;
	octet scratch[MAX_BLOCK], sector[512];
};

int omega_read_sector(word lba, octet *out);
int omega_sd_init(word *capacity);
int omega_load(struct omega_fs *fs, octet *image);
void omega_sd_finish(void);
#endif
