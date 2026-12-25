/* SPDX-License-Identifier: GPL-2.0-only
 * Read one OmegaPI boot set from partition one, without mounting, repairing
 * or writing anything. See the kernel's Documentation/filesystems/ext4/.
 * File system integers are little-endian. Legacy uImage fields are big-endian.
 */
#include "boot.h"

#define BAD 0xffffffffU
#define DIR 0x4000
#define FILE_REG 0x8000
#define EXTENTS 0x80000

struct inode {
	word size;
	octet root[60];
};

static word le16(const octet *b)
{
	return b[0] | (b[1] << 8);
}

static word le32(const octet *b)
{
	return le16(b) | (le16(b + 2) << 16);
}

static word be32(const octet *b)
{
	return (word)b[0] << 24 | (word)b[1] << 16 | b[2] << 8 | b[3];
}

static int same(const octet *a, const char *b, word n)
{
	while (n--)
		if (*a++ != (octet)*b++)
			return 0;
	return 1;
}

static void copy(octet *to, const octet *from, word n)
{
	while (n--)
		*to++ = *from++;
}

static word crc(word state, const octet *data, word n)
{
	word i;
	while (n--) {
		state ^= *data++;
		for (i = 0; i < 8; i++)
			state = (state >> 1) ^ ((0U - (state & 1)) & 0xedb88320U);
	}
	return state;
}

static int partition(struct omega_fs *fs)
{
	octet *b = fs->sector;
	word first, last, i, sum, expected, n, backup, lo, hi;
	if (fs->capacity < 4096 || omega_read_sector(0, b) ||
	    le16(b + 510) != 0xaa55)
		return -1;
	if (b[450] == 0x83) {
		fs->first = le32(b + 454);
		fs->count = le32(b + 458);
	} else if (b[450] == 0xee) {
		if (omega_read_sector(1, b) || !same(b, "EFI PART", 8) ||
		    le32(b + 8) != 0x10000 || le32(b + 12) != 92 ||
		    le32(b + 24) != 1 || le32(b + 28) ||
		    le32(b + 36) || le32(b + 44) || le32(b + 52) ||
		    le32(b + 72) != 2 || le32(b + 76) || le32(b + 84) != 128)
			return -1;
		expected = le32(b + 16);
		for (i = 16; i < 20; ++i)
			b[i] = 0;
		if (~crc(BAD, b, 92) != expected)
			return -1;
		backup = le32(b + 32);
		lo = le32(b + 40);
		hi = le32(b + 48);
		n = le32(b + 80);
		expected = le32(b + 88);
		if (n < 4 || n > 256 || n % 4 || lo < 2 + n/4 ||
		    hi < lo || hi >= backup || backup >= fs->capacity)
			return -1;
		sum = BAD;
		first = last = 0;
		for (i = 0; i < n/4; ++i) {
			if (omega_read_sector(2 + i, b))
				return -1;
			if (!i) {
				/* Linux filesystem data or Microsoft basic data.
				 * Commodity cards frequently use the latter for ext4.
				 */
				if (!same(b, "\xaf\x3d\xc6\x0f\x83\x84\x72\x47"
					     "\x8e\x79\x3d\x69\xd8\x47\x7d\xe4", 16) &&
				    !same(b, "\xa2\xa0\xd0\xeb\xe5\xb9\x33\x44"
					     "\x87\xc0\x68\xb6\xb7\x26\x99\xc7", 16))
					return -1;
				first = le32(b + 32);
				last = le32(b + 40);
				if (le32(b + 36) || le32(b + 44) || first < lo ||
				    last < first || last > hi)
					return -1;
			}
			sum = crc(sum, b, 512);
		}
		if (~sum != expected)
			return -1;
		fs->first = first;
		fs->count = last - first + 1;
	} else {
		return -1;
	}
	fs->cache_sector = BAD;
	return fs->first && fs->first < fs->capacity &&
	       fs->count >= 2048 && fs->count <= fs->capacity - fs->first ? 0 : -1;
}

/* Cache single sectors for the superblock, group descriptors and inodes.
 * All reads below this point are relative to the ext4 partition.
 */
static const octet *sector(struct omega_fs *fs, word lba)
{
	if (lba >= fs->count)
		return 0;
	if (lba != fs->cache_sector) {
		fs->cache_sector = BAD;
		if (omega_read_sector(fs->first + lba, fs->sector))
			return 0;
		fs->cache_sector = lba;
	}
	return fs->sector;
}

