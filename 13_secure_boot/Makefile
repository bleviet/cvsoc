# Makefile — Phase 9 Cybersecurity (Educational Secure Boot)
#
# Generates development encryption keys and encrypts a bitstream from
# a previous phase using AES-256 for the Cyclone V SoC.

PROJECT_NAME := 13_secure_boot
REPO_ROOT    := $(realpath ..)

QUARTUS_SUPPORTED ?= 23.1 25.1
NEEDS_SOFTWARE_TOOLS ?= 0

include ../common/make/quartus-version.mk

# Root-level project (no quartus/ subdir): QTOOL default-cds into
# $(PROJECT_NAME)/quartus, which does not exist here.  Override QTOOL to cd
# into the project root instead (QTOOL command strings still cd explicitly).
ifeq ($(QUARTUS_RUNNER),local)
QTOOL = cd $(QROOT)/$(PROJECT_NAME) && \
        export PATH="$(QUARTUS_BIN):$(QUARTUS_HOME)/quartus/sopc_builder/bin:$(QUARTUS_HOME)/nios2eds/bin:$(QUARTUS_HOME)/niosv/bin:$$PATH" && \
        $(1)
else
QTOOL = docker run --rm $(DOCKER_RUN_ARGS) --user $$(id -u):$$(id -g) \
        -v $(REPO_ROOT):/work \
        $(DOCKER_IMAGE) \
        bash -c '$(1)'
endif

# Use the Phase 7/6 bitstream as our input
INPUT_SOF    := $(REPO_ROOT)/05_hps_led/quartus/de10_nano.sof
KEY_FILE     := aes_key.key
KEY_ID       := dev_key_1
OUTPUT_RBF   := de10_nano_encrypted.rbf
OUTPUT_EKP   := de10_nano_encrypted.ekp
RSA_KEYS_DIR := keys
OUTPUT_ITB   := signed_firmware.itb
# The kernel, the device tree and the bitstream named in fit_image.its
LINUX_IMAGES := $(REPO_ROOT)/10_linux_led/buildroot-2024.11.1/output/images
FIT_INPUTS   := $(addprefix $(LINUX_IMAGES)/,zImage socfpga_cyclone5_de0_nano_soc.dtb de10_nano.rbf)

.PHONY: all keys encrypt rsa_keys sign_fit clean help

help:
	@echo "Phase 9 — Cybersecurity (Secure Boot) Targets:"
	@echo ""
	@echo "  make keys      — Generate a random AES-256 development key for FPGA"
	@echo "  make encrypt   — Encrypt the Phase 3 (.sof) bitstream using the AES key"
	@echo "  make rsa_keys  — Generate RSA-2048 key pair for FIT image signing"
	@echo "  make sign_fit  — Build and sign a Flattened Image Tree (FIT) firmware"
	@echo "  make all       — Run all key generation, encryption, and signing"
	@echo "  make clean     — Delete generated keys, encrypted bitstreams, and .itb"
	@echo ""
	@echo "Note: The encryption step runs in the Quartus context (local install or"
	@echo "      the cvsoc/quartus:<ver> Docker container)."
	@echo "      The FIT signing step runs inside a generic ubuntu:22.04 container."

all: keys encrypt rsa_keys sign_fit

# ── 1. AES Key Generation (FPGA Encryption) ───────────────────────────────────
# We run this locally since it just requires OpenSSL or /dev/urandom
keys: $(KEY_FILE)

$(KEY_FILE):
	@bash scripts/generate_keys.sh $(KEY_FILE) $(KEY_ID)

# ── 2. Bitstream Encryption (FPGA) ────────────────────────────────────────────
# Depends on the .sof from Phase 3 being compiled.
# Runs quartus_cpf in the Quartus context (local or Docker via the shared
# fragment).
$(INPUT_SOF):
	@echo "═══════════════════════════════════════════════════════════════"
	@echo "  Building missing dependency: 05_hps_led FPGA bitstream (.sof)"
	@echo "═══════════════════════════════════════════════════════════════"
	$(MAKE) -C $(REPO_ROOT)/05_hps_led/quartus all

encrypt: $(OUTPUT_RBF)

$(OUTPUT_RBF): $(KEY_FILE) $(INPUT_SOF) scripts/encrypt_bitstream.sh
	$(call QTOOL, \
	  cd $(QROOT)/13_secure_boot && \
	  bash scripts/encrypt_bitstream.sh \
	    $(KEY_FILE) $(KEY_ID) $(QROOT)/05_hps_led/quartus/de10_nano.sof $(OUTPUT_RBF))

# ── 3. RSA Key Generation (Firmware Signing) ──────────────────────────────────
rsa_keys: $(RSA_KEYS_DIR)/dev_key.pub

$(RSA_KEYS_DIR)/dev_key.pub: scripts/generate_rsa_keys.sh
	@bash scripts/generate_rsa_keys.sh $(RSA_KEYS_DIR) dev_key

# ── 4. Firmware FIT Image Signing (Software) ──────────────────────────────────
sign_fit: $(OUTPUT_ITB)

$(LINUX_IMAGES)/zImage:
	@echo "═══════════════════════════════════════════════════════════════"
	@echo "  Building missing dependency: 10_linux_led Linux image"
	@echo "  (This might take ~30 minutes on first run!)"
	@echo "═══════════════════════════════════════════════════════════════"
	$(MAKE) -C $(REPO_ROOT)/10_linux_led buildroot

$(filter-out %/zImage,$(FIT_INPUTS)): $(LINUX_IMAGES)/zImage

$(OUTPUT_ITB): rsa_keys fit_image.its scripts/sign_firmware.sh $(FIT_INPUTS)
	@DOCKER_RUN_ARGS='$(DOCKER_RUN_ARGS)' bash scripts/sign_firmware.sh fit_image.its $(RSA_KEYS_DIR) $(OUTPUT_ITB)

# ── Cleanup ───────────────────────────────────────────────────────────────────
clean:
	@echo "Cleaning up generated keys and encrypted bitstreams..."
	rm -f $(KEY_FILE) $(OUTPUT_RBF) $(OUTPUT_EKP) $(OUTPUT_ITB)
	rm -rf $(RSA_KEYS_DIR)
	@echo "Clean complete."
