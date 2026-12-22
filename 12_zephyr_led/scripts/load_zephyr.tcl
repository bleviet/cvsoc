# load_zephyr.tcl — put Zephyr into the DDR3 and point the CPU at it.
#
# Used by 'make flash' and 'make debug', after common/openocd/hps_restart.tcl
# (HPS_OPENOCD in common/make/quartus-version.mk loads that).

proc zephyr_load { image } {
    # U-Boot on the SD card sets up the DDR3; the HPS is halted right after that.
    hps_restart ddr3

    # Zephyr is linked to address 0. Show the DDR3 there instead of the boot ROM:
    # start of the DDR3 range (MPU filter), and the L3 remap register. Bits 3 and 4
    # of that register also open the bridges to the FPGA, once out of reset.
    mww 0xFFFEC040 0x0
    mww 0xFFD0501C 0x0
    mww 0xFF800000 0x18

    # U-Boot had no time to release the GPIO blocks (bits 25 to 27), which the
    # buttons need. A reset pulse on the watchdog (bit 6) turns it off.
    set permodrst [read_memory 0xFFD05014 32 1]
    mww 0xFFD05014 [expr { $permodrst | 0x40 }]
    mww 0xFFD05014 [expr { $permodrst & ~0x0E000040 }]

    load_image $image 0x0 bin
    reg pc 0x0
}
