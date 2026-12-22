# Makefile for 12_zephyr_led — Phase 8: Zephyr RTOS LED demo on DE10-Nano HPS
#
# Orchestrates the West workspace and build for the Zephyr application.
#
# Usage (from this directory — 12_zephyr_led/):
#   make init     — Initialise west workspace (once, downloads ~1.5 GB)
#   make deps     — Install west and the Python deps of Zephyr into .venv/
#   make build    — Build the application (west build -b cyclonev_socdk)
#   make flash    — Load Zephyr into the board (USB-Blaster II, SD card with U-Boot)
#   make debug    — Load Zephyr and debug it with GDB
#   make clean    — Remove build/ directory
#   make pristine — Remove build/, .venv/ and the downloaded west workspace
#   make help     — Show this help
#
# Environment variables (override with make VAR=value):
#   BOARD         — Zephyr board target (default: cyclonev_socdk)
#   WEST_OPTS     — Extra options passed to west build
#   ZEPHYR_SDK_INSTALL_DIR — Path to Zephyr SDK (auto-detected if in default locations)
#
# The west workspace is this directory: zephyr/, modules/, bootloader/, tools/.
# The application source lives in app/ (the west 'self' project per west.yml).

PROJECT_DIR   := $(CURDIR)
REPO_ROOT     := $(realpath ..)

PROJECT_NAME  = 12_zephyr_led

QUARTUS_SUPPORTED ?= 23.1 25.1
NEEDS_SOFTWARE_TOOLS ?= 0

include ../common/make/quartus-version.mk

# west places .west/ at the project root (12_zephyr_led/).
# zephyr/ is a sibling of app/ inside this directory.
WORKSPACE_DIR := $(PROJECT_DIR)
APP_DIR       := $(PROJECT_DIR)/app
BUILD_DIR     := $(PROJECT_DIR)/build

BOARD         ?= cyclonev_socdk
# west and the Python packages of Zephyr: from .venv/ if 'make deps' made it,
# otherwise the west of this computer.
VENV          := $(PROJECT_DIR)/.venv
ifneq ($(wildcard $(VENV)/bin/west),)
export PATH   := $(VENV)/bin:$(PATH)
endif
WEST          := west
WEST_OPTS     ?=

# Auto-detect Zephyr SDK if installed in the default location
ZEPHYR_SDK_INSTALL_DIR ?= $(HOME)/zephyr-sdk-1.0.1
export ZEPHYR_SDK_INSTALL_DIR

PATCHES_DIR   := $(APP_DIR)/patches
ZEPHYR_DIR    := $(WORKSPACE_DIR)/zephyr
# Sentinel file — recreated whenever patches are (re)applied
PATCH_STAMP   := $(BUILD_DIR)/.patches_applied

.PHONY: all init deps build patch flash debug clean pristine help

all: build

# ── Workspace initialisation ────────────────────────────────────────────────
# Checks out the Zephyr revision of app/west.yml plus all west projects.
# Must be run once before 'make build'.
init: $(WORKSPACE_DIR)/.west/config

$(VENV)/bin/west:
	@python3 -m venv $(VENV) || { echo "Install the venv module: sudo apt install python3-venv" >&2; exit 1; }
	$(VENV)/bin/pip install --quiet west

$(WORKSPACE_DIR)/.west/config:
	@command -v $(WEST) >/dev/null || $(MAKE) --no-print-directory $(VENV)/bin/west
	@echo "══════════════════════════════════════════════════════════════"
	@echo "  Initialising Zephyr west workspace (this downloads ~1.5 GB)"
	@echo "══════════════════════════════════════════════════════════════"
	export PATH="$(VENV)/bin:$$PATH"; $(WEST) init -l $(APP_DIR) && $(WEST) update || \
	    { rm -rf $(WORKSPACE_DIR)/.west; echo "The download did not finish. Run 'make init' again; it continues where it stopped." >&2; exit 1; }
	@$(MAKE) --no-print-directory patch
	@echo ""
	@echo "Workspace ready. Run 'make deps', then 'make build'."

# ── Python dependencies ──────────────────────────────────────────────────────
# Installs Zephyr's Python requirements after the workspace has been initialised.
# They go into .venv/: current distributions do not let pip install into the
# system's Python.
deps: $(WORKSPACE_DIR)/.west/config $(VENV)/bin/west
	$(VENV)/bin/pip install --quiet -r $(ZEPHYR_DIR)/scripts/requirements.txt
	@echo "Python dependencies installed into .venv/."

# ── Build ────────────────────────────────────────────────────────────────────
build: $(WORKSPACE_DIR)/.west/config
	@echo "Building for board: $(BOARD)"
	$(WEST) build -b $(BOARD) $(WEST_OPTS) \
	    --build-dir $(BUILD_DIR) \
	    $(APP_DIR)
	@echo ""
	@echo "═══════════════════════════════════════════════════════════════"
	@echo "  Build complete!"
	@echo "  ELF: $(BUILD_DIR)/zephyr/zephyr.elf"
	@echo "  BIN: $(BUILD_DIR)/zephyr/zephyr.bin"
	@echo ""
	@echo "  Flash to board: make flash"
	@echo "  Debug:          make debug"
	@echo "═══════════════════════════════════════════════════════════════"

# ── Patch upstream Zephyr ────────────────────────────────────────────────────
# Apply local patches to the west-managed zephyr/ checkout.
# Patches live in app/patches/ and are tracked in bleviet/cvsoc.
# The stamp file ensures patches are only applied once per build/ lifetime;
# run 'make patch' explicitly after 'make pristine' or 'west update'.
patch: $(PATCH_STAMP)

