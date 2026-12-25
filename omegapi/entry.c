/* SPDX-License-Identifier: GPL-2.0-only */
#include "boot.h"

/* Runs under either the vendor monitor as a RAM diagnostic or the fork.
 * Return to the monitor for bootm. No persistent environment modifications.
 */
__attribute__((section(".text.omega_entry")))
#ifdef OMEGA_RAM_PROBE
int omega_entry(int argc, char **argv)
#else
int omega_entry(void)
#endif
{
	struct omega_fs *fs = (struct omega_fs *)0x81800000U;
	int status;
#ifdef OMEGA_RAM_PROBE
	fs->requested_id = 0;
	if (argc == 2 && argv && argv[1]) {
		unsigned int i;
		for (i = 0; i < 16; ++i) {
			unsigned char c = argv[1][i];
			if (!(c >= '0' && c <= '9') && !(c >= 'a' && c <= 'f'))
				return 22;
		}
		if (argv[1][16])
			return 22;
		fs->requested_id = argv[1];
	} else if (argc != 1) {
		return 22;
	}
#elif defined(OMEGA_DEFAULT_ID)
	fs->requested_id = OMEGA_DEFAULT_ID;
#endif
	status = omega_sd_init(&fs->capacity);
	if (!status)
		status = omega_load(fs, (octet *)KERNEL_ADDRESS);
	omega_sd_finish();
	return status;
}
