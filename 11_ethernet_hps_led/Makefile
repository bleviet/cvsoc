# Makefile for 11_ethernet_hps_led — Phase 7 Track A: HPS Ethernet LED control.
#
# Orchestrates:
#   1. FPGA bitstream copy/verification (.rbf from Phase 6)
#   2. Buildroot Linux build (kernel, U-Boot, rootfs, SD card image)
#   3. Standalone cross-compile of led_server for quick iterations
#
# Usage (from this directory):
#   make all            — Build everything
#   make rbf            — Verify / copy FPGA bitstream from Phase 6
#   make buildroot      — Full Buildroot build
#   make server-cross   — Standalone ARM cross-compile of led_server
#   make test           — Run Python unit tests (no board required)
#   make clean          — Remove generated files
#   make help           — Show all targets
#
# The Buildroot build runs on the host.  The FPGA bitstream is taken from
# Phase 6 (05_hps_led) which must have been built before running this Makefile.

PROJECT_DIR   := $(CURDIR)
REPO_ROOT     := $(realpath ..)

PROJECT_NAME  = 11_ethernet_hps_led

QUARTUS_SUPPORTED ?= 23.1 25.1
NEEDS_SOFTWARE_TOOLS ?= 1

include ../common/make/quartus-version.mk
include ../common/make/buildroot-host.mk
include ../common/make/board-ssh.mk

# ── FPGA bitstream (reused from Phase 6 / 05_hps_led) ───────────────────────
# Phase 6 converts the .sof; Phase 7 reuses it unchanged.
PHASE6_RBF    := $(REPO_ROOT)/10_linux_led/de10_nano.rbf
RBF_FILE      := $(PROJECT_DIR)/de10_nano.rbf

# ── Buildroot ────────────────────────────────────────────────────────────────
BUILDROOT_VERSION := 2024.11.1
BUILDROOT_TARBALL := buildroot-$(BUILDROOT_VERSION).tar.xz
BUILDROOT_URL     := https://buildroot.org/downloads/$(BUILDROOT_TARBALL)
BUILDROOT_DIR     := $(PROJECT_DIR)/buildroot-$(BUILDROOT_VERSION)
BR2_EXTERNAL_DIR  := $(PROJECT_DIR)/br2-external
BR2_OUTPUT_DIR    := $(BUILDROOT_DIR)/output
SDCARD_IMG        := $(BR2_OUTPUT_DIR)/images/sdcard.img

# ── Cross-compiler ───────────────────────────────────────────────────────────
ARM_CC ?= arm-linux-gnueabihf-gcc

# ── nanopb generator (used by 'make proto') ───────────────────────────────────
NANOPB_GEN = $$($(VENV_PY) -c "import nanopb, os; \
    print(os.path.join(os.path.dirname(nanopb.__file__), 'generator', 'nanopb_generator.py'))")

# ── Python packages ──────────────────────────────────────────────────────────
# protobuf and websockets go into a virtual environment in this directory:
# current distributions do not let pip install into the system's Python.
VENV    := $(PROJECT_DIR)/.venv
VENV_PY := $(VENV)/bin/python3

.PHONY: all rbf buildroot-download buildroot-config buildroot sdcard \
        proto server-cross server-pb-cross deploy-server deploy-server-pb \
        venv find-board set-led get-led animate set-led-pb get-led-pb animate-pb \
        test test-pb dashboard test-dashboard flash clean help

all: rbf buildroot