$(PATCH_STAMP): $(wildcard $(PATCHES_DIR)/*.patch) | $(WORKSPACE_DIR)/.west/config
	@echo "Applying local patches to zephyr/ ..."
	@cd $(ZEPHYR_DIR) && for p in $(PATCHES_DIR)/*.patch; do \
	    if git apply --reverse --check $$p 2>/dev/null; then echo "  $${p##*/}: already applied"; \
	    elif git apply $$p; then echo "  $${p##*/}: applied"; \
	    else echo "  $${p##*/} does not fit this version of Zephyr." >&2; exit 1; fi; \
	done
	@mkdir -p $(BUILD_DIR)
	@touch $(PATCH_STAMP)

# ── Flash ────────────────────────────────────────────────────────────────────
# Loads Zephyr into the DDR3 over JTAG (host OpenOCD). U-Boot sets up the DDR3, so
# an SD card with the Linux image of Phase 6 (or a later phase) must be in the slot.
# Nothing is written to the card.
#
# Not 'west flash': the scripts of this board in Zephyr write to the wrong debug
# port, which hangs the HPS bus until the power is unplugged.
ZEPHYR_BIN    := $(BUILD_DIR)/zephyr/zephyr.bin
ZEPHYR_ELF    := $(BUILD_DIR)/zephyr/zephyr.elf
ZEPHYR_GDB     = $(firstword $(wildcard $(addprefix $(ZEPHYR_SDK_INSTALL_DIR)/,gnu/arm-zephyr-eabi/bin/arm-zephyr-eabi-gdb arm-zephyr-eabi/bin/arm-zephyr-eabi-gdb)))
ZEPHYR_LOAD    = -f $(PROJECT_DIR)/scripts/load_zephyr.tcl -c "init" -c "zephyr_load $(ZEPHYR_BIN)"

$(ZEPHYR_BIN) $(ZEPHYR_ELF):
	@echo "Zephyr is not built yet. Run 'make build' first." >&2; exit 1

flash: usb-ready $(ZEPHYR_BIN)
	$(HPS_OPENOCD) $(ZEPHYR_LOAD) -c "resume" -c "shutdown"
	@echo "Done: Zephyr is running."

# ── Debug ─────────────────────────────────────────────────────────────────────
# Loads Zephyr, then opens GDB and stops at main(). OpenOCD ends with GDB.
debug: usb-ready $(ZEPHYR_ELF)
	@test -n "$(ZEPHYR_GDB)" || { echo "No GDB in $(ZEPHYR_SDK_INSTALL_DIR): install the Zephyr SDK." >&2; exit 1; }
	@mkdir -p $(BUILD_DIR); log=$(BUILD_DIR)/openocd.log; \
	setsid $(HPS_OPENOCD) $(ZEPHYR_LOAD) -c "echo zephyr-ready" > $$log 2>&1 & server=$$!; \
	trap "kill $$server 2>/dev/null" EXIT; trap "exit 143" TERM; \
	echo "Loading Zephyr ..."; \
	until grep -q zephyr-ready $$log 2>/dev/null; do \
	  kill -0 $$server 2>/dev/null || { grep -v DEPRECATED $$log >&2; exit 1; }; sleep 0.5; done; \
	$(ZEPHYR_GDB) -q -ex "set confirm off" -ex "set remotetimeout 30" \
	  -ex "target extended-remote :3333" -ex "hbreak main" -ex "continue" $(ZEPHYR_ELF)

# ── Rebuild only (no west update) ─────────────────────────────────────────────
rebuild:
	$(WEST) build --build-dir $(BUILD_DIR) $(WEST_OPTS)

# ── Clean ────────────────────────────────────────────────────────────────────
clean:
	rm -rf $(BUILD_DIR)
	@echo "Cleaned: $(BUILD_DIR)"

# Only what west and pip downloaded: the workspace is this project directory, so
# app/, doc/ and the Makefile are in it, too.
WEST_DIRS     := $(addprefix $(WORKSPACE_DIR)/,.west zephyr modules bootloader tools)

pristine: clean
	rm -rf $(WEST_DIRS) $(VENV)
	@echo "Cleaned: the west workspace and .venv/"

# ── Help ──────────────────────────────────────────────────────────────────────
help:
	@echo "Phase 8 — Zephyr RTOS LED Demo (DE10-Nano)"
	@echo ""
	@echo "Targets:"
	@echo "  init      — Initialise west workspace (once; downloads ~1.5 GB)"
	@echo "  deps      — Install Python deps (run after init)"
	@echo "  build     — Build for cyclonev_socdk board"
	@echo "  flash     — Load Zephyr into the board (SD card with U-Boot needed)"
	@echo "  debug     — OpenOCD + GDB debug session"
	@echo "  patch     — (Re)apply local patches to zephyr/ checkout"
	@echo "  clean     — Remove build/ directory"
	@echo "  pristine  — Remove build/, .venv/ and the downloaded workspace"
	@echo "  help      — Show this message"
	@echo ""
	@echo "Board:        $(BOARD)"
	@echo "Workspace:    $(WORKSPACE_DIR)"
	@echo "Build dir:    $(BUILD_DIR)"
	@echo "Zephyr SDK:   $(ZEPHYR_SDK_INSTALL_DIR)"
	@echo ""
	@echo "Prerequisites: see docs/INSTALL_DEPS_PHASE8.md"
