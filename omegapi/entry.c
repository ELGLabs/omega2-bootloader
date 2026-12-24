/* SPDX-License-Identifier: GPL-2.0-only */
#include "boot.h"

/* Runs under either the vendor monitor as a RAM diagnostic or the fork.
 * Return to the monitor for bootm. No persistent environment modifications.
 */
__attribute__((section(".text.omega_entry")))
int omega_entry(void)
{
	struct omega_fs *fs = (struct omega_fs *)0x81800000U;
	int status = omega_sd_init(&fs->capacity);
	if (!status)
		status = omega_load(fs, (octet *)KERNEL_ADDRESS);
	omega_sd_finish();
	return status;
}
