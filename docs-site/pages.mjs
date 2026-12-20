// Every page of the site, sorted into the four Diátaxis sections.
//
// The Markdown stays where it is in the repo (docs/ and <project>/doc/).
// This list says where each file appears on the site and under which label.
// scripts/prepare-content.mjs copies the files, astro.config.mjs builds the
// sidebar from it, and the landing page builds its phase table from it.
//
// A new Markdown file in docs/ or <project>/doc/ must be added here or to
// `excluded`, or the build stops. That way no page goes missing from the site
// by accident.

// Tracks group the phases on the landing page.
export const tracks = [
  { id: "setup", label: "Setup" },
  { id: "vhdl", label: "Pure VHDL" },
  { id: "baremetal", label: "Bare metal" },
  { id: "os", label: "Linux, RTOS & networking" },
  { id: "beyond", label: "Beyond" },
];

// The learning path. `tag` is the short badge on the landing page; `folders` are the project directories of each phase.
export const phases = [
  { id: "tooling", tag: "⚙", title: "Tooling & containers", track: "setup",
    summary: "Build the Quartus Docker image, open the GUI from it, and switch between Quartus 23.1 and 25.1 per project.",
    folders: ["common/docker", "common/make"] },
  { id: "p0", tag: "0–1", title: "Phase 0 & 1: Pure VHDL", track: "vhdl",
    summary: "Blink and chase the eight LEDs in pure VHDL, with a power-on reset and a clean static timing report.",
    folders: ["00_led_blinking", "01_led_running"] },
  { id: "p2", tag: "2", title: "Phase 2: Soft-core CPUs", track: "baremetal",
    summary: "Put a Nios II, then a Nios V/m RISC-V core into the fabric with Platform Designer and drive the LEDs from C and C++.",
    folders: ["04_nios2_led", "04b_niosv_led"] },
  { id: "p3", tag: "3", title: "Phase 3: ARM HPS bare metal", track: "baremetal",
    summary: "Run bare-metal C on the Cortex-A9 and reach the FPGA LEDs through the lightweight HPS-to-FPGA bridge.",
    folders: ["05_hps_led"] },
  { id: "p3b", tag: "3B", title: "Phase 3B: DDR3 & FPGA DMA", track: "baremetal",
    summary: "Test the board's DDR3 from the HPS, then let your own FPGA Avalon master share it through the F2H SDRAM bridge.",
    folders: ["14_ddr3_hps_test", "15_ddr3_fpga_hps"] },
  { id: "p4", tag: "4", title: "Phase 4: Hardware interrupts", track: "baremetal",
    summary: "Handle push-button interrupts on Nios II, Nios V/m and the ARM GIC.",
    folders: ["06_nios2_interrupts", "06b_niosv_interrupts", "07_hps_interrupts"] },
  { id: "p5", tag: "5", title: "Phase 5: GDB & IDE debugging", track: "baremetal",
    summary: "Step through firmware over JTAG with GDB on all three CPUs, from the terminal or VS Code.",
    folders: ["08_nios2_debug", "08b_niosv_debug", "09_hps_debug"] },
  { id: "p6", tag: "6", title: "Phase 6: Embedded Linux", track: "os",
    summary: "Boot Buildroot Linux from the SD card, load the FPGA from Linux and drive the LEDs from user space.",
    folders: ["10_linux_led"] },
  { id: "p7", tag: "7", title: "Phase 7: Ethernet, Protobuf & web UI", track: "os",
    summary: "Control the LEDs over Ethernet with UDP and nanopb Protobuf, then from a web dashboard.",
    folders: ["11_ethernet_hps_led"] },
  { id: "p8", tag: "8", title: "Phase 8: Zephyr RTOS", track: "os",
    summary: "Run Zephyr RTOS on the Cortex-A9: threads, devicetree and GPIO interrupt callbacks.",
    folders: ["12_zephyr_led"] },
  { id: "p9", tag: "9", title: "Phase 9: Secure boot", track: "os",
    summary: "Encrypt the bitstream with AES-256 and boot only signed U-Boot FIT images.",
    folders: ["13_secure_boot"] },
  { id: "p10", tag: "10", title: "Phase 10: Network field update", track: "os",
    summary: "Update FPGA and software over the network with A/B slots and automatic rollback, no JTAG.",
    folders: ["16_field_update"] },
  { id: "p11", tag: "11", title: "Phase 11: Industrial OPC UA", track: "os",
    summary: "Serve the LEDs over OPC UA: client/server on opc.tcp and Part 14 UADP PubSub.",
    folders: ["17_opcua_hps_led"] },
  { id: "gige", tag: "+", title: "GigE Vision camera (in progress)", track: "beyond",
    summary: "Turn the DE10-Nano and a D5M camera into a GigE Vision camera. Work in progress.",
    folders: ["18_gige_camera"] },
];

