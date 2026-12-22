#!/usr/bin/env python3
"""Tests of the workbench runner. Fake make targets; no board, no Quartus."""

import http.client
import json
import os
import signal
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

import server

MAKEFILE = """\
build:
\t@echo "Info: Running Quartus Prime Fitter"
\t@cp in.txt out.bin
fail:
\t@echo "Error (12007): Top-level design entity is undefined"; exit 3
quiet-fail:
\t@exit 4
nojtag:
\t@echo "No JTAG hardware available"; exit 1
silent:
\t@echo "nothing to see"
hang:
\t@echo started; sleep 60
daemon:
\t@setsid sleep 20 & echo done
env:
\t@echo "level=[$(MAKELEVEL)] args=[$(DOCKER_RUN_ARGS)] bus=[$(USBIPD_BUSID)]"
service:
\t@echo "Listening on port 1"; sleep 60
early-end:
\t@echo "Listening on port 1"; exit 1
no-start:
\t@echo "starting"; exit 1
shell:
\t@readlink /proc/self/fd/0; stty -echo; while printf 'demo> ' && read -r l; do echo "got [$$l]"; [ "$$l" != bye ] || exit 0; done
program-sof download-elf:
	@echo done
send:
\t@echo "to=[$(HOST)] val=[$(VAL)] fixed=[$(MODE)]"
"""

STEPS = {
    "page": "t/one", "source": "docs/one.md", "phase": "p0",
    "steps": [
        {"id": "build", "title": "Build", "dir": "p", "target": "build", "sources": ["p/*.txt"],
         "outputs": ["p/out.bin"], "stages": "quartus", "locks": ["p"]},
        {"id": "fail", "title": "Fail", "dir": "p", "target": "fail"},
        {"id": "quiet-fail", "title": "Quiet", "dir": "p", "target": "quiet-fail"},
        {"id": "nojtag", "title": "No JTAG", "dir": "p", "target": "nojtag"},
        {"id": "silent", "title": "Silent", "dir": "p", "target": "silent", "expect": "success", "expect_missing": "No success text."},
        {"id": "hang", "title": "Hang", "dir": "p", "target": "hang", "locks": ["p"]},
        {"id": "daemon", "title": "Daemon", "dir": "p", "target": "daemon"},
        {"id": "env", "title": "Env", "dir": "p", "target": "env", "usb": True},
        {"id": "after", "title": "After", "dir": "p", "target": "silent", "needs": ["build"]},
        {"id": "setup", "kind": "setup", "title": "Setup"},
        {"id": "look", "kind": "confirm", "title": "Look", "needs": ["build"], "sources": ["p/out.bin"],
         "question": "Does it blink?", "if_no": "Program it again."},
        {"id": "service", "title": "Server", "dir": "p", "target": "service", "service": True, "ready": "Listening", "locks": ["port"]},
        {"id": "early-end", "title": "Early end", "dir": "p", "target": "early-end", "service": True, "ready": "Listening"},
        {"id": "no-start", "title": "No start", "dir": "p", "target": "no-start", "service": True, "ready": "Listening"},
        {"id": "client", "title": "Client", "dir": "p", "target": "silent", "needs": ["service"]},
        {"id": "rival", "title": "Rival", "dir": "p", "target": "silent", "locks": ["port"]},
        {"id": "shell", "title": "Shell", "dir": "p", "target": "shell", "terminal": True, "ready": "demo> ", "try": ["help"]},
        {"id": "send", "title": "Send", "dir": "p", "target": "send", "args": {"HOST": "{board}", "VAL": "{pattern}", "MODE": "a b"}},
        {"id": "program", "title": "Program", "dir": "p", "target": "program-sof"},
        {"id": "load", "title": "Load", "dir": "p", "target": "download-elf", "needs": ["program"]},
        {"id": "seen", "kind": "confirm", "title": "Seen", "needs": ["load"], "question": "On?", "if_no": "Again."},
        {"id": "program-q", "title": "Program Q", "dir": "q", "target": "program-sof"},
        {"id": "load-q", "title": "Load Q", "dir": "q", "target": "download-elf"},
        {"id": "by-hand", "kind": "manual", "title": "By hand", "commands": ["sudo dd"]},
    ],
}