help:
	@echo "Targets:"
	@echo "  all              — Build everything (rbf + Linux SD card image)"
	@echo "  rbf              — Copy/verify FPGA bitstream from Phase 6"
	@echo "  buildroot        — Full Buildroot build (kernel, U-Boot, rootfs, SD card)"
	@echo "  proto            — Regenerate C/Python stubs from proto/led_command.proto"
	@echo "  server-cross     — ARM cross-compile of led_server  (raw protocol, port 5005)"
	@echo "  server-pb-cross  — ARM cross-compile of led_server_pb (protobuf, port 5006)"
	@echo "  deploy-server    — Install and restart led_server on the board (BOARD=<ip>)"
	@echo "  deploy-server-pb — Install and start led_server_pb on the board (BOARD=<ip>)"
	@echo "  find-board       — Show the devices on the network and which one runs led_server"
	@echo "  set-led          — Set the LEDs (BOARD=<ip> VAL=0xA5); set-led-pb uses protobuf"
	@echo "  get-led          — Read the LEDs (BOARD=<ip>); get-led-pb uses protobuf"
	@echo "  animate          — Play an animation (BOARD=<ip>); animate-pb uses protobuf"
	@echo "  venv             — Install the Python packages into .venv/"
	@echo "  dashboard        — Install Python deps and start the Phase 7.6 web dashboard"
	@echo "  test             — Run Phase 7 Python unit tests (no board required)"
	@echo "  test-pb          — Run Phase 7.5 protobuf unit tests (no board required)"
	@echo "  test-dashboard   — Run Phase 7.6 gateway unit tests (no board required)"
	@echo "  flash            — Write sdcard.img to SD card (set SDCARD=/dev/sdX)"
	@echo "  clean            — Remove generated files"
	@echo ""
	@echo "Output: $(SDCARD_IMG)"
	@echo ""
	@echo "Phase 7 PC client (raw protocol, port 5005):"
	@echo "  python3 client/send_led_pattern.py --host <board-ip> --pattern 0xA5"
	@echo ""
	@echo "Phase 7.5 PC client (protobuf, port 5006):"
	@echo "  python3 client/send_led_pattern_pb.py --host <board-ip> --pattern 0xA5"
	@echo ""
	@echo "Phase 7.6 web dashboard:"
	@echo "  make dashboard BOARD=<board-ip>"
	@echo "  # Then open http://localhost:8080 in a browser"

# ── FPGA bitstream ───────────────────────────────────────────────────────────
# Phase 7 reuses the bitstream built by Phase 6. If it is already present
# locally (e.g. from a previous build), use it directly; otherwise copy from
# the Phase 6 output.
rbf: $(RBF_FILE)

$(PHASE6_RBF):
	@echo "═══════════════════════════════════════════════════════════════"
	@echo "  Building missing dependency: 10_linux_led .rbf bitstream"
	@echo "═══════════════════════════════════════════════════════════════"
	$(MAKE) -C $(REPO_ROOT)/10_linux_led rbf

$(RBF_FILE): $(PHASE6_RBF)
	@echo "Copying FPGA bitstream from Phase 6..."
	@cp "$(PHASE6_RBF)" "$@"
	@echo "FPGA bitstream: $@"

# ── Buildroot download ────────────────────────────────────────────────────────
buildroot-download: $(BUILDROOT_DIR)/Makefile

$(BUILDROOT_DIR)/Makefile:
	@echo "Downloading Buildroot $(BUILDROOT_VERSION)..."
	wget -q --show-progress -O $(BUILDROOT_TARBALL) $(BUILDROOT_URL)
	tar xf $(BUILDROOT_TARBALL)
	rm -f $(BUILDROOT_TARBALL)
	@echo "Buildroot extracted to $(BUILDROOT_DIR)"

# ── PATH sanitization (WSL2 inherits Windows paths with spaces) ───────────────
CLEAN_PATH := $(shell echo "$$PATH" | tr ':' '\n' | grep -v ' ' | paste -sd:)

# ── Buildroot configuration ──────────────────────────────────────────────────
buildroot-config: $(BUILDROOT_DIR)/Makefile
	PATH="$(CLEAN_PATH)" $(MAKE) -C $(BUILDROOT_DIR) $(BUILDROOT_HOST) \
	    BR2_EXTERNAL=$(BR2_EXTERNAL_DIR) de10_nano_defconfig