// Sections in sidebar order. `groups` split long sections into sub-lists.
export const sections = [
  {
    id: "tutorials",
    label: "Tutorials",
    blurb: "Learning by doing. Build each phase step by step, from a blinking LED to an OPC UA server.",
    groups: [
      { id: "setup", label: "Set up your bench" },
      { id: "vhdl", label: "Pure VHDL" },
      { id: "baremetal", label: "Bare metal: soft and hard CPUs" },
      { id: "os", label: "Operating systems & networking" },
    ],
  },
  {
    id: "how-to",
    label: "How-to guides",
    blurb: "Recipes for a specific job: deploy over the network, fix a fitter error, add an Avalon peripheral.",
    groups: [
      { id: "bench", label: "Bench & toolchain" },
      { id: "hardware", label: "Hardware & Platform Designer" },
      { id: "deploy", label: "Deploy & extend" },
    ],
  },
  {
    id: "explanation",
    label: "Explanation",
    blurb: "Why it works. Silicon architecture, boot chains, protocols and the design decisions behind them.",
    groups: [
      { id: "phases", label: "Per phase" },
      { id: "adr", label: "Decisions: GigE camera" },
    ],
  },
  {
    id: "reference",
    label: "Reference",
    blurb: "Facts to look up: commands, binary dependencies between projects, and every project's README.",
    groups: [
      { id: "general", label: "General" },
      { id: "projects", label: "Projects", collapsed: true },
    ],
  },
];

