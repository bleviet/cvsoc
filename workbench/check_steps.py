#!/usr/bin/env python3
"""Check steps/*.json: every step must run a real make target.

Places in the Markdown are checked by docs-site/scripts/prepare-content.mjs.
"""

import re
import subprocess
import sys
from pathlib import Path

from server import INPUTS, STAGES, Checks, clean_env, load_pages

REPO = Path(__file__).resolve().parent.parent
CHECKS = {name for name in vars(Checks) if not name.startswith("_")} - {"ok", "refresh", "usb_devices"}


def make_targets(directory):
    """Names of the targets that the Makefile in `directory` defines."""
    out = subprocess.run(["make", "-C", str(directory), "-pRrq", "no-such-target"], capture_output=True, text=True,
                         env=clean_env()).stdout
    return set(re.findall(r"^([\w.-]+):(?!=)", re.sub(r"(?m)^# Not a target:\n.*$", "", out), re.M))


def main():
    problems, steps = [], 0
    targets = {}
    pages = load_pages(REPO / "workbench/steps").values()
    # Files that a step builds are not in Git. A later tutorial can use them.
    built = {o for page in pages for s in page["steps"] for o in s.get("outputs", [])}
    for page in pages:
        problems += [f"{page['file']}: unknown check {c}" for c in page["checks"] if c not in CHECKS]
        ids = [s["id"] for s in page["steps"]]
        for step in page["steps"]:
            steps += 1
            where = f"{page['file']}: step {step['id']}"
            for hint in step.get("hints", []):
                re.compile(hint["match"])
            re.compile(step.get("expect", ""))
            re.compile(step.get("ready", ""))
            for need in step.get("needs", []):
                if need not in ids[:ids.index(step["id"])]:
                    problems.append(f"{where}: needs {need}, which is not an earlier step")
            for value in step.get("args", {}).values():
                for name in re.findall(r"{(\w+)}", value):
                    if name not in INPUTS:
                        problems.append(f"{where}: unknown value {name}")
            if step["kind"] == "manual" and not (step.get("note") or step.get("commands")):
                problems.append(f"{where}: needs a note or commands")
            if step.get("stages") not in (None, *STAGES):
                problems.append(f"{where}: unknown stages {step['stages']}")
            if step.get("done_when") not in (None, *page["checks"]):
                problems.append(f"{where}: {step['done_when']} is not a check of this page")
            if step["kind"] == "confirm" and not (step.get("question") and step.get("if_no")):
                problems.append(f"{where}: needs a question and if_no")
            for source in step.get("sources", []):
                if source not in built and not list(REPO.glob(source)):
                    problems.append(f"{where}: no file matches {source}")
            if step["kind"] != "make":
                continue
            directory = REPO / step["dir"]
            if not (directory / "Makefile").exists():
                problems.append(f"{where}: no Makefile in {step['dir']}")
                continue
            if directory not in targets:
                targets[directory] = make_targets(directory)
            if step["target"] not in targets[directory]:
                problems.append(f"{where}: {step['dir']}/Makefile has no target {step['target']}")
    if problems:
        sys.exit("\n".join(problems))
    print(f"{steps} steps checked")


if __name__ == "__main__":
    main()
