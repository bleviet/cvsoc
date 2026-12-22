#!/usr/bin/env python3
"""The workbench runner: serves the documentation site and runs its steps.

Standard library only (Python 3.9+). It listens on 127.0.0.1. The browser sends
the name of a step, never a command: what a step runs is defined in
steps/*.json and is always `make -C <dir> <target>`. Values that the user types
(INPUTS) are checked before they become a make variable. Only a terminal step
passes on typed text, to the program that it runs.
"""

import argparse
import errno
import fcntl
import glob
import hashlib
import hmac
import ipaddress
import json
import os
import pty
import re
import secrets
import selectors
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
LABEL = "cvsoc.workbench"
MAX_LOG_LINES = 5000  # sent to the browser at most; the file has everything

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
ERROR_LINE = re.compile(r"^\s*(?:Error(?: \(\d+\))?:|ERROR:|docker: |usbipd: error:)|\berror:", re.I)
MAKE_ERROR = re.compile(r"^make(?:\[\d+\])?: \*\*\* ")
SLACK = re.compile(r"Worst-case (setup|hold) slack is (-?\d+(?:\.\d+)?)")

# What a step is doing, read from its output: (pattern, label). A label may use
# the pattern's groups.
STAGES = {
    "quartus": [
        (r"Running Quartus Prime Shell", "Create the project"),
        (r"Running Quartus Prime Analysis & Synthesis", "Analysis & Synthesis (1 of 4)"),
        (r"Running Quartus Prime Fitter", "Fitter: place and route (2 of 4)"),
        (r"Running Quartus Prime Assembler", "Assembler: write the bitstream (3 of 4)"),
        (r"Running Quartus Prime Timing Analyzer", "Timing Analyzer (4 of 4)"),
    ],
    # HPS projects: Platform Designer, then map, pin assignments, map, fit, asm, sta.
    "quartus-hps": [
        (r"Running: .*qsys-script|qsys-script --script", "Platform Designer: create the system"),
        (r"qsys-generate succeeded|Info: Generating|Starting: Create HDL", "Platform Designer: generate the HDL"),
        (r"Running Quartus Prime Shell", "Create the project"),
        (r"Running Quartus Prime Analysis & Synthesis", "Analysis & Synthesis (runs twice)"),
        (r"Running Quartus Prime Fitter", "Fitter: place and route"),
        (r"Running Quartus Prime Assembler", "Assembler: write the bitstream"),
        (r"Running Quartus Prime Timing Analyzer", "Timing Analyzer"),
        (r"(?:arm-linux-gnueabihf|nios2-elf)-gcc", "Compile the software"),
    ],
    "docker": [(r"^#\d+ \[\s*(\d+)/(\d+)\]", r"Image layer \1 of \2"),
               (r"^Step (\d+)/(\d+)", r"Image layer \1 of \2")],
    "buildroot": [
        (r"^Downloading Buildroot", "Download Buildroot"),
        (r">>> (\S+)\s.*?(Downloading|Extracting|Configuring|Building|Installing)", r"\2 \1"),
        (r">>>\s+(?:Generating|Executing)", "Write the image"),
    ],
    "west": [
        (r"^=== updating (\S+)", r"Download \1"),
        (r"^Applying local patches", "Apply the patches"),
        (r"^\[(\d+)/(\d+)\]", r"Compile \1 of \2"),
    ],
}

# Known problems, for every step: (pattern, advice).
HINTS = [
    (r"manifest for raetro/quartus:23\.1 not found",
     "The base image raetro/quartus:23.1 is no longer on Docker Hub. “make -C workbench quartus-image” "
     "uses raetro/quartus:21.1 instead."),
    (r"Unable to find image 'cvsoc/tools", "The tools image is missing. Run “Build the tools image” first."),
    (r"riscv32-unknown-elf-\S+: (?:command )?not found|RISC-?V toolchain|ash-riscv-gdb-server(?:: (?:command )?not found| is missing)",
     "The RISC-V compiler is missing. It is part of “RiscFree”, a separate download on the Quartus 25.1 page."),
    (r"is too new for Buildroot", "Install the older compiler named in the message, then run this step again."),
    (r"Address already in use|port is already allocated", "The port is in use. Stop the other server that uses it, then run this step again."),
    (r"No JTAG hardware available",
     "The USB-Blaster restarts the first time it is used, and WSL2 can lose it then. "
     "Run “Connect the USB-Blaster” again, then this step. Also check the board's power."),
    (r"Unable to find image 'cvsoc/", "The Quartus image is missing. Run “Build the Quartus image” first."),
    (r"Cannot connect to the Docker daemon|failed to connect to the docker API", "Docker is not running. Start it and try again."),
    (r"insufficient port permissions|Unable to lock chain", "Another program is using the USB-Blaster. Close the Quartus Programmer or stop the other step."),
    (r"No space left on device|no space left", "The disk is full."),
]


# ── Values that the user types ───────────────────────────────────────────────

def board_address(text):
    """An IPv4 or IPv6 address (with %interface if it is link-local) or a host name."""
    address, percent, zone = text.partition("%")
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        label = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
        if len(text) < 254 and re.fullmatch(rf"(?:{label}\.)*[A-Za-z](?:[A-Za-z0-9-]{{0,61}}[A-Za-z0-9])?", text):
            return text
        raise ValueError("Enter an address such as 192.168.1.100 or fe80::2833:8aff:fe95:cb3d%eth0.") from None
    if percent and not (ip.version == 6 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}", zone)):
        raise ValueError("The part after % must be the name of a network interface, for example eth0.")
    if ip.version == 6 and ip.is_link_local and not percent:
        raise ValueError("An fe80:: address also needs the network interface, for example fe80::1%eth0.")
    return text