// src: repo path. slug: path on the site. label: short sidebar text.
// phase: row in the landing page's phase table (optional).
// alsoInProjects: a project README that is a tutorial; also listed under
// Reference > Projects with this label.
export const pages = [
  // ── Tutorials ────────────────────────────────────────────────────────────
  { src: "docs/tutorial_docker_dev_environment.md", section: "tutorials", group: "setup", slug: "docker-dev-environment", label: "Docker dev environment", phase: "tooling" },
  { src: "docs/tutorial_docker_gui.md", section: "tutorials", group: "setup", slug: "docker-gui", label: "Quartus GUI from Docker", phase: "tooling" },
  { src: "docs/tutorial_phase11_multi_version_quartus.md", section: "tutorials", group: "setup", slug: "multi-version-quartus", label: "Multi-version Quartus", phase: "tooling" },
  { src: "docs/tutorial_debug_setup.md", section: "tutorials", group: "setup", slug: "hardware-debug-setup", label: "Program the board from WSL2", phase: "p3" },
  { src: "docs/tutorial_phase0_led_blinking.md", section: "tutorials", group: "vhdl", slug: "phase0-led-blinking", label: "Phase 0: LED blinking", phase: "p0" },
  { src: "docs/tutorial_phase1_led_running.md", section: "tutorials", group: "vhdl", slug: "phase1-led-running", label: "Phase 1: LED running", phase: "p0" },
  { src: "docs/tutorial_phase2_nios2.md", section: "tutorials", group: "baremetal", slug: "phase2-nios2", label: "Phase 2: Nios II soft core", phase: "p2" },
  { src: "04b_niosv_led/doc/REGISTER_SHELL_TUTORIAL.md", section: "tutorials", group: "baremetal", slug: "phase2b-register-shell", label: "Phase 2B: C++ register shell", phase: "p2" },
  { src: "docs/tutorial_phase3_hps_baremetal.md", section: "tutorials", group: "baremetal", slug: "phase3-hps-baremetal", label: "Phase 3: HPS bare metal", phase: "p3" },
  { src: "docs/tutorial_phase3b_ddr3_memory.md", section: "tutorials", group: "baremetal", slug: "phase3b-ddr3-memory", label: "Phase 3B: DDR3 memory", phase: "p3b" },
  { src: "docs/tutorial_phase4_interrupts.md", section: "tutorials", group: "baremetal", slug: "phase4-interrupts", label: "Phase 4: Interrupts", phase: "p4" },
  { src: "docs/tutorial_phase5_gdb_debugging.md", section: "tutorials", group: "baremetal", slug: "phase5-gdb-debugging", label: "Phase 5: GDB debugging", phase: "p5" },
  { src: "docs/tutorial_phase6_embedded_linux.md", section: "tutorials", group: "os", slug: "phase6-embedded-linux", label: "Phase 6: Embedded Linux", phase: "p6" },
  { src: "docs/tutorial_phase7_ethernet.md", section: "tutorials", group: "os", slug: "phase7-ethernet", label: "Phase 7: Ethernet & Protobuf", phase: "p7" },
  { src: "docs/tutorial_phase8_zephyr.md", section: "tutorials", group: "os", slug: "phase8-zephyr", label: "Phase 8: Zephyr RTOS", phase: "p8" },
  { src: "13_secure_boot/doc/README.md", section: "tutorials", group: "os", slug: "phase9-secure-boot", label: "Phase 9: Secure boot", phase: "p9", alsoInProjects: "13 Secure boot" },
  { src: "16_field_update/doc/README.md", section: "tutorials", group: "os", slug: "phase10-field-update", label: "Phase 10: Field update", phase: "p10", alsoInProjects: "16 Field update" },
  { src: "docs/tutorial_phase11_opcua_industrial.md", section: "tutorials", group: "os", slug: "phase11-opcua", label: "Phase 11: OPC UA", phase: "p11" },

  // ── How-to guides ────────────────────────────────────────────────────────
  { src: "docs/howto_troubleshoot_jtag_and_usb_blaster.md", section: "how-to", group: "bench", slug: "troubleshoot-jtag", label: "Troubleshoot JTAG & USB-Blaster", phase: "tooling" },
  { src: "docs/howto_windows_wsl2_programmer.md", section: "how-to", group: "bench", slug: "windows-programmer-from-wsl2", label: "Program from Windows (WSL2)", phase: "tooling" },
  { src: "docs/howto_vscode_debugging.md", section: "how-to", group: "bench", slug: "vscode-debugging", label: "Debug with VS Code", phase: "p5" },
  { src: "docs/INSTALL_DEPS_PHASE8.md", section: "how-to", group: "bench", slug: "install-zephyr-dependencies", label: "Install Zephyr host tools", phase: "p8" },
  { src: "docs/howto_remote_hardware_lab_access_via_ssh_jump_host.md", section: "how-to", group: "bench", slug: "remote-lab-ssh-jump-host", label: "Remote lab via SSH jump host", phase: "p11" },
  { src: "docs/howto_add_custom_avalon_mm_peripheral.md", section: "how-to", group: "hardware", slug: "custom-avalon-mm-peripheral", label: "Add an Avalon-MM peripheral", phase: "p2" },
  { src: "docs/howto_migrate_nios2_to_niosv.md", section: "how-to", group: "hardware", slug: "migrate-nios2-to-niosv", label: "Migrate Nios II to Nios V", phase: "p2" },
  { src: "docs/howto_fix_hps_ddr3_fitter_and_bridge_errors.md", section: "how-to", group: "hardware", slug: "fix-hps-ddr3-fitter-errors", label: "Fix DDR3 fitter & bridge errors", phase: "p3" },
  { src: "docs/howto_deploy_to_board_over_serial_and_ethernet.md", section: "how-to", group: "deploy", slug: "deploy-over-serial-and-ethernet", label: "Deploy over serial or Ethernet", phase: "p6" },
  { src: "11_ethernet_hps_led/doc/deploying_without_ssh.md", section: "how-to", group: "deploy", slug: "deploy-without-ssh", label: "Deploy without SSH", phase: "p7" },
  { src: "docs/howto_extend_protobuf_and_web_dashboard.md", section: "how-to", group: "deploy", slug: "extend-protobuf-and-dashboard", label: "Extend Protobuf & dashboard", phase: "p7" },
  { src: "docs/howto_create_and_test_ota_firmware_bundles.md", section: "how-to", group: "deploy", slug: "ota-firmware-bundles", label: "Create & test OTA bundles", phase: "p10" },
  { src: "docs/howto_extend_opcua_address_space_and_pubsub.md", section: "how-to", group: "deploy", slug: "extend-opcua-address-space", label: "Extend the OPC UA address space", phase: "p11" },

  // ── Explanation ──────────────────────────────────────────────────────────
  { src: "docs/explanation_docker_and_multi_version_quartus.md", section: "explanation", group: "phases", slug: "containerized-toolchains", label: "Containerized toolchains", phase: "tooling" },
  { src: "docs/explanation_phase0_phase1_vhdl_and_timing.md", section: "explanation", group: "phases", slug: "vhdl-reset-and-timing", label: "VHDL, reset & timing", phase: "p0" },
  { src: "docs/explanation_phase2_soft_cpu_nios2_and_niosv.md", section: "explanation", group: "phases", slug: "soft-core-cpus", label: "Soft-core CPUs", phase: "p2" },
  { src: "docs/explanation_phase3_hps_baremetal_architecture.md", section: "explanation", group: "phases", slug: "hps-architecture", label: "HPS architecture", phase: "p3" },
  { src: "docs/explanation_phase3b_ddr3_and_avalon_master.md", section: "explanation", group: "phases", slug: "ddr3-and-avalon-masters", label: "DDR3 & Avalon masters", phase: "p3b" },
  { src: "docs/explanation_phase4_interrupt_subsystems.md", section: "explanation", group: "phases", slug: "interrupt-subsystems", label: "Interrupt subsystems", phase: "p4" },
  { src: "docs/explanation_phase5_jtag_and_gdb_debugging.md", section: "explanation", group: "phases", slug: "jtag-debug-architecture", label: "JTAG debug architecture", phase: "p5" },
  { src: "docs/explanation_ide_debugging.md", section: "explanation", group: "phases", slug: "ide-debugging", label: "IDE debugging", phase: "p5" },
  { src: "docs/explanation_phase6_embedded_linux_and_fpga_manager.md", section: "explanation", group: "phases", slug: "linux-boot-and-fpga-manager", label: "Linux boot & FPGA Manager", phase: "p6" },
  { src: "docs/explanation_phase7_networking_protobuf_and_dashboard.md", section: "explanation", group: "phases", slug: "networking-and-protobuf", label: "Networking & Protobuf", phase: "p7" },
  { src: "docs/explanation_phase8_zephyr_rtos_architecture.md", section: "explanation", group: "phases", slug: "zephyr-architecture", label: "Zephyr architecture", phase: "p8" },
  { src: "docs/qa.md", section: "explanation", group: "phases", slug: "zephyr-questions", label: "Zephyr: questions & answers", phase: "p8" },
  { src: "docs/explanation_phase9_secure_boot_and_crypto.md", section: "explanation", group: "phases", slug: "secure-boot-and-crypto", label: "Secure boot & crypto", phase: "p9" },
  { src: "docs/explanation_phase10_ota_field_update_and_rollback.md", section: "explanation", group: "phases", slug: "ota-update-and-rollback", label: "A/B update & rollback", phase: "p10" },
  { src: "docs/explanation_phase11_opcua_and_protocol_comparison.md", section: "explanation", group: "phases", slug: "opcua-architecture", label: "OPC UA architecture", phase: "p11" },
  { src: "18_gige_camera/doc/adr/ADR-001-gvsp-packetization.md", section: "explanation", group: "adr", slug: "adr-001-gvsp-packetization", label: "ADR-001: GVSP packetization", phase: "gige" },
  { src: "18_gige_camera/doc/adr/ADR-008-frame-write-path.md", section: "explanation", group: "adr", slug: "adr-008-frame-write-path", label: "ADR-008: Frame write path", phase: "gige" },
  { src: "18_gige_camera/doc/adr/ADR-009-sensor-i2c.md", section: "explanation", group: "adr", slug: "adr-009-sensor-i2c", label: "ADR-009: Sensor I²C", phase: "gige" },

  // ── Reference ────────────────────────────────────────────────────────────
  { src: "docs/command-reference.md", section: "reference", group: "general", slug: "commands", label: "Command reference" },
  { src: "docs/project_dependencies.md", section: "reference", group: "general", slug: "project-dependencies", label: "Project dependencies" },
  { src: "docs/roadmap.md", section: "reference", group: "general", slug: "roadmap", label: "Roadmap" },
  { src: "00_led_blinking/doc/README.md", section: "reference", group: "projects", slug: "projects/00-led-blinking", label: "00 LED blinking", phase: "p0" },
  { src: "04_nios2_led/doc/README.md", section: "reference", group: "projects", slug: "projects/04-nios2-led", label: "04 Nios II LED", phase: "p2" },
  { src: "04b_niosv_led/doc/README.md", section: "reference", group: "projects", slug: "projects/04b-niosv-led", label: "04b Nios V LED", phase: "p2" },
  { src: "06_nios2_interrupts/doc/README.md", section: "reference", group: "projects", slug: "projects/06-nios2-interrupts", label: "06 Nios II interrupts", phase: "p4" },
  { src: "06b_niosv_interrupts/doc/README.md", section: "reference", group: "projects", slug: "projects/06b-niosv-interrupts", label: "06b Nios V interrupts", phase: "p4" },
  { src: "07_hps_interrupts/doc/README.md", section: "reference", group: "projects", slug: "projects/07-hps-interrupts", label: "07 HPS interrupts", phase: "p4" },
  { src: "08_nios2_debug/doc/README.md", section: "reference", group: "projects", slug: "projects/08-nios2-debug", label: "08 Nios II debug", phase: "p5" },
  { src: "08b_niosv_debug/doc/README.md", section: "reference", group: "projects", slug: "projects/08b-niosv-debug", label: "08b Nios V debug", phase: "p5" },
  { src: "09_hps_debug/doc/README.md", section: "reference", group: "projects", slug: "projects/09-hps-debug", label: "09 HPS debug", phase: "p5" },
  { src: "10_linux_led/doc/README.md", section: "reference", group: "projects", slug: "projects/10-linux-led", label: "10 Linux LED", phase: "p6" },
  { src: "11_ethernet_hps_led/doc/README.md", section: "reference", group: "projects", slug: "projects/11-ethernet-hps-led", label: "11 Ethernet HPS LED", phase: "p7" },
  { src: "12_zephyr_led/doc/README.md", section: "reference", group: "projects", slug: "projects/12-zephyr-led", label: "12 Zephyr LED", phase: "p8" },
  { src: "14_ddr3_hps_test/doc/README.md", section: "reference", group: "projects", slug: "projects/14-ddr3-hps-test", label: "14 DDR3 HPS test", phase: "p3b" },
  { src: "15_ddr3_fpga_hps/doc/README.md", section: "reference", group: "projects", slug: "projects/15-ddr3-fpga-hps", label: "15 DDR3 FPGA + HPS", phase: "p3b" },
  { src: "17_opcua_hps_led/doc/README.md", section: "reference", group: "projects", slug: "projects/17-opcua-hps-led", label: "17 OPC UA HPS LED", phase: "p11" },
  { src: "18_gige_camera/doc/README.md", section: "reference", group: "projects", slug: "projects/18-gige-camera", label: "18 GigE camera", phase: "gige" },
];

// Markdown that stays in git only. Links to these go to GitHub.
export const excluded = [
  "docs/README.md", // the hub for reading in git; the site's landing page replaces it
  "docs/about.md", // early outline, superseded by README.md
  "docs/review.md", // a one-off repository review
  "docs/plans/", // design plans
  "docs/superpowers/", // design plans
];

export const repoUrl = "https://github.com/bleviet/cvsoc";
export const repoBranch = "master";

export const pageUrl = (page) => `/${page.section}/${page.slug}/`;
