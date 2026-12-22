# Makefile for the 08_nios2_debug Quartus project.
# Reuses the 06_nios2_interrupts hardware + BSP; adds GDB server and
# interactive debug targets on top of that flow.
# Nios II classic — supported only on Quartus 23.1 (Docker).

PROJECT_NAME  = 08_nios2_debug
REVISION_NAME = de10_nano

QSYS_TCL     = ../qsys/nios2_system.tcl
QSYS_FILE    = ../qsys/nios2_system.qsys
QSYS_GEN_DIR = ../qsys/nios2_system_gen
SOPCINFO     = ../qsys/nios2_system.sopcinfo
BSP_DIR      = ../software/bsp
APP_DIR      = ../software/app

QUARTUS_SUPPORTED ?= 23.1
QUARTUS_DEFAULT   ?= 23.1
NEEDS_SOFTWARE_TOOLS ?= 0

include ../../common/make/quartus-version.mk


# Nios II GDB server port
GDB_PORT     ?= 2345

.PHONY: all qsys project compile bsp app check_timing \
        program-sof download-elf terminal usb-wsl usb-windows \
        gdb-server gdb clean

# all: reuses Phase 4 (06_nios2_interrupts) hardware + BSP, then copies the
# bitstream/BSP into this project and builds the debug application.
# The other project is built only if that was not done before.
all:
	@echo "═══════════════════════════════════════════════════════════════"
	@echo "  08_nios2_debug reuses 06_nios2_interrupts hardware + BSP"
	@echo "═══════════════════════════════════════════════════════════════"
	[ -f $(REPO_ROOT)/06_nios2_interrupts/quartus/de10_nano.sof ] && [ -d $(REPO_ROOT)/06_nios2_interrupts/software/bsp/HAL ] || \
	  $(MAKE) -C $(REPO_ROOT)/06_nios2_interrupts/quartus all
	@echo "Copying bitstream and BSP from 06_nios2_interrupts..."
	$(call QTOOL, \
	  mkdir -p $(QROOT)/$(PROJECT_NAME)/software/bsp $(QROOT)/$(PROJECT_NAME)/software/app && \
	  rm -f $(QROOT)/$(PROJECT_NAME)/quartus/$(REVISION_NAME).sof && \
	  cp $(QROOT)/06_nios2_interrupts/quartus/de10_nano.sof $(QROOT)/$(PROJECT_NAME)/quartus/$(REVISION_NAME).sof && \
	  rm -rf $(QROOT)/$(PROJECT_NAME)/software/bsp/* && \
	  cp -r $(QROOT)/06_nios2_interrupts/software/bsp/* $(QROOT)/$(PROJECT_NAME)/software/bsp/ && \
	  make -C $(QROOT)/$(PROJECT_NAME)/software/app)

$(QSYS_FILE): $(QSYS_TCL)
	$(call QTOOL,cd ../qsys && qsys-script --script=nios2_system.tcl)

qsys: $(QSYS_FILE)
	$(call QTOOL,qsys-generate $(QSYS_FILE) --synthesis=VHDL --output-directory=$(QSYS_GEN_DIR))

project: $(QSYS_GEN_DIR)/synthesis/nios2_system.qip
	$(call QTOOL,quartus_sh -t de10_nano_project.tcl)

compile:
	$(call QTOOL,quartus_sh --flow compile $(PROJECT_NAME) -c $(REVISION_NAME))

BSP_DEFAULT_TCL = /opt/intelFPGA/nios2eds/sdk2/bin/bsp-set-defaults.tcl

bsp: $(SOPCINFO)
	$(call QTOOL, \
	  mkdir -p $(BSP_DIR) && \
	  nios2-bsp-create-settings \
	    --sopc $(SOPCINFO) --type hal \
	    --settings $(BSP_DIR)/settings.bsp --bsp-dir $(BSP_DIR) \
	    --script $(BSP_DEFAULT_TCL) --cpu-name nios2 && \
	  make -C $(BSP_DIR) WINDOWS_EXE=)

app: bsp
	$(call QTOOL,make -C $(APP_DIR))

check_timing:
	$(call QTOOL,python3 $(QROOT)/00_led_blinking/scripts/check_timing_slacks.py \
	  $(REVISION_NAME).sta.rpt)

program-sof: usb-ready $(REVISION_NAME).sof
	$(QUARTUS_PROGRAM)

download-elf: usb-ready $(APP_DIR)/nios2_debug.elf
	$(call JTAG_RUN,nios2-download -g software/app/nios2_debug.elf)

terminal: usb-ready
	$(call JTAG_RUN,nios2-terminal)

# ── GDB server ────────────────────────────────────────────────────────────────
# Run this in one terminal, then run 'make gdb' in a second terminal.
# The server resets the Nios II CPU and waits for a GDB connection on
# localhost:$(GDB_PORT).  nios2-gdb-server requires jtagd to be running
# inside the container; the shim disables WSL detection inside Docker.
gdb-server: usb-ready
	$(call JTAG_RUN,nios2-gdb-server --tcpport $(GDB_PORT) --tcppersist --tcpdebug,-p $(GDB_PORT):$(GDB_PORT))

# ── Interactive GDB session ───────────────────────────────────────────────────
# Connects nios2-elf-gdb to the running gdb-server (started with 'make gdb-server').
# The GDB init script loads the ELF, sets a breakpoint at set_led(), and continues.
gdb: $(APP_DIR)/nios2_debug.elf
	$(call QTOOL_GDB,nios2-elf-gdb \
	    -ex "set pagination off" \
	    -x ../scripts/nios2_debug.gdb \
	    ../software/app/nios2_debug.elf)

clean:
	$(call QTOOL, \
	  rm -rf db incremental_db output_files && \
	  rm -rf $(QSYS_GEN_DIR) $(QSYS_FILE) && \
	  rm -rf $(BSP_DIR) && \
	  make -C $(APP_DIR) clean 2>/dev/null || true && \
	  find . -maxdepth 1 \( -name '*.rpt' -o -name '*.summary' -o -name '*.qsf' \
	    -o -name '*.qpf' -o -name '*.qws' -o -name '*.done' -o -name '*.smsg' \
	    -o -name '*.jdi' -o -name '*.pin' -o -name '*.sld' -o -name '*.sof' \
	    -o -name 'dump.txt' \) -delete)