# ── Buildroot full build ──────────────────────────────────────────────────────
buildroot: rbf buildroot-config
	PATH="$(CLEAN_PATH)" $(MAKE) -C $(BUILDROOT_DIR) $(BUILDROOT_HOST) \
	    fpga-led-dirclean fpga-mgr-load-dirclean led-server-dirclean
	PATH="$(CLEAN_PATH)" $(MAKE) -C $(BUILDROOT_DIR) $(BUILDROOT_HOST)
	@echo ""
	@echo "═══════════════════════════════════════════════════════════════════"
	@echo "  Build complete!"
	@echo "  SD card image: $(SDCARD_IMG)"
	@echo ""
	@echo "  Write to SD card:"
	@echo "    sudo dd if=$(SDCARD_IMG) of=/dev/sdX bs=4M status=progress"
	@echo ""
	@echo "  Then from PC:"
	@echo "    python3 client/send_led_pattern.py --host <board-ip> --pattern 0xA5"
	@echo "═══════════════════════════════════════════════════════════════════"

sdcard: buildroot

# ── Standalone cross-compile (Phase 7: raw protocol) ─────────────────────────
# Useful for quick iterations: recompile and scp to the running board.
# Runs in the cvsoc/tools:1.0 software-tools container (NEEDS_SOFTWARE_TOOLS=1).
server-cross:
	$(call SWTOOL, \
	  arm-linux-gnueabihf-gcc -O2 -Wall -Wextra \
	    -o software/led_server/led_server \
	    software/led_server/led_server.c)
	@echo "Binary: software/led_server/led_server"
	@echo "Deploy: make deploy-server BOARD=<board-ip>"

# ── Standalone cross-compile (Phase 7.5: protobuf server) ────────────────────
# Cross-compiles led_server_pb using the nanopb runtime bundled in
# software/led_server/nanopb/ (copied from nanopb-0.4.9.1).
# Uses the tools container (same cross-compiler as server-cross).
server-pb-cross:
	$(call SWTOOL, \
	  arm-linux-gnueabihf-gcc -O2 -Wall -Wextra \
	    -I software/led_server/nanopb \
	    -o software/led_server/led_server_pb \
	    software/led_server/led_server_pb.c \
	    software/led_server/led_command.pb.c \
	    software/led_server/nanopb/pb_encode.c \
	    software/led_server/nanopb/pb_decode.c \
	    software/led_server/nanopb/pb_common.c)
	@echo ""
	@echo "Binary: software/led_server/led_server_pb"
	@echo "Deploy: make deploy-server-pb BOARD=<board-ip>"

# ── Install a cross-compiled server on the running board ─────────────────────
# Needs your SSH key on the board: ssh-copy-id root@<board-ip>
deploy-server: server-cross
	$(call BOARD_INSTALL,$(BOARD),software/led_server/led_server,led_server,/etc/init.d/S40led_server stop,/etc/init.d/S40led_server start)

deploy-server-pb: server-pb-cross
	$(call BOARD_INSTALL,$(BOARD),software/led_server/led_server_pb,led_server_pb,killall led_server_pb 2>/dev/null,{ led_server_pb >/var/log/led_server_pb.log 2>&1 </dev/null & }; sleep 1; pidof led_server_pb >/dev/null || { cat /var/log/led_server_pb.log >&2; exit 1; })

# ── Regenerate protobuf stubs from proto/led_command.proto ───────────────────
# The generators are installed into .venv/ (requirements-proto.txt).
$(VENV)/.proto: requirements-proto.txt | venv
	$(VENV_PY) -m pip install --quiet -r requirements-proto.txt
	@touch $@

proto: $(VENV)/.proto
	@echo "Generating nanopb C stubs..."
	cd proto && PATH="$(VENV)/bin:$$PATH" $(VENV_PY) "$(NANOPB_GEN)" \
	    -D ../software/led_server led_command.proto
	@echo "Generating Python stubs..."
	$(VENV_PY) -m grpc_tools.protoc \
	    --proto_path=$(PROJECT_DIR)/proto \
	    --python_out=$(PROJECT_DIR)/client/ \
	    $(PROJECT_DIR)/proto/led_command.proto
	@echo "Proto generation complete."
	@echo "  software/led_server/led_command.pb.c"
	@echo "  software/led_server/led_command.pb.h"
	@echo "  client/led_command_pb2.py"