class FakeChecks:
    def __init__(self):
        self.items, self.busid = [], "8-3"

    def refresh(self, max_age=0):
        pass

    def ok(self, name):
        return False


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        (self.repo / "p").mkdir()
        (self.repo / "q").mkdir()
        (self.repo / "steps").mkdir()
        (self.repo / "p/Makefile").write_text(MAKEFILE)
        (self.repo / "q/Makefile").write_text(MAKEFILE)
        self.source = self.repo / "p/in.txt"
        self.source.write_text("one")
        (self.repo / "steps/one.json").write_text(json.dumps(STEPS))
        self.bench = self.open()

    def open(self):
        bench = server.Workbench(self.repo, self.repo / "steps", self.repo / "state", FakeChecks())
        self.addCleanup(bench.close)
        return bench

    def get(self, step, bench=None):
        steps = (bench or self.bench).view()["pages"]["t/one"]["steps"]
        return next(s for s in steps if s["id"] == step)

    def wait(self, step, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            s = self.get(step)
            if s["status"] not in ("running", "ready"):
                return s
            time.sleep(0.02)
        self.fail(f"{step} is still running")

    def do(self, step):
        self.bench.run("t/one", step)
        return self.wait(step)


class RunTest(Base):
    def test_pass(self):
        self.assertEqual(self.get("build")["status"], "idle")
        s = self.do("build")
        self.assertEqual(s["status"], "passed")
        self.assertIsNotNone(s["last_duration"])
        self.assertIn("Info: Running Quartus Prime Fitter", self.bench.log("t/one", "build", 0)["lines"])

    def test_failure_shows_the_tool_error(self):
        s = self.do("fail")
        self.assertEqual(s["status"], "failed")
        self.assertEqual(s["errors"], ["Error (12007): Top-level design entity is undefined"])

    def test_failure_without_a_message_shows_make_error(self):
        self.assertIn("Error 4", self.do("quiet-fail")["errors"][0])

    def test_hint(self):
        self.assertIn("Connect the USB-Blaster", self.do("nojtag")["hint"])

    def test_exit_zero_without_expected_text_fails(self):
        s = self.do("silent")
        self.assertEqual((s["status"], s["reason"]), ("failed", "No success text."))

    def test_stage(self):
        job = self.bench.run("t/one", "build")
        self.wait("build")
        self.assertIn("Fitter", job.stage)

    def test_stop(self):
        job = self.bench.run("t/one", "hang")
        while not job.lines:
            time.sleep(0.01)
        self.bench.stop("t/one", "hang")
        self.assertEqual(self.wait("hang")["status"], "stopped")
        with self.assertRaises(ProcessLookupError):
            os.killpg(job.proc.pid, 0)

    def test_leftover_daemon_does_not_block(self):
        started = time.time()
        self.assertEqual(self.do("daemon")["status"], "passed")
        self.assertLess(time.time() - started, 5)

    def test_environment(self):
        os.environ["MAKELEVEL"], os.environ["MAKEFLAGS"] = "3", "n"
        self.addCleanup(lambda: (os.environ.pop("MAKELEVEL"), os.environ.pop("MAKEFLAGS")))
        self.do("env")
        line = next(x for x in self.bench.log("t/one", "env", 0)["lines"] if x.startswith("level"))
        self.assertRegex(line, r"level=\[0\] args=\[--label cvsoc.workbench=\w+\] bus=\[8-3\]")

    def test_refusals(self):
        with self.assertRaisesRegex(server.StepError, "First: Build"):
            self.bench.run("t/one", "after")
        with self.assertRaises(server.StepError):
            self.bench.run("t/one", "nope")
        with self.assertRaises(server.StepError):
            self.bench.run("../x", "build")
        self.bench.run("t/one", "hang")
        with self.assertRaisesRegex(server.StepError, "already running"):
            self.bench.run("t/one", "hang")
        with self.assertRaisesRegex(server.StepError, "Wait for: Hang"):
            self.bench.run("t/one", "build")


class OpenEndedTest(Base):
    def wait_ready(self, step):
        end = time.time() + 10
        while time.time() < end and self.get(step)["status"] != "ready":
            time.sleep(0.02)
        self.assertEqual(self.get(step)["status"], "ready")

    def read(self, step, text):
        """Wait until the log of the step shows `text`."""
        end = time.time() + 5
        while time.time() < end:
            log = self.bench.log("t/one", step, 0)
            if text in "\n".join([*log["lines"], log["partial"]]):
                return log
            time.sleep(0.02)
        self.fail(f"{text!r} is not in {log}")

    def test_service(self):
        with self.assertRaisesRegex(server.StepError, "Start first: Server"):
            self.bench.run("t/one", "client")
        self.bench.run("t/one", "service")
        self.wait_ready("service")
        self.assertEqual(self.do("client")["status"], "passed")
        with self.assertRaisesRegex(server.StepError, "Stop first: Server"):
            self.bench.run("t/one", "rival")
        self.bench.stop("t/one", "service")
        self.assertEqual(self.wait("service")["status"], "passed")
        with self.assertRaisesRegex(server.StepError, "Start first: Server"):
            self.bench.run("t/one", "client")

    def test_service_that_ends_by_itself_failed(self):
        self.assertEqual(self.do("early-end")["status"], "failed")
        self.assertIn("before it was ready", self.do("no-start")["reason"])

    def test_terminal(self):
        job = self.bench.run("t/one", "shell")
        self.wait_ready("shell")
        log = self.read("shell", "demo> ")
        self.assertEqual(log["partial"], "demo> ")
        self.assertTrue(any(line.startswith("/dev/pts/") for line in log["lines"]))
        self.bench.send("t/one", "shell", "hello world")
        self.read("shell", "got [hello world]")
        for bad in ("a\nb", "\x1b[A", "x" * 501, 5):
            with self.assertRaises(server.StepError):
                self.bench.send("t/one", "shell", bad)
        self.bench.send("t/one", "shell", "bye")
        self.assertEqual(self.wait("shell")["status"], "passed")
        self.assertIsNone(job.terminal)
        with self.assertRaisesRegex(server.StepError, "not open"):
            self.bench.send("t/one", "shell", "late")

    def test_interrupt_and_stop_a_terminal(self):
        for end in (lambda: self.bench.send("t/one", "shell"), lambda: self.bench.stop("t/one", "shell")):
            job = self.bench.run("t/one", "shell")
            self.wait_ready("shell")
            end()
            self.wait("shell")
            with self.assertRaises(ProcessLookupError):
                os.killpg(job.proc.pid, 0)

    def test_inputs(self):
        self.assertEqual(self.get("send")["blocked"], "Enter the board address.")
        with self.assertRaises(server.StepError):
            self.bench.run("t/one", "send")
        self.bench.set_input("board", " fe80::1%eth0 ")
        self.do("send")
        self.assertIn("to=[fe80::1%eth0] val=[0xA5] fixed=[a b]", self.bench.log("t/one", "send", 0)["lines"])
        self.assertIn("'MODE=a b'", self.get("send")["command"])
        self.assertEqual(self.open().inputs["board"], "fe80::1%eth0")
        with self.assertRaises(server.StepError):
            self.bench.set_input("path", "x")

    def test_input_values(self):
        for good in ("192.168.1.100", "fe80::1%enx00e04c", "2001:db8::1", "de10nano", "de10-nano.local"):
            self.assertEqual(server.board_address(good), good)
        for bad in ("", "-oProxyCommand=x", "a b", "$(id)", "1.2.3", "1.2.3.4%eth0", "fe80::1", "fe80::1%", "fe80::1%-x", "fe80::1%a;b",
                    "a`id`", "x;y", "host\n", "a" * 300, "host/x", "root@host", "$(shell id)"):
            with self.assertRaises(ValueError, msg=bad):
                server.board_address(bad)
        self.assertEqual(server.led_pattern("0xff"), "0xff")
        for bad in ("", "255", "0x100", "0x", "0xZZ", "0x1 "):
            with self.assertRaises(ValueError, msg=bad):
                server.led_pattern(bad)

    def test_manual(self):
        self.assertEqual(self.get("by-hand")["commands"], ["sudo dd"])
        with self.assertRaises(server.StepError):
            self.bench.run("t/one", "by-hand")
        self.bench.confirm("t/one", "by-hand", True)
        self.assertEqual(self.get("by-hand")["status"], "passed")


class ProgressTest(Base):
    def test_setup_waits_for_problems_only(self):
        for state, status in (("ok", "passed"), ("todo", "passed"), ("problem", "idle")):
            self.bench.checks.items = [{"id": "usb", "label": "USB", "state": state}]
            self.assertEqual(self.get("setup")["status"], status)

    def test_changed_source(self):
        self.do("build")
        self.source.write_text("two")
        s = self.get("build")
        self.assertEqual(s["status"], "stale")
        self.assertIn("in.txt", s["reason"])
        self.source.write_text("one")
        self.assertEqual(self.get("build")["status"], "passed")

    def test_built_by_hand(self):
        out = self.repo / "p/out.bin"
        out.write_text("x")
        os.utime(self.source, (1000, 1000))
        self.assertEqual(self.get("build")["status"], "passed")
        os.utime(out, (900, 900))
        self.assertEqual(self.get("build")["status"], "stale")

    def test_deleted_output(self):
        self.do("build")
        (self.repo / "p/out.bin").unlink()
        self.assertEqual(self.get("build")["status"], "idle")

    def test_survives_restart(self):
        self.do("build")
        self.do("fail")
        again = self.open()
        self.assertEqual(self.get("build", again)["status"], "passed")
        self.assertEqual(self.get("fail", again)["status"], "failed")
        self.assertTrue(again.log("t/one", "fail", 0)["lines"])

    def test_interrupted_by_a_crash(self):
        self.bench.run("t/one", "hang")
        s = self.get("hang", self.open())
        self.assertEqual(s["status"], "stopped")
        self.assertIn("closed", s["reason"])

    def test_damaged_progress_file(self):
        self.do("build")
        (self.repo / "state/progress.json").write_text("{")
        self.assertEqual(self.get("fail", self.open())["status"], "idle")

    def test_confirm(self):
        with self.assertRaisesRegex(server.StepError, "First: Build"):
            self.bench.confirm("t/one", "look", True)
        self.do("build")
        self.bench.confirm("t/one", "look", False)
        self.assertEqual(self.get("look")["hint"], "Program it again.")
        self.bench.confirm("t/one", "look", True)
        self.assertEqual(self.get("look")["status"], "passed")
        self.source.write_text("two")
        self.do("build")
        self.assertEqual(self.get("look")["status"], "stale")

    def test_another_design_replaces_this_one(self):
        self.do("program")
        self.do("load")
        self.assertEqual(self.get("load")["status"], "passed")
        self.do("program-q")
        for step in ("program", "load"):
            self.assertEqual(self.get(step)["status"], "stale")
            self.assertEqual(self.get(step)["reason"], "The FPGA was programmed again since then (q).")
        self.assertEqual(self.get("load")["blocked"], "First: Program")
        self.assertEqual(self.get("seen")["blocked"], "First: Load")
        self.do("program")
        self.assertEqual(self.get("program")["status"], "passed")
        self.assertEqual(self.get("load")["status"], "stale")  # programming ended the software
        self.do("load")
        self.assertEqual(self.get("load")["status"], "passed")
        self.do("load-q")
        self.assertEqual(self.get("load")["reason"], "Other software was loaded since then (q).")
        self.assertEqual(self.get("program")["status"], "passed")


class FiguresTest(Base):
    def test_only_from_this_run_after_a_failure(self):
        (self.repo / "p/r.fit.summary").write_text("Total registers : 414\nLogic utilization (in ALMs) : 174 / 41,910 ( < 1 % )\n")
        (self.repo / "p/r.sta.rpt").write_text("Worst-case setup slack is 1.5\nWorst-case hold slack is 0.2\nWorst-case hold slack is -0.1\n")
        figures = self.bench._figures({"reports": "p/r"})
        self.assertEqual([(f["value"], f["bad"]) for f in figures],
                         [("+1.500 ns", False), ("-0.100 ns", True), ("174 / 41,910 (< 1 %)", False), ("414", False)])
        self.assertEqual(self.bench._figures({"reports": "p/r"}, since=time.time() + 5), [])


class HttpTest(Base):
    def setUp(self):
        super().setUp()
        site = self.repo / "site"
        site.mkdir()
        (site / "index.html").write_text("home")
        (site / "sub").mkdir()
        self.server = server.make_server(self.bench, site, 0, token="secret")
        self.host = f"127.0.0.1:{self.server.server_port}"
        self.cookie = f"workbench_{self.server.server_port}=secret"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, body=None, **headers):
        base = {"Host": self.host, "Cookie": self.cookie}
        if method == "POST":
            base.update({"Origin": f"http://{self.host}", "Content-Type": "application/json"})
        base.update({k.replace("_", "-"): v for k, v in headers.items()})
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(conn.close)
        conn.request(method, path, body, {k: v for k, v in base.items() if v is not None})
        r = conn.getresponse()
        return r.status, r.read().decode(), r

    def test_pages(self):
        self.assertEqual(self.ask("GET", "/")[:2], (200, "home"))
        self.assertEqual(self.ask("GET", "/sub/")[0], 404)
        self.assertEqual(self.ask("GET", "/../steps/one.json")[0], 404)
        self.assertEqual(self.ask("GET", "/%2e%2e/steps/one.json")[0], 404)

    def test_token_link(self):
        status, _, r = self.ask("GET", "/?token=secret", Cookie=None)
        self.assertEqual((status, r.headers["Location"]), (303, "/"))
        self.assertIn("HttpOnly; SameSite=Strict", r.headers["Set-Cookie"])
        self.assertIsNone(self.ask("GET", "/?token=wrong", Cookie=None)[2].headers["Set-Cookie"])

    def test_run_and_log(self):
        status, body, _ = self.ask("POST", "/api/run", '{"page": "t/one", "step": "build"}')
        self.assertEqual(status, 200)
        self.wait("build")
        status, body, _ = self.ask("GET", "/api/log?page=t/one&step=build&from=1")
        self.assertEqual((status, json.loads(body)["from"]), (200, 1))
        self.assertEqual(self.ask("GET", "/api/log.txt?page=t/one&step=build")[0], 200)

    def test_refused(self):
        body = '{"page": "t/one", "step": "build"}'
        self.assertEqual(self.ask("GET", "/api/state", Cookie=None)[0], 401)
        self.assertEqual(self.ask("GET", "/api/state", Host="evil.example")[0], 403)
        self.assertEqual(self.ask("GET", "/", Host="evil.example")[0], 403)
        self.assertEqual(self.ask("POST", "/api/run", body, Cookie=None)[0], 401)
        self.assertEqual(self.ask("POST", "/api/run", body, Origin=None)[0], 403)
        self.assertEqual(self.ask("POST", "/api/run", body, Origin="http://localhost:3000")[0], 403)
        self.assertEqual(self.ask("POST", "/api/run", body, Content_Type="text/plain")[0], 400)
        self.assertEqual(self.ask("POST", "/api/run", "[1]")[0], 400)
        self.assertEqual(self.ask("POST", "/api/run", "x" * 5000)[0], 400)
        self.assertEqual(self.ask("POST", "/api/run", '{"page": ["t/one"], "step": {}}')[0], 409)
        self.assertEqual(self.ask("GET", "/api/log?page=t/one&step=../../x")[0], 400)
        self.assertEqual(self.ask("POST", "/api/confirm", '{"page": "t/one", "step": "look", "yes": "yes"}')[0], 404)
        self.assertEqual(self.ask("POST", "/api/input", '{"name": "board", "value": "$(id)"}')[0], 409)
        self.assertEqual(self.ask("POST", "/api/input", '{"name": "board", "value": "x"}', Origin=None)[0], 403)
        self.assertEqual(self.ask("POST", "/api/send", '{"page": "t/one", "step": "shell", "text": "x"}')[0], 409)
        self.assertEqual(self.ask("POST", "/api/send", '{"page": "t/one", "step": "shell", "text": null}')[0], 404)
        self.assertEqual(self.get("build")["status"], "idle")


