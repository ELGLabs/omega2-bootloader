ENTRY(omega_entry)
SECTIONS {
    . = 0xa1000000;
    .text : { KEEP(*(.text.omega_entry)) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    .bss : { *(.bss*) }
    /DISCARD/ : { *(.reginfo) *(.MIPS.abiflags) *(.comment) *(.note*) *(.pdr*) }
}
ASSERT(SIZEOF(.text) <= 16384, "SD diagnostic too large")
ASSERT(SIZEOF(.data) == 0 && SIZEOF(.bss) == 0, "No global storage in RAM code")