static int superblock(struct omega_fs *fs)
{
	const octet *s = sector(fs, 2);
	word incompat, ro, shift, group, desc_per_block;
	if (!s || le16(s + 56) != 0xef53 || le16(s + 58) != 1)
		return -1;
	shift = le32(s + 24);
	incompat = le32(s + 96);
	ro = le32(s + 100);
#if defined(OMEGA_RAM_PROBE) || defined(OMEGA_DEFAULT_ID)
	/* An explicitly paired reader mirrors Linux ro,noload.
	 * This is a local variable, never an update to the card. Only accept
	 * the recovery flag on a journalled, otherwise clean filesystem.
	 * The generic monitor still requires a clean journal.
	 */
	if (fs->requested_id && (le32(s + 92) & 4U))
		incompat &= ~4U;
#endif
	/* Reject journal recovery, meta_bg, encrypted/inline data, bigalloc
	 * and unknown features. No journal replay in the bootloader.
	 */
	if (shift > 2 || le32(s + 28) != shift ||
	    (incompat & ~0x2c2U) || (incompat & 0x42) != 0x42 ||
	    (ro & ~0x47bU) || le32(s + 336))
		return -1;
	fs->block_size = 1024U << shift;
	fs->blocks = le32(s + 4);
	fs->inode_size = le16(s + 88);
	fs->inodes = le32(s);
	fs->per_group = le32(s + 40);
	fs->desc_size = (incompat & 0x80) ? le16(s + 254) : 32;
	group = le32(s + 32);
	desc_per_block = fs->block_size / 64;
	if (fs->blocks < 16 || fs->blocks > fs->count / (fs->block_size / 512) ||
	    le32(s + 20) != (shift == 0) || !group || group > 8 * fs->block_size ||
	    !fs->per_group || fs->per_group > 8 * fs->block_size ||
	    fs->inodes < 2 || (fs->inode_size != 128 && fs->inode_size != 256) ||
	    fs->desc_size != ((incompat & 0x80) ? 64 : 32) ||
	    (fs->inodes - 1) / fs->per_group > (fs->blocks - 1) / group ||
	    (fs->inodes - 1) / fs->per_group > desc_per_block * 65536U)
		return -1;
	return 0;
}

static int inode_read(struct omega_fs *fs, word ino, word type, struct inode *out)
{
	word desc, table, off, block;
	const octet *d;
	if (!ino || ino > fs->inodes)
		return -1;
	ino--;
	desc = (ino / fs->per_group) * fs->desc_size;
	d = sector(fs, (fs->block_size == 1024 ? 4 : fs->block_size / 512) + desc / 512);
	if (!d)
		return -1;
	d += desc % 512;
	table = le32(d + 8);
	if (table < 2 || table >= fs->blocks || (fs->desc_size == 64 && le32(d + 40)))
		return -1;
	off = (ino % fs->per_group) * fs->inode_size;
	block = table + off / fs->block_size;
	if (block >= fs->blocks)
		return -1;
	d = sector(fs, table * (fs->block_size / 512) + off / 512);
	if (!d)
		return -1;
	d += off % 512;
	if ((le16(d) & 0xf000) != type || le32(d + 108) ||
	    !le16(d + 26) || le32(d + 20) ||
	    (le32(d + 32) & (EXTENTS | 0x10000804U)) != EXTENTS)
		return -1;
	out->size = le32(d + 4);
	copy(out->root, d + 40, sizeof(out->root));
	return 0;
}

static int block_read(struct omega_fs *fs, word block, octet *out)
{
	word i, base;
	if (block < 2 || block >= fs->blocks)
		return -1;
	base = block * (fs->block_size / 512);
	for (i = 0; i < fs->block_size; i += 512)
		if (omega_read_sector(fs->first + base + i/512, out + i))
			return -1;
	return 0;
}

static word extent(struct omega_fs *fs, const struct inode *ino, word logical)
{
	const octet *h = ino->root, *e;
	word n, i, start, count, delta, len = sizeof(ino->root);
	word depth = le16(h + 6);
	if (depth > 3)
		return BAD;
	for (;;) {
		n = le16(h + 2);
		if (le16(h) != 0xf30a || le16(h + 6) != depth ||
		    !n || n > le16(h + 4) || le16(h + 4) > (len - 12) / 12)
			return BAD;
		e = h + 12;
		if (logical < le32(e))
			return BAD;
		for (i = 1; i < n && logical >= le32(e + 12); ++i)
			e += 12;
		if (!depth)
			break;
		if (le16(e + 8) || block_read(fs, le32(e + 4), fs->scratch))
			return BAD;
		depth--;
		len = fs->block_size;
		h = fs->scratch;
	}
	count = le16(e + 4);
	start = le32(e + 8);
	delta = logical - le32(e);
	if (le16(e + 6) || !count || count > 32768U || delta >= count ||
	    start < 2 || start >= fs->blocks || count > fs->blocks - start)
		return BAD;
	return start + delta;
}

static word find(struct omega_fs *fs, const struct inode *dir, const char *name, word len)
{
	word pos, off, rec, size, ino;
	const octet *p;
	if (!dir->size || dir->size > (256U << 10) || dir->size % fs->block_size)
		return BAD;
	for (pos = 0; pos < dir->size; pos += fs->block_size) {
		if (block_read(fs, extent(fs, dir, pos / fs->block_size), fs->scratch))
			return BAD;
		for (off = 0; off < fs->block_size; off += rec) {
			if (fs->block_size - off < 8)
				return BAD;
			p = fs->scratch + off;
			ino = le32(p);
			rec = le16(p + 4);
			size = p[6];
			if (rec < 8 + size || rec % 4 || rec > fs->block_size - off)
				return BAD;
			if (ino && size == len && same(p + 8, name, len))
				return ino;
		}
	}
	return BAD;
}

