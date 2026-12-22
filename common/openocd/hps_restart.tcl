# hps_restart.tcl — take over the HPS while it boots, whatever ran on it before.
#
# Load it after 05_hps_led/scripts/de10_nano_hps_ublast2.cfg; HPS_OPENOCD in
# common/make/quartus-version.mk does so.
#
# An SD card in the slot boots U-Boot and Linux. Bare-metal code cannot be loaded
# over a running Linux: its MMU, caches and interrupts are on. So reset the HPS
# (the FPGA keeps its design) and halt it early in its boot:
#   hps_restart now     at once; the clocks are still slow
#   hps_restart clocks  when the boot loader has started the PLLs, so that delay
#                       loops run at normal speed; without an SD card, like "now"
#   hps_restart ddr3    when U-Boot runs from DDR3, so the DDR3 is ready to use;
#                       this needs an SD card with U-Boot

# The system bus, to reach the reset manager without the CPU.
target create fpgasoc.bus mem_ap -dap fpgasoc.dap -ap-num 0
fpgasoc.bus configure -defer-examine
targets fpgasoc.cpu.0

# hps_connect: clear errors of the debug port, power it up, unlock the CPU's
# debug registers (Linux locks them).
proc hps_connect {} {
    catch { fpgasoc.dap dpreg 0x0 0x1f }
    catch { fpgasoc.dap dpreg 0x4 0x50000000 }
    catch { fpgasoc.dap apreg 1 0x0 0x00000002 }
    catch { fpgasoc.dap apreg 1 0x4 0x80110300 }
    catch { fpgasoc.dap apreg 1 0xC 0x00000000 }
}

# hps_clocks_ready: the three PLLs are locked (CLKMGR.INTER) and in use
# (CLKMGR.BYPASS). Reads during the reset can give zeros, so the lock bits count.
proc hps_clocks_ready {} {
    set locked [expr { ([fpgasoc.bus_read 0xFFD04008] & 0x1C0) == 0x1C0 }]
    return [expr { $locked && [fpgasoc.bus_read 0xFFD04004] == 0 }]
}

# hps_in_ddr3: the CPU executes from DDR3 (sample of its program counter).
proc hps_in_ddr3 {} {
    fpgasoc.dap apreg 1 0x4 0x80110084
    set pc [string trim [fpgasoc.dap apreg 1 0xC]]
    return [expr { $pc >= 0x00100000 && $pc < 0x40000000 }]
}

proc fpgasoc.bus_read { address } {
    fpgasoc.bus mem2array words 32 $address 1
    return $words(0)
}

# hps_wait_for: poll a condition for up to 3 seconds. The debug port reports
# errors while the reset is active; they are cleared and ignored.
proc hps_wait_for { condition } {
    for {set i 0} {$i < 60} {incr i} {
        hps_connect
        if { ![catch $condition result] && $result } { return 1 }
        sleep 50
    }
    return 0
}

proc hps_restart { when } {
    poll off
    set found 0
    for {set i 0} {$i < 5 && !$found} {incr i} {
        hps_connect
        set found [expr { ![catch { fpgasoc.bus arp_examine }] }]
    }
    if { !$found } {
        error "The HPS bus hangs. Unplug the power of the board for a few seconds, then program the FPGA again."
    }
    echo "Restarting the HPS (a running Linux ends here)..."
    # RSTMGR.CTRL.SWCOLDRSTREQ. The write never completes: the reset cuts it off,
    # and OpenOCD reports an error that does not matter.
    catch { fpgasoc.bus mww 0xFFD05004 0x1 }
    sleep 10
    if { $when == "clocks" && ![hps_wait_for hps_clocks_ready] } {
        echo "No boot loader started: the program runs slowly without an SD card."
    }
    if { $when == "ddr3" && ![hps_wait_for hps_in_ddr3] } {
        error "The DDR3 is not ready: U-Boot did not start. Put an SD card with U-Boot (Phase 6) into the board."
    }

    set examined 0
    for {set i 0} {$i < 10 && !$examined} {incr i} {
        hps_connect
        if { [catch { fpgasoc.cpu.0 arp_examine } err] } { sleep 50 } else { set examined 1 }
    }
    if { !$examined } {
        error "The HPS does not answer after the reset: $err"
    }
    targets fpgasoc.cpu.0
    catch { cortex_a dbginit }
    halt
    wait_halt 2000
    # The boot loader ran from the same addresses. Turn off the MMU and the caches,
    # and forget what they hold: instructions, branch targets and translations.
    arm mcr 15 0 1 0 0 0x00C50078
    arm mcr 15 0 7 5 0 0
    arm mcr 15 0 7 5 6 0
    arm mcr 15 0 8 7 0 0
    # As after a reset: exception vectors at address 0, ARM state, supervisor mode,
    # interrupts and aborts masked. The boot loader runs in Thumb state, and
    # "resume" keeps that state, whatever code is at the address.
    arm mcr 15 0 12 0 0 0
    reg cpsr 0x000001d3
    if { $when == "ddr3" } {
        # U-Boot releases only the FPGA ports of its own FPGA design from reset, and
        # the DDR3 controller takes over the port settings of a design only on
        # request and while nothing uses the memory. Otherwise writes of the FPGA
        # are lost without an error. Release all ports (SDR.FPGAPORTRST), then
        # request it (SDR.STATICCFG.APPLYCFG).
        fpgasoc.bus mww 0xFFC25080 0x0
        fpgasoc.bus mww 0xFFC2505C [expr { [fpgasoc.bus_read 0xFFC2505C] | 0x8 }]
        fpgasoc.bus mww 0xFFC25080 0x3FFF
    }
    poll on
}
