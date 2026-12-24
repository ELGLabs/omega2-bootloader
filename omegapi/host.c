/* SPDX-License-Identifier: GPL-2.0-only */
#include <stdio.h>
#include <string.h>
#include "boot.h"
static FILE *disk;
static struct omega_fs fs;
static octet image[MAX_IMAGE];
int omega_read_sector(word lba, octet *out)
{
	if (lba >= fs.capacity || fseek(disk, 512L*lba, SEEK_SET))
		return -1;
	return fread(out, 1, 512, disk) == 512 ? 0 : -1;
}

int main(int argc, char **argv)
{
	int rc;
	long size;
	if (argc < 2 || !(disk = fopen(argv[1], "rb")) || fseek(disk, 0, SEEK_END))
		return 100;
	size = ftell(disk);
	if (size < 512 || size % 512 || size / 512 >= 0xffffffffL)
		return 101;
	fs.capacity = size / 512;
	rc = omega_load(&fs, image);
	fclose(disk);
	if (!rc && argc == 3) {
		FILE *expected = fopen(argv[2], "rb");
		int c;
		word i = 0;
		if (!expected)
			return 102;
		while ((c = fgetc(expected)) != EOF)
			if (i >= sizeof(image) || c != image[i++])
				return 103;
		fclose(expected);
	}
	printf("SD reader result %d\n", rc);
	return rc;
}
