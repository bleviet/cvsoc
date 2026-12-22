#!/usr/bin/env python3
"""Check the worst-case slacks in a Quartus timing report (*.sta.rpt).

Usage: check_timing_slacks.py REPORT

Looks at every timing corner. Exits 1 if any slack is negative and 2 if the
report has no slack figures. Runs in the Quartus container (Python 3.5).
"""
import re
import sys

RED = '\033[91m'
GREEN = '\033[92m'
RESET = '\033[0m'

SLACK = re.compile(r'Worst-case ([\w ]+?) slack is (-?\d+(?:\.\d+)?)')


def worst_slacks(text):
    """Smallest slack of each kind (setup, hold, ...) over all corners."""
    worst = {}
    for kind, value in SLACK.findall(text):
        worst[kind] = min(float(value), worst.get(kind, float('inf')))
    return worst


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    with open(sys.argv[1], 'r', errors='replace') as report:
        text = report.read()

    worst = worst_slacks(text)
    if 'setup' not in worst or 'hold' not in worst:
        print('{0}No worst-case slacks in {1}.{2}'.format(RED, sys.argv[1], RESET))
        return 2

    failed = min(worst.values()) < 0
    if failed:
        print('{0}Negative slacks found!{1}'.format(RED, RESET))
        for line in text.split('\n'):
            if 'slack is -' in line.lower():
                print('{0}{1}{2}'.format(RED, line, RESET))
    else:
        print('{0}Timing clean.{1}'.format(GREEN, RESET))
    for kind in sorted(worst):
        print('Worst-case {0} slack: {1}'.format(kind, worst[kind]))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