class ChecksTest(unittest.TestCase):
    LIST = """Connected:
BUSID  VID:PID    DEVICE                                                        STATE
2-5    1b1c:0c22  USB-Eingabeger\u00e4t                                         Not shared
8-3    09fb:6810  Altera USB-Blaster II (Unconfigured)                          {}

Persisted:
GUID                                  DEVICE
da0e457f-ce97-44bb-ade7-6080a7f915d1  Altera USB-Blaster II (JTAG interface)
"""

    def test_usbipd_list(self):
        for state in ("Attached", "Shared", "Not shared"):
            self.assertEqual(server.parse_usbipd(self.LIST.format(state)), ("8-3", state))
        self.assertEqual(server.parse_usbipd("Connected:\n"), (None, None))

    def test_usb_device_permission(self):
        with tempfile.TemporaryDirectory() as tmp:
            dev = Path(tmp) / "sys/1-1"
            dev.mkdir(parents=True)
            for name, value in (("idVendor", "09fb"), ("busnum", "1"), ("devnum", "2")):
                (dev / name).write_text(value + "\n")
            checks = server.Checks(tmp, Path(tmp) / "sys", Path(tmp) / "dev")
            self.assertEqual(checks.usb_devices(), [Path(tmp) / "dev/001/002"])


class ProgramTest(unittest.TestCase):
    def test_end_stops_the_running_step(self):
        """Ctrl+C or a closed terminal must not leave a build behind."""
        with tempfile.TemporaryDirectory() as tmp:
            code = (
                "import server, sys, pathlib, time\n"
                "r = pathlib.Path(sys.argv[1]); (r/'p').mkdir(); (r/'steps').mkdir()\n"
                "(r/'p/Makefile').write_text('hang:\\n\\t@sleep 60\\n')\n"
                "(r/'steps/a.json').write_text('{\"page\":\"a\",\"phase\":\"p\",\"steps\":[{\"id\":\"h\",\"title\":\"H\",\"dir\":\"p\",\"target\":\"hang\"}]}')\n"
                "b = server.Workbench(r, r/'steps', r/'state')\n"
                "j = b.run('a', 'h'); print(j.proc.pid, flush=True); time.sleep(0.3); b.close(); print(b.runs['a#h']['result'])\n")
            out = subprocess.run(["python3", "-c", code, tmp], cwd=Path(__file__).parent, capture_output=True, text=True, timeout=30)
            pid, result = out.stdout.split()
            self.assertEqual(result, "stopped")
            with self.assertRaises(ProcessLookupError):
                os.killpg(int(pid), signal.SIGTERM)


if __name__ == "__main__":
    unittest.main()