def led_pattern(text):
    if not re.fullmatch(r"0[xX][0-9a-fA-F]{1,2}", text):
        raise ValueError("Enter a value from 0x00 to 0xFF.")
    return text


# name -> label, check, example, value until the user types one
# Targets that change what is on the board: the FPGA design and the software.
PROGRAM = "program-sof"
LOADS = (PROGRAM, "download-elf", "flash")

INPUTS = {
    "board": {"label": "Board address", "check": board_address, "example": "192.168.1.100", "value": ""},
    "pattern": {"label": "LED pattern", "check": led_pattern, "example": "0xA5", "value": "0xA5"},
}


def run_quiet(argv, timeout=15, cwd=None):
    """Run a short command; return (exit code, output). Never raises."""
    try:
        p = subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=timeout, env=clean_env())
        return p.returncode, p.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)


def clean_env(**extra):
    """The user's environment without the settings of the `make` that started us."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEOVERRIDES", "MAKE_TERMOUT", "MAKE_TERMERR")}
    env.update(extra)
    return env


class StepError(Exception):
    """A request that cannot be done now; the message is shown to the user."""


# ── Steps ────────────────────────────────────────────────────────────────────

def load_pages(steps_dir):
    pages = {}
    for path in sorted(Path(steps_dir).glob("*.json")):
        page = json.loads(path.read_text(encoding="utf-8"))
        page["file"] = path.name
        page.setdefault("checks", ["docker", "quartus", "usb"])
        seen = set()
        for step in page["steps"]:
            step.setdefault("kind", "make")
            for name in step.get("needs", []):
                if name not in seen:
                    raise ValueError(f"{path.name}: step {step['id']} needs {name}, which is not an earlier step")
            if step["id"] in seen:
                raise ValueError(f"{path.name}: step {step['id']} is defined twice")
            seen.add(step["id"])
        pages[page["page"]] = page
    return pages


# ── Setup checks ─────────────────────────────────────────────────────────────

def is_wsl():
    try:
        return "microsoft" in Path("/proc/sys/kernel/osrelease").read_text().lower()
    except OSError:
        return False


def parse_usbipd(text):
    """The first USB-Blaster (vendor 09fb) in `usbipd list`: (bus ID, state)."""
    for line in text.splitlines():
        m = re.match(r"\s*(\d+-\d+(?:\.\d+)*)\s+09fb:[0-9a-f]{4}\s+.*?\s{2,}(\S.*?)\s*$", line, re.I)
        if m:
            return m.group(1), m.group(2)
    return None, None


def first_line(text):
    return (text.strip().splitlines() or [""])[0]


# Ubuntu/Debian package of each program that Buildroot needs on this computer.
BUILDROOT_TOOLS = {"wget": "wget", "tar": "tar", "make": "make", "gcc": "gcc", "g++": "g++", "patch": "patch", "perl": "perl",
                   "cpio": "cpio", "unzip": "unzip", "rsync": "rsync", "bc": "bc", "file": "file", "bzip2": "bzip2",
                   "python3": "python3"}


class Checks:
    """What the computer has: Docker, Quartus, the USB-Blaster and so on.

    A check is "ok", "todo" (a step on the page takes care of it) or a "problem"
    (the user has to do something). Each page names the checks that it needs.
    """

    def __init__(self, repo, sysfs="/sys/bus/usb/devices", devfs="/dev/bus/usb", names=("docker", "quartus", "usb")):
        self.repo, self.sysfs, self.devfs = Path(repo), Path(sysfs), Path(devfs)
        self.names = names
        self.lock = threading.Lock()
        self.items = []
        self.busid = None
        self.when = 0.0

    def ok(self, name):
        return any(c["id"] == name and c["state"] == "ok" for c in self.items)

    def refresh(self, max_age=0.0):
        with self.lock:
            if self.items and time.time() - self.when < max_age:
                return
            with ThreadPoolExecutor() as pool:
                self.items = list(pool.map(lambda name: {"id": name, **getattr(self, name)()}, self.names))
            self.when = time.time()

    def docker(self):
        item = {"label": "Docker"}
        code, out = run_quiet(["docker", "version", "--format", "{{.Server.Version}}"])
        if code == 0:
            return {**item, "state": "ok", "detail": f"Version {out.strip().splitlines()[-1]}"}
        if shutil.which("docker") is None:
            return {**item, "state": "problem", "detail": "Not installed",
                    "fix": "Install Docker. On Windows, use Docker Desktop with WSL2 integration."}
        return {**item, "state": "problem", "detail": "Installed, but not reachable",
                "fix": "Start Docker, and check that your user may use it.", "command": "docker version"}

    # Quartus: which one the projects use, as common/make/quartus-version.mk decides

    def _quartus(self, project):
        code, out = run_quiet(["make", "-s", "-C", str(self.repo / project / "quartus"), "quartus-info"])
        return dict(re.findall(r"(\w+)=(\S+)", out)) if code == 0 else {}

    def _missing_disk(self):
        """The Quartus folder is a link to a disk that is not there (WSL: not mounted)."""
        root = Path(os.environ.get("ALTERA_LITE_ROOT", Path.home() / "tools/altera_lite"))
        if root.is_symlink() and not root.exists():
            return f"{root} points to {os.readlink(root)}, which is not there. If that is on another disk, mount it."
        return None

    def quartus(self, project="00_led_blinking"):
        item, info = {"label": "Quartus"}, self._quartus(project)
        if info.get("runner") == "local":
            return {**item, "state": "ok", "detail": f"Version {info['version']}, installed on this computer"}
        image = info.get("image", "cvsoc/quartus:23.1")
        if run_quiet(["docker", "image", "inspect", image])[0] == 0:
            return {**item, "state": "ok", "detail": f"Docker image {image}"}
        missing = self._missing_disk()
        return {**item, "state": "todo", "detail": f"Neither installed nor in Docker ({image})",
                "fix": f"{missing} Or run “Build the Quartus image”." if missing else "Run “Build the Quartus image”."}

    def quartus23(self):
        """Nios II: Quartus 23.1 is the last version that has it."""
        return {**self.quartus("04_nios2_led"), "label": "Quartus for Nios II"}

    def quartus25(self):
        """Nios V: only Quartus 25.1 has it, and there is no Docker image of it."""
        item, info = {"label": "Quartus 25.1"}, self._quartus("04b_niosv_led")
        if info.get("runner") == "local":
            return {**item, "state": "ok", "detail": "Installed on this computer"}
        return {**item, "state": "problem", "detail": "Not installed",
                "fix": self._missing_disk() or "Install Quartus Prime Lite 25.1 in ~/tools/altera_lite/25.1std. The Docker image is 23.1, which has no Nios V.",
                "link": "/tutorials/multi-version-quartus/"}

    def riscv(self):
        item = {"label": "RISC-V compiler"}
        home = self._quartus("04b_niosv_led").get("home")
        gcc = "riscv32-unknown-elf-gcc"
        if shutil.which(gcc) or (home and Path(home, "riscfree/toolchain/riscv32-unknown-elf/bin", gcc).exists()):
            return {**item, "state": "ok", "detail": "Installed"}
        return {**item, "state": "problem", "detail": "Not installed",
                "fix": "Download “RiscFree” from the Add-ons tab of the Quartus 25.1 page and install it into the Quartus folder. "
                       "Until then you can build and program the hardware, but not the software."}

    def tools(self):
        item, image = {"label": "Tools image"}, "cvsoc/tools:1.0"
        if run_quiet(["docker", "image", "inspect", image])[0] == 0:
            return {**item, "state": "ok", "detail": f"Docker image {image}"}
        return {**item, "state": "todo", "detail": f"Not built yet ({image})", "fix": "Run “Build the tools image”."}

    def openocd(self):
        item = {"label": "OpenOCD"}
        if shutil.which("openocd"):
            return {**item, "state": "ok", "detail": first_line(run_quiet(["openocd", "--version"])[1])}
        return {**item, "state": "problem", "detail": "Not installed", "fix": "Install it:", "command": "sudo apt install openocd"}

    def buildroot(self):
        item = {"label": "Build tools"}
        missing = [package for tool, package in BUILDROOT_TOOLS.items() if shutil.which(tool) is None]
        if missing:
            return {**item, "state": "problem", "detail": f"Missing: {', '.join(missing)}", "fix": "Install them:",
                    "command": f"sudo apt install {' '.join(missing)}"}
        major = first_line(run_quiet(["gcc", "-dumpversion"])[1]).split(".")[0]
        if major.isdigit() and int(major) >= 15:
            older = next((v for v in (14, 13, 12, 11) if shutil.which(f"gcc-{v}") and shutil.which(f"g++-{v}")), None)
            if older is None:
                return {**item, "state": "problem", "detail": f"gcc {major} is too new for Buildroot 2024.11.1",
                        "fix": "Install an older one next to it:", "command": "sudo apt install gcc-13 g++-13"}
            return {**item, "state": "ok", "detail": f"Installed; uses gcc {older}, because gcc {major} is too new for Buildroot 2024.11.1"}
        return {**item, "state": "ok", "detail": f"Installed (gcc {major})"}

    def zephyr(self):
        item = {"label": "Zephyr tools"}
        guide = {"link": "/how-to/install-zephyr-dependencies/"}
        missing = [t for t in ("cmake", "ninja", "dtc") if shutil.which(t) is None]
        if missing:
            return {**item, "state": "problem", "detail": f"Missing: {', '.join(missing)}", "fix": "Install them.", **guide}
        sdk = Path(os.environ.get("ZEPHYR_SDK_INSTALL_DIR", Path.home() / "zephyr-sdk-1.0.1"))
        if not sdk.exists():
            fix = (f"{sdk} points to {os.readlink(sdk)}, which is not there. If that is on another disk, mount it."
                   if sdk.is_symlink() else "Install the Zephyr SDK 1.0.1.")
            return {**item, "state": "problem", "detail": f"No Zephyr SDK in {sdk}", "fix": fix, **guide}
        return {**item, "state": "ok", "detail": f"SDK in {sdk}"}

    def usb_devices(self):
        """Device nodes of the USB-Blasters that the Linux kernel sees."""
        nodes = []
        for vendor in self.sysfs.glob("*/idVendor"):
            try:
                if vendor.read_text().strip().lower() != "09fb":
                    continue
                bus, dev = (int((vendor.parent / n).read_text()) for n in ("busnum", "devnum"))
                nodes.append(self.devfs / f"{bus:03d}" / f"{dev:03d}")
            except (OSError, ValueError):
                continue
        return nodes

    def usb(self):
        item = {"label": "USB-Blaster"}
        wsl = is_wsl()
        self.busid, state = None, None
        if wsl:
            code, out = run_quiet([os.environ.get("USBIPD", "usbipd.exe"), "list"])
            if code == 127:
                return {**item, "state": "problem", "detail": "usbipd-win was not found",
                        "fix": "Install usbipd-win on Windows, then check again.",
                        "command": "winget install usbipd", "where": "Windows terminal"}
            self.busid, state = parse_usbipd(out)
        nodes = self.usb_devices()
        if nodes:
            if any(n.exists() and os.access(n, os.R_OK | os.W_OK) for n in nodes):
                return {**item, "state": "ok", "detail": f"Connected (bus ID {self.busid})" if self.busid else "Connected"}
            return {**item, "state": "problem", "detail": "Found, but your user may not use it",
                    "fix": "Add the udev rule from “Troubleshoot JTAG & USB-Blaster”, then plug the cable in again.",
                    "link": "/how-to/troubleshoot-jtag/"}
        if self.busid and state.lower().startswith("not shared"):
            return {**item, "state": "problem", "detail": f"Seen by Windows (bus ID {self.busid}), but not shared with WSL2",
                    "fix": "Share it once, in PowerShell as Administrator:",
                    "command": f"usbipd bind --busid {self.busid}", "where": "PowerShell (Administrator)"}
        if self.busid:
            return {**item, "state": "todo", "detail": f"Seen by Windows (bus ID {self.busid}), not attached to WSL2 yet",
                    "fix": "Run “Connect the USB-Blaster”."}
        return {**item, "state": "problem", "detail": "Not found",
                "fix": "Power the board with its 5 V supply and connect the USB cable to the port marked USB Blaster II (J13)."}


# ── Running a step ───────────────────────────────────────────────────────────

def is_open_ended(step):
    """A step that runs until the user stops it."""
    return bool(step.get("service") or step.get("terminal"))


class Job:
    def __init__(self, key, step, argv, repo, log_path):
        self.id = uuid.uuid4().hex[:12]
        self.key, self.step, self.argv, self.repo, self.log_path = key, step, argv, repo, log_path
        self.started = time.time()
        self.lines, self.dropped = [], 0
        self.stage = None
        self.errors, self.make_errors, self.hint = [], [], None
        self.saw_expected = "expect" not in step
        self.stopping = False
        self.proc = None
        # A service or a terminal runs until it is stopped. It is ready when its
        # output shows the "ready" text.
        self.open_ended = is_open_ended(step)
        self.ready = self.open_ended and "ready" not in step
        self.terminal = None  # our end of the pseudo-terminal
        self.partial = ""  # an unfinished line, for example a prompt

    def start(self):
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        env = {"DOCKER_RUN_ARGS": f"--label {LABEL}={self.id}"}
        if not self.step.get("terminal"):
            self.proc = subprocess.Popen(
                self.argv, cwd=self.repo, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                start_new_session=True, env=clean_env(**env))
            self.output = self.proc.stdout.fileno()
            return
        self.terminal, theirs = pty.openpty()
        try:
            fcntl.ioctl(theirs, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 250, 0, 0))
            # setsid gives the program its own session with this terminal, so that Ctrl+C reaches it.
            self.proc = subprocess.Popen(["setsid", "--ctty", *self.argv], cwd=self.repo, stdin=theirs, stdout=theirs, stderr=theirs,
                                         env=clean_env(TERM="dumb", **env))
        except OSError:
            os.close(self.terminal)
            raise
        finally:
            os.close(theirs)
        self.output = self.terminal

    def send(self, data):
        os.write(self.terminal, data)

    def read_output(self):
        """Follow the output until the process ends; return its exit code."""
        stages = [(re.compile(p), label) for p, label in STAGES.get(self.step.get("stages"), [])]
        hints = [(re.compile(h["match"]), h["text"]) for h in self.step.get("hints", [])]
        hints += [(re.compile(p), text) for p, text in HINTS]
        expect = re.compile(self.step["expect"]) if "expect" in self.step else None
        self.ready_text = re.compile(self.step["ready"]) if "ready" in self.step else None
        with open(self.log_path, "w", encoding="utf-8") as log:
            for raw in self._raw_lines():
                # Progress bars redraw a line with \r: keep its last state.
                line = ANSI.sub("", raw.decode("utf-8", "replace")).rstrip("\r\n").split("\r")[-1]
                log.write(line + "\n")
                log.flush()
                self.lines.append(line)
                if len(self.lines) > MAX_LOG_LINES:
                    del self.lines[0]
                    self.dropped += 1
                for pattern, label in stages:
                    m = pattern.search(line)
                    if m:
                        self.stage = m.expand(label)
                if MAKE_ERROR.search(line):
                    self.make_errors.append(line)
                elif ERROR_LINE.search(line) and len(self.errors) < 8:
                    self.errors.append(line.strip())
                if expect and expect.search(line):
                    self.saw_expected = True
                self._see_ready(line)
                if self.hint is None:
                    self.hint = next((text for pattern, text in hints if pattern.search(line)), None)
        code = self.proc.wait()
        if self.terminal is None:
            self.proc.stdout.close()
        else:
            terminal, self.terminal = self.terminal, None
            os.close(terminal)
        return code

    def _see_ready(self, text):
        if not self.ready and self.ready_text and self.ready_text.search(text):
            self.ready = True

    def _raw_lines(self):
        """Output lines until the process has ended. A daemon that a step leaves
        behind (jtagd) keeps the pipe open, so its end alone is not enough."""
        fd, rest = self.output, b""
        with selectors.DefaultSelector() as ready:
            ready.register(fd, selectors.EVENT_READ)
            while True:
                if not ready.select(timeout=0.5):
                    if self.proc.poll() is not None:
                        break
                    continue
                try:
                    data = os.read(fd, 65536)
                except OSError as e:
                    if e.errno != errno.EIO:  # EIO: the other end of a terminal was closed
                        raise
                    break
                if not data:
                    break
                *lines, rest = (rest + data).split(b"\n")
                self.partial = ""
                yield from lines
                if self.terminal is not None:
                    self.partial = ANSI.sub("", rest.decode("utf-8", "replace")).split("\r")[-1]
                    self._see_ready(self.partial)
        self.partial = ""
        if rest:
            yield rest

    def signal_group(self, sig):
        try:
            os.killpg(self.proc.pid, sig)
        except ProcessLookupError:
            pass

    def kill_containers(self):
        """Stopping the docker client does not stop its container."""
        code, out = run_quiet(["docker", "ps", "-q", "--filter", f"label={LABEL}={self.id}"])
        if code == 0 and out.split():
            run_quiet(["docker", "kill", *out.split()])

    def stop(self):
        self.stopping = True
        self.signal_group(signal.SIGTERM)
        self.kill_containers()
        try:
            self.proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            self.signal_group(signal.SIGKILL)
        self.kill_containers()  # one that was still starting


class Workbench:
    def __init__(self, repo, steps_dir, state_dir, checks=None):
        self.repo, self.state_dir = Path(repo), Path(state_dir)
        self.pages = load_pages(steps_dir)
        self.checks = checks or Checks(repo, names=sorted({c for page in self.pages.values() for c in page["checks"]}))
        self.lock = threading.RLock()
        self.jobs = {}  # key -> running Job
        self.closing = False
        self.reports = {}  # report path -> (mtime, figures)
        self.state_file = self.state_dir / "progress.json"
        self.inputs_file = self.state_dir / "inputs.json"
        self.inputs = self._load_inputs()
        self.runs = self._load()

    # progress file

    def _load(self):
        try:
            runs = json.loads(self.state_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except ValueError:
            # Keep the damaged file for a look, and start again.
            self.state_file.replace(self.state_file.with_suffix(".damaged.json"))
            return {}
        for run in runs.values():
            if run["result"] == "running":  # the workbench ended during this step
                run.update(result="interrupted", finished=run["started"])
        return runs

    def _load_inputs(self):
        values = {name: spec["value"] for name, spec in INPUTS.items()}
        try:
            saved = json.loads(self.inputs_file.read_text(encoding="utf-8"))
            values.update({name: INPUTS[name]["check"](saved[name]) for name in INPUTS if saved.get(name)})
        except (OSError, ValueError, AttributeError, TypeError):
            pass  # no file yet, or changed by hand: ask again
        return values

    def set_input(self, name, value):
        if name not in INPUTS or not isinstance(value, str):
            raise StepError("Unknown value.")
        try:
            value = INPUTS[name]["check"](value.strip())
        except ValueError as e:
            raise StepError(str(e)) from None
        with self.lock:
            self.inputs[name] = value
            self.state_dir.mkdir(parents=True, exist_ok=True)
            self.inputs_file.write_text(json.dumps(self.inputs, indent=1), encoding="utf-8")

    def _inputs_of(self, step):
        """Names of the typed values that the step uses, such as "board" in "HOST": "{board}"."""
        return [name for name in INPUTS if any(f"{{{name}}}" in v for v in step.get("args", {}).values())]

    def _save(self):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.runs, indent=1), encoding="utf-8")
        tmp.replace(self.state_file)

    # files of a step

    def _files(self, patterns):
        return sorted({Path(p) for g in patterns for p in glob.glob(str(self.repo / g))})

    def _fingerprint(self, step):
        return {str(p.relative_to(self.repo)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self._files(step.get("sources", [])) if p.is_file()}

    def _outputs(self, step):
        """Time of the oldest output, or None if one is missing."""
        paths = [self.repo / o for o in step.get("outputs", [])]
        return min(p.stat().st_mtime for p in paths) if paths and all(p.exists() for p in paths) else None

    # status

    def step(self, page_id, step_id):
        for step in self.pages.get(page_id, {}).get("steps", []):
            if step["id"] == step_id:
                return step
        raise StepError("This step does not exist. Reload the page.")

    def status(self, page_id, step):
        """(status, reason). Status: idle, running, passed, stale, failed, stopped."""
        key = f"{page_id}#{step['id']}"
        if key in self.jobs:
            return ("ready" if self.jobs[key].ready else "running"), None
        run = self.runs.get(key)
        bad = run if run and run["result"] != "passed" else None
        ended = {"stopped": ("stopped", "You stopped this step."),
                 "interrupted": ("stopped", "The workbench closed while this step was running.")}

        if step["kind"] == "setup":
            checks = [c for c in self.checks.items if c["id"] in self.pages[page_id]["checks"]]
            if not checks:
                return "idle", None
            # A "todo" has its own step further down; only a problem is in the way.
            return ("idle" if any(c["state"] == "problem" for c in checks) else "passed"), None

        if "done_when" in step:
            check = next((c for c in self.checks.items if c["id"] == step["done_when"]), None)
            if check and check["state"] == "ok":
                return "passed", check["detail"]
            if bad:
                return ended.get(bad["result"], ("failed", bad.get("message")))
            return "idle", None

        built = self._outputs(step)
        sources = [p.stat().st_mtime for p in self._files(step.get("sources", []))]
        # Built by hand after the last run here, from the sources as they are now?
        by_hand = (built is not None and built >= max(sources, default=0)
                   and (run is None or built > run["finished"] + 1))
        if by_hand:
            return "passed", "Already built."
        if bad:
            return ended.get(bad["result"], ("failed", bad.get("message")))
        if step.get("outputs") and built is None:
            return "idle", "The result of the last run was deleted." if run else None
        if run is None:
            return ("stale", "The sources are newer than the result.") if built is not None else ("idle", None)
        now = self._fingerprint(step)
        if now == run["fingerprint"]:
            replaced = self._replaced(step, run)
            return ("stale", replaced) if replaced else ("passed", None)
        changed = sorted(Path(f).name for f in now.keys() | run["fingerprint"].keys()
                         if now.get(f) != run["fingerprint"].get(f))
        return "stale", f"Changed since the last run: {', '.join(changed)}"

    def _replaced(self, step, run):
        """Why the board no longer has what `run` put there, or None: there is one
        FPGA for all tutorials, and programming it also ends the software."""
        target, directory = step.get("target"), step.get("dir")
        if target not in LOADS:
            return None
        for page_id, page in self.pages.items():
            for other in page["steps"]:
                later = self.runs.get(f"{page_id}#{other['id']}")
                if not later or later.get("finished", 0) <= run.get("finished", 0):
                    continue
                if other.get("target") == PROGRAM and (target != PROGRAM or other["dir"] != directory):
                    return f"The FPGA was programmed again since then ({other['dir'].split('/')[0]})."
                if target != PROGRAM and other.get("target") in LOADS and other["dir"] != directory:
                    return f"Other software was loaded since then ({other['dir'].split('/')[0]})."
        return None

    def _blocked(self, page_id, step):
        """Why the step cannot run now, or None."""
        for name in step.get("needs", []):
            need = self.step(page_id, name)
            status = self.status(page_id, need)[0]
            if need.get("service"):  # must be running now
                if status != "ready":
                    return f"Start first: {need['title']}"
            # A stale result can still be used; the page shows that it is old.
            elif status not in ("passed", "stale", "ready"):
                return f"First: {need['title']}"
            elif status == "stale" and self._replaced(need, self.runs.get(f"{page_id}#{name}") or {}):
                return f"First: {need['title']}"
        for name in self._inputs_of(step):
            if not self.inputs[name]:
                return f"Enter the {INPUTS[name]['label'].lower()}."
        for job in self.jobs.values():
            if job.step is not step and set(step.get("locks", [])) & set(job.step.get("locks", [])):
                return f"{'Stop first' if job.open_ended else 'Wait for'}: {job.step['title']}"
        return None

    def command(self, step):
        argv = ["make", "-C", step["dir"], step["target"]]
        for variable, value in step.get("args", {}).items():
            for name in self._inputs_of(step):
                value = value.replace(f"{{{name}}}", self.inputs[name])
            argv.append(f"{variable}={value}")
        if step.get("usb") and self.checks.busid:
            argv.append(f"USBIPD_BUSID={self.checks.busid}")
        return argv

    def _figures(self, step, since=0):
        """Results worth showing after a build, from Quartus reports newer than `since`."""
        base = self.repo / step["reports"]
        fit, sta = Path(f"{base}.fit.summary"), Path(f"{base}.sta.rpt")
        try:
            stamp = (fit.stat().st_mtime, sta.stat().st_mtime)
            if min(stamp) < since:
                return []
            if self.reports.get(base, (None,))[0] != stamp:
                figures = []
                worst = {}
                for kind, value in SLACK.findall(sta.read_text(errors="replace")):
                    worst[kind] = min(float(value), worst.get(kind, float("inf")))
                for kind, value in worst.items():
                    figures.append({"label": f"{kind.capitalize()} slack", "value": f"{value:+.3f} ns", "bad": value < 0})
                summary = fit.read_text(errors="replace")
                for name, label in (("Logic utilization (in ALMs)", "Logic (ALMs)"), ("Total registers", "Registers")):
                    m = re.search(rf"^{re.escape(name)} : (.+)$", summary, re.M)
                    if m:
                        figures.append({"label": label, "value": re.sub(r"\(\s*(.*?)\s*\)", r"(\1)", m.group(1).strip()), "bad": False})
                self.reports[base] = (stamp, figures)
            return self.reports[base][1]
        except OSError:
            return []

    def view(self):
        """Everything the page shows."""
        with self.lock:
            pages = {}
            for page_id, page in self.pages.items():
                steps = []
                for step in page["steps"]:
                    key = f"{page_id}#{step['id']}"
                    status, reason = self.status(page_id, step)
                    run, job = self.runs.get(key, {}), self.jobs.get(key)
                    item = {"id": step["id"], "kind": step["kind"], "title": step["title"], "note": step.get("note"),
                            "status": status, "reason": reason, "blocked": self._blocked(page_id, step),
                            "last_duration": run.get("last_duration"),
                            "finished": run.get("finished") if status not in ("idle", "running", "ready") else None,
                            "has_log": (self._log_path(page_id, step)).exists()}
                    if step["kind"] == "make":
                        item["command"] = shlex.join(self.command(step))
                        item["open_ended"] = is_open_ended(step)
                        item["inputs"] = [{"name": name, "label": INPUTS[name]["label"], "example": INPUTS[name]["example"],
                                           "value": self.inputs[name]} for name in self._inputs_of(step)]
                        item["terminal"] = bool(step.get("terminal"))
                        item["try"] = step.get("try", [])
                        item["link"] = step.get("link")
                    if step["kind"] == "confirm":
                        item["question"] = step["question"]
                    if step["kind"] == "manual":
                        item["commands"] = step.get("commands", [])
                    if status == "failed":
                        item.update(errors=run.get("errors", []), hint=run.get("hint"))
                    if job:
                        item.update(stage=job.stage, elapsed=time.time() - job.started, stopping=job.stopping)
                    if "reports" in step and status in ("passed", "stale", "failed") and self._outputs(step):
                        # After a failure, only if this run got as far as writing the reports.
                        item["figures"] = self._figures(step, run["started"] if status == "failed" else 0)
                    steps.append(item)
                pages[page_id] = {"phase": page["phase"], "checks": page["checks"], "steps": steps}
            return {"checks": self.checks.items, "pages": pages}

    # actions

    def _log_path(self, page_id, step):
        return self.state_dir / "logs" / f"{page_id.replace('/', '-')}-{step['id']}.log"

    def run(self, page_id, step_id):
        step = self.step(page_id, step_id)
        if step["kind"] != "make":
            raise StepError("This step has nothing to run.")
        key = f"{page_id}#{step_id}"
        with self.lock:
            if self.closing:
                raise StepError("The workbench is closing.")
            if key in self.jobs:
                raise StepError("This step is already running.")
            blocked = self._blocked(page_id, step)
            if blocked:
                raise StepError(blocked)
            job = Job(key, step, self.command(step), self.repo, self._log_path(page_id, step))
            previous = self.runs.get(key, {})
            fingerprint = self._fingerprint(step)
            job.start()
            self.jobs[key] = job
            self.runs[key] = {"result": "running", "started": job.started, "last_duration": previous.get("last_duration")}
            self._save()
        threading.Thread(target=self._follow, args=(job, fingerprint), daemon=True).start()
        return job

    def _follow(self, job, fingerprint):
        try:
            code = job.read_output()
        except Exception as e:  # e.g. the disk is full: do not leave the step running for ever
            job.signal_group(signal.SIGKILL)
            code = job.proc.wait()
            job.errors.append(f"The workbench could not follow this step: {e}")
            code = code or 1
        finished = time.time()
        run = {"started": job.started, "finished": finished, "exit": code, "fingerprint": fingerprint,
               "last_duration": self.runs[job.key].get("last_duration")}
        if job.stopping:
            # Stopping is the normal end of a service.
            run["result"] = "passed" if job.ready else "stopped"
        elif job.open_ended and code != 0 and not job.ready:
            run.update(result="failed", message=f"It ended before it was ready (exit code {code}).")
        elif job.step.get("service"):
            run.update(result="failed", message=f"It ended by itself (exit code {code}).")
        elif code != 0:
            run.update(result="failed", message=f"The command failed (exit code {code}).")
        elif not job.saw_expected:
            run.update(result="failed", message=job.step.get("expect_missing", "The expected output did not appear."))
        else:
            run.update(result="passed", last_duration=finished - job.started)
        if run["result"] == "failed":
            run.update(errors=job.errors or job.make_errors[-1:], hint=job.hint)
        if job.step.get("usb") or "done_when" in job.step:
            self.checks.refresh()
            check = job.step.get("done_when")
            if run["result"] == "passed" and check and not self.checks.ok(check):
                run.update(result="failed", message="The command finished, but the setup check still fails.", errors=[], hint=None)
        with self.lock:
            self.runs[job.key] = run
            del self.jobs[job.key]
            self._save()

    def stop(self, page_id, step_id):
        with self.lock:
            job = self.jobs.get(f"{page_id}#{step_id}")
        if job is None:
            raise StepError("This step is not running.")
        if not job.stopping:
            job.stopping = True
            threading.Thread(target=job.stop, daemon=True).start()

    def send(self, page_id, step_id, text=None):
        """Type a line into a terminal step; without text, press Ctrl+C."""
        job = self.jobs.get(f"{page_id}#{step_id}")
        if job is None or job.terminal is None:
            raise StepError("This terminal is not open.")
        if text is None:
            return job.send(b"\x03")
        if not isinstance(text, str) or len(text) > 500 or not text.isprintable():
            raise StepError("Only one line of plain text can be sent.")
        job.send(text.encode() + b"\n")

    def confirm(self, page_id, step_id, yes):
        step = self.step(page_id, step_id)
        if step["kind"] not in ("confirm", "manual"):
            raise StepError("This step has no question.")
        with self.lock:
            blocked = self._blocked(page_id, step)
            if blocked:
                raise StepError(blocked)
            now = time.time()
            self.runs[f"{page_id}#{step_id}"] = {
                "result": "passed" if yes else "failed", "started": now, "finished": now,
                "fingerprint": self._fingerprint(step),
                "message": None if yes else "Not as expected.", "hint": None if yes else step.get("if_no")}
            self._save()

    def log(self, page_id, step_id, start):
        """Log lines from number `start` on, for a running or a finished step."""
        step = self.step(page_id, step_id)
        job = self.jobs.get(f"{page_id}#{step_id}")
        partial = ""
        if job:
            run_id, dropped, lines, partial = job.started, job.dropped, list(job.lines), job.partial
        else:
            run_id = self.runs.get(f"{page_id}#{step_id}", {}).get("started")
            try:
                lines = self._log_path(page_id, step).read_text(encoding="utf-8").splitlines()
            except FileNotFoundError:
                lines = []
            dropped = max(0, len(lines) - MAX_LOG_LINES)
            lines = lines[dropped:]
        start = max(start, dropped)
        return {"run": run_id, "from": start, "next": dropped + len(lines), "lines": lines[start - dropped:],
                "partial": partial}

    def log_file(self, page_id, step_id):
        return self._log_path(page_id, self.step(page_id, step_id))

    def close(self):
        """Stop what is running, and wait for it."""
        with self.lock:
            self.closing = True
            jobs = list(self.jobs.values())
        threads = [threading.Thread(target=job.stop) for job in jobs]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        end = time.time() + 5
        while self.jobs and time.time() < end:
            time.sleep(0.05)


# ── HTTP ─────────────────────────────────────────────────────────────────────

class Handler(SimpleHTTPRequestHandler):
    server_version = "cvsoc-workbench"
    protocol_version = "HTTP/1.1"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=None, **kwargs)

    # set by make_server: bench, token, site

    def translate_path(self, path):
        self.directory = str(self.server.site)
        return super().translate_path(path)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()

    def log_message(self, *args):
        pass

    def list_directory(self, path):
        self.send_error(HTTPStatus.NOT_FOUND)

    def reply(self, data, status=HTTPStatus.OK):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    @property
    def cookie_name(self):
        return f"workbench_{self.server.server_port}"

    def host_ok(self):
        """Refuse other host names, so no web site can reach us through its own DNS name."""
        return self.headers.get("Host") in self.server.hosts

    def token_ok(self):
        try:
            morsel = SimpleCookie(self.headers.get("Cookie", "")).get(self.cookie_name)
        except CookieError:
            return False
        return morsel is not None and hmac.compare_digest(morsel.value.encode(), self.server.token.encode())

    def refuse(self, message, status=HTTPStatus.FORBIDDEN):
        self.close_connection = True  # an unread body must not become the next request
        self.reply({"error": message}, status)

    def do_HEAD(self):
        if not self.host_ok():
            return self.refuse("Unknown host.")
        super().do_HEAD()

    def do_GET(self):
        if not self.host_ok():
            return self.refuse("Unknown host.")
        url = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if not url.path.startswith("/api/"):
            if "token" in query:  # the link from the terminal: keep the token as a cookie
                self.send_response(HTTPStatus.SEE_OTHER)
                if hmac.compare_digest(query["token"].encode(), self.server.token.encode()):
                    self.send_header("Set-Cookie", f"{self.cookie_name}={self.server.token}; Path=/; HttpOnly; SameSite=Strict")
                self.send_header("Location", "/")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            return super().do_GET()
        if not self.token_ok():
            return self.refuse("Open the workbench with the link printed in the terminal.", HTTPStatus.UNAUTHORIZED)
        bench = self.server.bench
        try:
            if url.path == "/api/state":
                return self.reply(bench.view())
            if url.path == "/api/log":
                return self.reply(bench.log(query.get("page"), query.get("step"), int(query.get("from", 0))))
            if url.path == "/api/log.txt":
                path = bench.log_file(query.get("page"), query.get("step"))
                body = path.read_bytes() if path.exists() else b""
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                return self.wfile.write(body)
        except (StepError, ValueError) as e:
            return self.reply({"error": str(e)}, HTTPStatus.BAD_REQUEST)
        self.reply({"error": "Not found."}, HTTPStatus.NOT_FOUND)

    def do_POST(self):
        if not self.host_ok():
            return self.refuse("Unknown host.")
        if self.headers.get("Origin") != f"http://{self.headers.get('Host')}":
            return self.refuse("Unknown origin.")
        if not self.token_ok():
            return self.refuse("Open the workbench with the link printed in the terminal.", HTTPStatus.UNAUTHORIZED)
        try:
            length = int(self.headers.get("Content-Length", ""))
            if self.headers.get_content_type() != "application/json" or not 0 <= length <= 4096:
                raise ValueError
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            return self.refuse("Bad request.", HTTPStatus.BAD_REQUEST)
        bench, page, step = self.server.bench, data.get("page"), data.get("step")
        try:
            if self.path == "/api/run":
                bench.run(page, step)
            elif self.path == "/api/stop":
                bench.stop(page, step)
            elif self.path == "/api/confirm" and isinstance(data.get("yes"), bool):
                bench.confirm(page, step, data["yes"])
            elif self.path == "/api/send" and isinstance(data.get("text"), str):
                bench.send(page, step, data["text"])
            elif self.path == "/api/interrupt":
                bench.send(page, step)
            elif self.path == "/api/input":
                bench.set_input(data.get("name"), data.get("value"))
            elif self.path == "/api/check":
                bench.checks.refresh(max_age=2)
            else:
                return self.reply({"error": "Not found."}, HTTPStatus.NOT_FOUND)
        except (StepError, TypeError) as e:
            return self.reply({"error": str(e)}, HTTPStatus.CONFLICT)
        except OSError as e:
            return self.reply({"error": f"Could not start: {e}"}, HTTPStatus.INTERNAL_SERVER_ERROR)
        self.reply(bench.view())


class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        """A browser that closes the page in the middle of an answer is no error."""
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


def make_server(bench, site, port, token=None):
    server = Server(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.bench, server.site = bench, Path(site)
    server.token = token or secrets.token_urlsafe(24)
    server.hosts = {f"{h}:{server.server_port}" for h in ("127.0.0.1", "localhost")}
    return server


def open_browser(url):
    """Open the user's graphical browser if there is one. Never a text browser."""
    if is_wsl() and shutil.which("rundll32.exe"):
        argv = ["rundll32.exe", "url.dll,FileProtocolHandler", url]
    elif shutil.which("xdg-open") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        argv = ["xdg-open", url]
    else:
        return
    try:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError:
        pass


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8420)
    ap.add_argument("--open", action="store_true", help="open the browser")
    ap.add_argument("--repo", type=Path, default=HERE.parent, help=argparse.SUPPRESS)
    ap.add_argument("--state", type=Path, default=HERE / ".state", help=argparse.SUPPRESS)
    args = ap.parse_args()

    site = HERE / ".site"
    if not (site / "index.html").exists():
        sys.exit("The site is not built yet. Start with: make -C workbench")
    bench = Workbench(args.repo, HERE / "steps", args.state)
    try:
        server = make_server(bench, site, args.port)
    except OSError as e:
        sys.exit(f"Cannot use port {args.port} ({e.strerror}). Is the workbench already running? "
                 "Otherwise choose another port: make -C workbench PORT=9000")
    threading.Thread(target=bench.checks.refresh, daemon=True).start()

    url = f"http://localhost:{server.server_port}/?token={server.token}"
    print(f"\n  Workbench: {url}\n  Open this link in your browser. Ctrl+C stops the workbench.\n", flush=True)
    if args.open:
        open_browser(url)

    def terminate(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, terminate)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        if bench.jobs:
            print("\nStopping the running step...", flush=True)
        bench.close()


if __name__ == "__main__":
    main()
