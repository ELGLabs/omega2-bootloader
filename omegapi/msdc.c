/* SPDX-License-Identifier: GPL-2.0-only
 * MT7688 MSDC, 48 MHz clock, 3.3 V SDHC/SDXC cards only.
 * Single-block, one-bit PIO. No DMA, writes, voltage switching or tuning.
 * Register definitions follow Linux drivers/mmc/host/mtk-sd.c.
 */
#include "boot.h"
#define REG(a) (*(volatile word *)(a))
#define SYS(a) REG(0xb0000000U + (a))
#define SD(a) REG(0xb0130000U + (a))
#define CFG SD(0)
#define IRQ SD(0xc)
#define FIFO SD(0x14)
#define RESPONSE SD(0x40)
#define BIT(n) (1U << (n))
#define READY BIT(8)
#define CMD_ERR (BIT(9) | BIT(10))
#define DONE BIT(12)
#define DATA_ERR (BIT(14) | BIT(15))
#define R1 1
#define R2 2
#define R3 3
#define R1B 7

/* Keep a bounded wait even if the controller clock is absent. */
static word ticks(void)
{
	word n;
	__asm__ volatile("mfc0 %0,$9" : "=r"(n));
	return n;
}

static void delay_ms(word ms)
{
	word start = ticks();
	while ((word)(ticks() - start) < ms * 290000U)
		;
}

static int wait_mask(volatile word *reg, word mask, word bits)
{
	word start = ticks();
	while ((*reg & mask) != bits)
		if ((word)(ticks() - start) > 58000000U)
			return -1;
	return 0;
}

static int clock_div(word div)
{
	CFG &= ~BIT(1);
	CFG = (CFG & ~0x3ff00U) | (div << 8) | BIT(3) | 1;
	if (wait_mask(&CFG, BIT(7), BIT(7)))
		return -1;
	CFG |= BIT(1);
	return 0;
}

static int command(word op, word arg, word response)
{
	word flags, start, code = op | (response << 7);
	if (wait_mask(&SD(0x3c), 3, 0))
		return -1;
	if (op == 17) {
		code |= BIT(11) | (512U << 16);
		SD(0x50) = 1;
	}
	IRQ = IRQ;
	SD(0x38) = arg;
	SD(0x34) = code;
	start = ticks();
	do {
		flags = IRQ;
		if (flags & CMD_ERR)
			return -1;
		if ((word)(ticks() - start) > 58000000U)
			return -1;
	} while (!(flags & READY));
	IRQ = READY;
	return 0;
}

/* The caller owns the scratch region starting 24 MiB into DRAM.
 * Keep these registers in a separate slot after the struct omega_fs. */
#define SAVED ((volatile word *)0x81802000U)
int omega_sd_init(word *capacity)
{
	word i, rca, csize;
	SAVED[0] = SYS(0x60);
	SAVED[1] = SYS(0x3c);
	SAVED[2] = SYS(0x30);
	SAVED[3] = SYS(0x34);
	SYS(0x3c) |= 0x1e0000U;  /* EPHY1-4 pads to digital */
	SYS(0x60) &= ~0xc00U;   /* SD mode */
	SYS(0x30) |= BIT(30);
	SYS(0x34) |= BIT(30);
	delay_ms(1);
	SYS(0x34) &= ~BIT(30);
	delay_ms(2);
	CFG |= 3;
	CFG |= BIT(2);
	if (wait_mask(&CFG, BIT(2), 0))
		return 10;
	SD(0x10) = 0;
	IRQ = IRQ;
	FIFO = BIT(31);
	if (wait_mask(&FIFO, BIT(31), 0))
		return 11;
	SD(0xec) = 0;
	SD(4) = 0;
	SD(0x30) = (0x40U << 24) | BIT(19);
	if (clock_div(30)) /* 48 MHz / (4 * 30) */
		return 12;
	delay_ms(10);
	if (command(0, 0, 0))
		return 13;
	delay_ms(2);
	if (command(8, 0x1aa, R1) || (RESPONSE & 0xfff) != 0x1aa)
		return 14;
	for (i = 0; i < 100; i++) {
		if (command(55, 0, R1) || command(41, 0x40ff8000, R3))
			return 15;
		if (RESPONSE & BIT(31))
			break;
		delay_ms(15);
	}
	if (i == 100 || !(RESPONSE & BIT(30)))
		return 16;
	if (command(2, 0, R2) || command(3, 0, R1))
		return 17;
	rca = RESPONSE & 0xffff0000U;
	if (!rca || command(9, rca, R2) || (SD(0x4c) >> 30) != 1)
		return 18;
	csize = ((SD(0x48) & 63) << 16) | (SD(0x44) >> 16);
	if (csize >= 0x3fffffU)
		return 19;
	*capacity = (csize + 1) << 10;
	if (command(7, rca, R1B) || command(13, rca, R1) ||
	    ((RESPONSE >> 9) & 15) != 4)
		return 20;
	return clock_div(1) ? 21 : 0; /* 12 MHz */
}

int omega_read_sector(word lba, octet *out)
{
	word n = 0, start, data, available;
	if ((FIFO & 255) || command(17, lba, R1) || (RESPONSE & 0xfdffe008U))
		return -1;
	start = ticks();
	while (n < 512) {
		if ((IRQ & DATA_ERR) || (word)(ticks() - start) > 58000000U)
			return -1;
		available = FIFO & 255;
		while (available >= 4 && n < 512) {
			data = SD(0x1c);
			out[n++] = data;
			out[n++] = data >> 8;
			out[n++] = data >> 16;
			out[n++] = data >> 24;
			available -= 4;
		}
	}
	if (wait_mask(&IRQ, DONE, DONE) || (IRQ & DATA_ERR))
		return -1;
	IRQ = DONE;
	return 0;
}

void omega_sd_finish(void)
{
	SD(0x10) = 0;
	CFG &= ~BIT(1);
	SYS(0x34) |= BIT(30);
	SYS(0x34) = SAVED[3];
	SYS(0x30) = SAVED[2];
	SYS(0x60) = SAVED[0];
	SYS(0x3c) = SAVED[1];
	__asm__ volatile ("sync" ::: "memory");
}