/* The header binds the matching, content-addressed SquashFS filename and
 * size. Linux verifies the entire SquashFS again before mounting it.
 */
static int header(const octet *img, word size, char *root, word *root_size)
{
	word i, n = 0, expanded, entry;
	octet buf[64];
	if (size < 77 || be32(img) != 0x27051956 || be32(img + 12) != size - 64 ||
	    be32(img + 16) != 0x80000000 || be32(img + 28) != 0x05050203 ||
	    !same(img + 32, "OmegaPI-", 8) || img[56] != '-' || img[63])
		return -1;
	copy(buf, img, 64);
	for (i = 4; i < 8; ++i)
		buf[i] = 0;
	if (~crc(BAD, buf, 64) != be32(img + 4))
		return -1;
	expanded = le32(img + 69);
	entry = be32(img + 20);
	if (img[64] != 0x5d || le32(img + 65) != (8U << 20) ||
	    expanded < (2U << 20) || expanded >= MAX_IMAGE || le32(img + 73) ||
	    entry < 0x80000000 || entry - 0x80000000 >= expanded || entry % 4)
		return -1;
	for (i = 40; i < 63; ++i) {
		word c = img[i], val;
		if (i == 56)
			continue;
		if (c >= '0' && c <= '9')
			val = c - '0';
		else if (c >= 'a' && c <= 'f')
			val = c - 'a' + 10;
		else
			return -1;
		if (i < 56)
			root[i - 31] = c;
		else
			n = (n << 4) | val;
	}
	if (!n || n > 16384)
		return -1;
	*root_size = n << 12;
	return 0;
}

int omega_load(struct omega_fs *fs, octet *image)
{
	struct inode dir, kernel, root;
	char name[31];
	word ino, pos, size;
	copy((octet *)name, (const octet *)"debian12-0000000000000000.sqfs", sizeof(name));
	if (partition(fs))
		return 1;
	if (superblock(fs))
		return 2;
	if (inode_read(fs, 2, DIR, &dir))
		return 3;
	ino = find(fs, &dir, "omegapi-bookworm", sizeof("omegapi-bookworm") - 1);
	if (inode_read(fs, ino, DIR, &dir))
		return 4;
#if defined(OMEGA_RAM_PROBE) || defined(OMEGA_DEFAULT_ID)
	if (fs->requested_id) {
		char versioned[sizeof("omega-0000000000000000.uimg")];
		copy((octet *)versioned, (const octet *)"omega-0000000000000000.uimg", sizeof(versioned));
		copy((octet *)versioned + 6, (const octet *)fs->requested_id, 16);
		ino = find(fs, &dir, versioned, sizeof(versioned) - 1);
#ifdef OMEGA_RAM_PROBE
		if (ino == BAD)
			ino = find(fs, &dir, "omega.uimg", sizeof("omega.uimg") - 1);
#endif
	} else
#endif
		ino = find(fs, &dir, "omega.uimg", sizeof("omega.uimg") - 1);
	if (inode_read(fs, ino, FILE_REG, &kernel) ||
	    kernel.size < 77 || kernel.size >= MAX_IMAGE)
		return 5;
#ifdef OMEGA_DEFAULT_ID
	if (kernel.size != OMEGA_DEFAULT_SIZE)
		return 24;
#endif
	if (block_read(fs, extent(fs, &kernel, 0), image) ||
	    header(image, kernel.size, name, &size))
		return 6;
#if defined(OMEGA_RAM_PROBE) || defined(OMEGA_DEFAULT_ID)
	if (fs->requested_id && !same(image + 40, fs->requested_id, 16))
		return 23;
#endif
	ino = find(fs, &dir, name, sizeof(name) - 1);
	if (inode_read(fs, ino, FILE_REG, &root) || root.size != size ||
	    block_read(fs, extent(fs, &root, 0), fs->scratch) ||
	    !same(fs->scratch, "hsqs", 4))
		return 7;
	for (pos = fs->block_size; pos < kernel.size; pos += fs->block_size)
		if (block_read(fs, extent(fs, &kernel, pos / fs->block_size), image + pos))
			return 8;
	if (~crc(BAD, image + 64, kernel.size - 64) != be32(image + 24))
		return 9;
#ifdef OMEGA_DEFAULT_ID
	/* Pin the complete image, including the header, to the local build.
	 * This checks accidental mix-ups, not the identity of the card.
	 */
	if (~crc(BAD, image, kernel.size) != OMEGA_DEFAULT_CRC)
		return 24;
#endif
	return 0;
}
