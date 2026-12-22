#!/usr/bin/env python3
"""Find the board on the network, without knowing its address.

Every IPv6 device answers a ping to ff02::1 with its link-local address. This
script asks on each network interface, leaves out this computer, and asks each
device that answered whether the LED server (UDP port 5005) runs there.

Usage: python3 find_board.py [interface ...]
"""

import re
import socket
import subprocess
import sys
from pathlib import Path

from send_led_pattern import CMD_GET_PATTERN, DEFAULT_PORT, send_command

NET = Path("/sys/class/net")
VIRTUAL = re.compile(r"^(lo|docker|br-|veth|virbr|tun|tap)")


def interfaces():
    """(name, is up) of the network interfaces that can have a board."""
    for path in sorted(NET.iterdir()):
        if not VIRTUAL.match(path.name):
            yield path.name, int((path / "flags").read_text(), 16) & 1 == 1


def own_addresses():
    """The IPv6 addresses of this computer."""
    lines = Path("/proc/net/if_inet6").read_text().splitlines()
    return {socket.inet_ntop(socket.AF_INET6, bytes.fromhex(line.split()[0])) for line in lines}


def answers(interface):
    """Addresses of all devices that answer on `interface`."""
    # An interval below one second needs root rights for a multicast address.
    out = subprocess.run(["ping", "-6", "-c", "3", "-i", "1", "-W", "2", "-I", interface, "ff02::1"],
                         capture_output=True, text=True).stdout
    return sorted(set(re.findall(r"from (fe80:[0-9a-f:]*[0-9a-f])", out)) - own_addresses())


def led_pattern(address, port=DEFAULT_PORT):
    """The LED pattern if the LED server runs at `address`, otherwise None."""
    with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as sock:
        sock.settimeout(1.0)
        try:
            dest = socket.getaddrinfo(address, port, socket.AF_INET6, socket.SOCK_DGRAM)[0][4]
            return send_command(sock, dest, CMD_GET_PATTERN)[1]
        except (OSError, ValueError):
            return None


def main():
    wanted, found = sys.argv[1:], 0
    for name, up in interfaces():
        if wanted and name not in wanted:
            continue
        if not up:
            print(f"{name}: turned off. To turn it on: sudo ip link set {name} up")
            continue
        for address in answers(name):
            found += 1
            pattern = led_pattern(f"{address}%{name}")
            state = "is there, but no LED server answers" if pattern is None else f"LED server answers, LEDs = 0x{pattern:02X}"
            print(f"{address}%{name}: {state}")
    if not found:
        print("No other device answered. Check the cable, the power of the board, and that Linux has started.")
    return 0 if found else 1


if __name__ == "__main__":
    sys.exit(main())