# ── Python unit tests ─────────────────────────────────────────────────────────
test:
	cd client && python3 test_protocol.py

test-pb: venv
	cd client && $(VENV_PY) test_protocol_pb.py

venv: $(VENV)/.installed

$(VENV)/.installed: dashboard/requirements.txt
	@echo "Installing the Python packages into .venv/ ..."
	@python3 -m venv $(VENV) || { echo "Install the venv module: sudo apt install python3-venv" >&2; exit 1; }
	$(VENV_PY) -m pip install --quiet -r dashboard/requirements.txt
	@touch $@

# ── LED control from the PC ──────────────────────────────────────────────────
#   make set-led BOARD=192.168.1.100 VAL=0xA5
VAL       ?= 0xA5
ANIMATION ?= all

define REQUIRE_BOARD
@test -n '$(BOARD)' || { echo "Error: name the board, e.g.: make $@ BOARD=192.168.1.100" >&2; exit 1; }
endef

find-board:
	@python3 client/find_board.py

set-led:
	$(REQUIRE_BOARD)
	python3 client/send_led_pattern.py --host '$(BOARD)' --pattern '$(VAL)'

get-led:
	$(REQUIRE_BOARD)
	python3 client/send_led_pattern.py --host '$(BOARD)' --get

animate:
	$(REQUIRE_BOARD)
	python3 client/send_led_pattern.py --host '$(BOARD)' --animate '$(ANIMATION)'

set-led-pb: venv
	$(REQUIRE_BOARD)
	$(VENV_PY) client/send_led_pattern_pb.py --host '$(BOARD)' --pattern '$(VAL)'

get-led-pb: venv
	$(REQUIRE_BOARD)
	$(VENV_PY) client/send_led_pattern_pb.py --host '$(BOARD)' --get

animate-pb: venv
	$(REQUIRE_BOARD)
	$(VENV_PY) client/send_led_pattern_pb.py --host '$(BOARD)' --animate '$(ANIMATION)'

# ── Phase 7.6: Web Dashboard ─────────────────────────────────────────────────
# Installs Python dependencies and starts the asyncio gateway that serves
# dashboard.html on http://localhost:8080 and bridges WebSocket ↔ UDP.
#
# Usage:
#   make dashboard BOARD=192.168.1.100
#   make dashboard BOARD=fe80::2833:8aff:fe95:cb3d%eth0
BOARD ?=

dashboard: venv
ifndef BOARD
	$(error Set BOARD=<board-ip>, e.g.: make dashboard BOARD=192.168.1.100)
endif
	@echo ""
	@echo "═══════════════════════════════════════════════════════════════════"
	@echo "  Phase 7.6 — LED Web Dashboard"
	@echo "  Board:     $(BOARD)"
	@echo "  Dashboard: http://localhost:8080"
	@echo "  Press Ctrl+C to stop the gateway."
	@echo "═══════════════════════════════════════════════════════════════════"
	@echo ""
	$(VENV_PY) $(PROJECT_DIR)/dashboard/gateway.py --host '$(BOARD)'

# ── Phase 7.6: gateway unit tests (no board required) ────────────────────────
test-dashboard: venv
	cd $(PROJECT_DIR)/dashboard && $(VENV_PY) test_gateway.py

# ── Flash SD card ─────────────────────────────────────────────────────────────
SDCARD ?=

flash: $(SDCARD_IMG)
ifndef SDCARD
	$(error Set SDCARD=/dev/sdX, e.g.: make flash SDCARD=/dev/sdb)
endif
	@echo "Writing $(SDCARD_IMG) to $(SDCARD)..."
	@echo "Press Ctrl-C within 5 seconds to abort."
	@sleep 5
	sudo dd if=$(SDCARD_IMG) of=$(SDCARD) bs=4M status=progress conv=fsync
	@echo "Done. Insert SD card into DE10-Nano and power on."

# ── Clean ─────────────────────────────────────────────────────────────────────
clean:
	rm -f $(RBF_FILE)
	$(MAKE) -C software/led_server clean 2>/dev/null || true
	rm -rf buildroot-* $(VENV)
	@echo "Cleaned."
