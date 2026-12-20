#!/usr/bin/env python3
"""Live viewer for the cvsoc GigE Vision camera, shown in a web browser.

It needs only Python 3.8+ (no packages), so it also runs on Windows:

  py client\\viewer.py                       # find the camera, open the browser
  python3 client/viewer.py --host 192.168.10.2
  python3 client/viewer.py --host 127.0.0.1 --port 39561   # camd --sim -p 39561

The script receives the GVSP stream and serves the latest raw frame to the
page (viewer.html) on 127.0.0.1; the page demosaics and draws it. ROI, frame
rate, test pattern and pixel format are set from the page.

The PC must have an address in the camera's subnet. Stop with Ctrl+C.
"""

import argparse
import json
import pathlib
import signal
import socket
import struct
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import gev

PAGE = pathlib.Path(__file__).resolve().parent / "viewer.html"
GVSP_OVERHEAD = 36          # IP + UDP + GVSP headers, counted in SCPS
WIDTH_INC, WIDTH_MIN, HEIGHT_INC, HEIGHT_MIN = 8, 64, 2, 2   # camera.h
CONFIG_KEYS = ("width", "height", "offset_x", "offset_y", "pixel_format", "test_pattern",
               "binning", "skip_rows", "digital_binning", "color_correction", "gamma_srgb")


class Camera:
    """Control channel, stream receiver and the latest frame of one camera."""

    def __init__(self, host, port, packet_size):
        self.host, self.port, self.packet_size = host, port, packet_size
        self.lock = threading.RLock()          # GVCP exchanges and configuration
        self.gvcp = gev.Gvcp(host, port)
        self.info = self.gvcp.discover()
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect((host, port))
        self.local_ip = probe.getsockname()[0]
        probe.close()

        self.rx = gev.Gvsp(timeout=0.5)
        self.chunk = packet_size - GVSP_OVERHEAD
        self.source_port = 0
        self.want_stream = False
        self.online = True
        self.error = ""
        self.config = {}
        self.device = dict(frames_sent=0, overflows=0, bad_frames=0)

        self.frame_cond = threading.Condition()
        self.frame = None                      # (seq, header dict, bytearray)
        self.seq = 0
        self.stats = dict(frames=0, incomplete=0, missing=0, packets=0)
        self.arrivals = []                     # times of the last frames, for fps
        self.last_packet = 0.0
        self.last_block = None                 # block ID of the last leader
        self.stream_started = 0.0
        self.closing = False

        self.take_control()
        self.gvcp.write_reg(gev.REG["ACQ_STOP"], 1)     # a previous client's stream
        self.read_config()
        threading.Thread(target=self.receive, daemon=True).start()
        threading.Thread(target=self.heartbeat, daemon=True).start()

    # ── Control ───────────────────────────────────────────────────────────
    def take_control(self, patience=4.0):
        """A client that was killed keeps control until its heartbeat expires
        (3 s), so a refusal is retried for a while."""
        deadline = time.monotonic() + patience
        while True:
            try:
                return self.gvcp.take_control()
            except gev.GevError as e:
                if e.status != gev.ACCESS_DENIED or time.monotonic() > deadline:
                    raise
                time.sleep(0.5)

    def read_config(self):
        reg = gev.REG
        with self.lock:
            names = ("SENSOR_WIDTH", "SENSOR_HEIGHT", "WIDTH_MAX", "HEIGHT_MAX", "WIDTH",
                     "HEIGHT", "OFFSET_X", "OFFSET_Y", "PIXEL_FORMAT", "TEST_PATTERN",
                     "BINNING", "BINNING_SKIP_ROWS", "DIGITAL_BINNING", "COLOR_CORRECTION",
                     "GAMMA_SRGB")
            v = dict(zip(names, self.gvcp.read_regs(*(reg[n] for n in names))))
            self.config = dict(
                sensor_width=v["SENSOR_WIDTH"], sensor_height=v["SENSOR_HEIGHT"],
                width_max=v["WIDTH_MAX"], height_max=v["HEIGHT_MAX"],
                binning=v["BINNING"], skip_rows=v["BINNING_SKIP_ROWS"],
                digital_binning=v["DIGITAL_BINNING"],
                color_correction=v["COLOR_CORRECTION"], gamma_srgb=v["GAMMA_SRGB"],
                width=v["WIDTH"], height=v["HEIGHT"],
                offset_x=v["OFFSET_X"], offset_y=v["OFFSET_Y"],
                pixel_format=v["PIXEL_FORMAT"], test_pattern=v["TEST_PATTERN"],
                fps=round(self.gvcp.read_float(reg["FRAME_RATE"]), 3),
                fps_max=round(self.gvcp.read_float(reg["FRAME_RATE_MAX"]), 3))

    def start(self):
        with self.lock:
            self.want_stream = True
            self.gvcp.write_reg(gev.BS_SCPS0, self.packet_size)
            self.chunk = (self.gvcp.read_reg(gev.BS_SCPS0) & 0xFFFF) - GVSP_OVERHEAD
            self.source_port = self.gvcp.read_reg(gev.BS_SCSP0) & 0xFFFF
            self.open_firewall()
            self.last_block = None             # camd may have restarted
            gev.start_stream(self.gvcp, self.rx, self.local_ip, self.chunk + GVSP_OVERHEAD)
            self.stream_started = time.monotonic()

    def stop(self):
        with self.lock:
            self.want_stream = False
            gev.stop_stream(self.gvcp)
        with self.frame_cond:
            self.arrivals.clear()

    def open_firewall(self):
        """One packet to the stream's source port lets the stream back in
        through a stateful firewall (Windows Defender, NAT)."""
        if self.source_port:
            try:
                self.rx.sock.sendto(b"\0" * 8, (self.host, self.source_port))
            except OSError:
                pass

    def configure(self, new):
        """Apply image settings; the stream is stopped while they change.
        The region counts pixels of the final image; a new binning factor
        (the sensor's or the image pipeline's) selects the full field of view.
        The pipeline's binning exists for RGB8 and Mono8 only, and on the FPGA
        RGB8 needs the sensor (no test pattern): the order of the writes
        below follows from that."""
        c = dict(self.config)
        for key in CONFIG_KEYS:
            if new.get(key) is not None:
                c[key] = int(new[key])
        fps = new.get("fps")

        reg = gev.REG
        with self.lock:
            streaming = self.want_stream
            if streaming:
                self.stop()
            try:
                # Read before the pixel format is written: the camera itself
                # turns the pipeline's binning off for BayerGR8, and that is
                # a change of the full field of view like any other.
                before = self.gvcp.read_regs(reg["BINNING"], reg["DIGITAL_BINNING"])
                if c["pixel_format"] == gev.BAYER_GR8:
                    c["digital_binning"] = 1
                first, second = (("PIXEL_FORMAT", "TEST_PATTERN")
                                 if c["pixel_format"] != gev.RGB8 else
                                 ("TEST_PATTERN", "PIXEL_FORMAT"))
                for name in (first, second):
                    self.gvcp.write_reg(reg[name], c[name.lower()])
                self.gvcp.write_reg(reg["COLOR_CORRECTION"], c["color_correction"])
                self.gvcp.write_reg(reg["GAMMA_SRGB"], c["gamma_srgb"])
                self.gvcp.write_reg(reg["BINNING_SKIP_ROWS"], c["skip_rows"])
                if before != [c["binning"], c["digital_binning"]]:
                    self.gvcp.write_reg(reg["BINNING"], c["binning"])
                    self.gvcp.write_reg(reg["DIGITAL_BINNING"], c["digital_binning"])
                    c.update(width=1 << 30, height=1 << 30, offset_x=0, offset_y=0)
                sw, sh = self.gvcp.read_regs(reg["WIDTH_MAX"], reg["HEIGHT_MAX"])
                c["width"] = max(WIDTH_MIN, min(sw, c["width"]) // WIDTH_INC * WIDTH_INC)
                c["height"] = max(HEIGHT_MIN, min(sh, c["height"]) // HEIGHT_INC * HEIGHT_INC)
                c["offset_x"] = max(0, min(sw - c["width"], c["offset_x"])) // WIDTH_INC * WIDTH_INC
                c["offset_y"] = max(0, min(sh - c["height"], c["offset_y"])) // HEIGHT_INC * HEIGHT_INC
                # Offsets go to 0 first: the size may only grow within the sensor.
                for name, value in (("OFFSET_X", 0), ("OFFSET_Y", 0),
                                    ("WIDTH", c["width"]), ("HEIGHT", c["height"]),
                                    ("OFFSET_X", c["offset_x"]), ("OFFSET_Y", c["offset_y"])):
                    self.gvcp.write_reg(reg[name], value)
                fps_max = self.gvcp.read_float(reg["FRAME_RATE_MAX"])
                fps = c["fps"] if fps is None else float(fps)
                fps = fps_max if fps <= 0 else max(1.0, min(fps, fps_max))   # 0: maximum
                self.gvcp.write_float(reg["FRAME_RATE"], fps)
            finally:
                self.read_config()
                if streaming:
                    self.start()

    def heartbeat(self):
        """Keep control of the camera, read its counters, and resume the
        stream after the camera or the link was away."""
        reg = gev.REG
        while not self.closing:
            time.sleep(1.0)
            try:
                with self.lock:
                    ccp, sent, overflows, bad = self.gvcp.read_regs(
                        gev.BS_CCP, reg["FRAMES_SENT"], reg["CAPTURE_OVERFLOWS"],
                        reg["CAPTURE_BAD_FRAMES"])
                    self.device = dict(frames_sent=sent, overflows=overflows, bad_frames=bad)
                    if not ccp & (gev.CCP_CONTROL | 1):          # the camera dropped us
                        self.gvcp.take_control()
                        self.read_config()
                        if self.want_stream:
                            self.start()
                    elif self.want_stream:
                        self.open_firewall()
                self.online, self.error = True, ""
            except (TimeoutError, OSError):
                self.online, self.error = False, "The camera does not answer."
            except gev.GevError as e:
                self.online, self.error = True, str(e)

    def close(self):
        self.closing = True
        try:
            with self.lock:
                gev.stop_stream(self.gvcp)
                self.gvcp.release()
        except (TimeoutError, OSError, gev.GevError):
            pass

    # ── Stream ────────────────────────────────────────────────────────────
    def receive(self):
        sock = self.rx.sock
        cur = buf = None
        size = got = 0
        while not self.closing:
            try:
                pkt = sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:                    # Windows: ICMP error on a UDP socket
                continue
            if len(pkt) < 8:
                continue
            _, block, info = struct.unpack_from(">HHI", pkt)
            kind, pid = info >> 24, info & 0xFFFFFF
            self.last_packet = time.monotonic()
            self.stats["packets"] += 1
            if kind == 1 and len(pkt) >= 44:                       # leader
                _, _, _, _, pixfmt, w, h, ox, oy = struct.unpack_from(">HHIIIIIII", pkt, 8)
                if w * h == 0 or w * h > 64 << 20:
                    cur = None
                    continue
                if cur is not None:
                    self.stats["incomplete"] += 1                  # its trailer was lost
                if self.last_block is not None:
                    self.stats["missing"] += (block - self.last_block - 1) % 0xFFFF
                self.last_block = block
                size, got = w * h * (3 if pixfmt == gev.RGB8 else 1), 0
                buf = bytearray(size)
                cur = dict(block=block, width=w, height=h, offset_x=ox, offset_y=oy,
                           pixel_format=pixfmt)
            elif cur is None or block != cur["block"]:
                continue                                           # joined mid-frame
            elif kind == 3:                                        # payload
                n = len(pkt) - 8
                off = (pid - 1) * self.chunk
                if pid >= 1 and off + n <= size:
                    buf[off:off + n] = memoryview(pkt)[8:]
                    got += n
            elif kind == 2:                                        # trailer
                cur["complete"] = got == size
                self.stats["frames"] += 1
                if not cur["complete"]:
                    self.stats["incomplete"] += 1
                with self.frame_cond:
                    self.seq += 1
                    self.frame = (self.seq, cur, buf)
                    self.arrivals = self.arrivals[-19:] + [time.monotonic()]
                    self.frame_cond.notify_all()
                cur = buf = None

    def next_frame(self, after, timeout=2.0):
        """The latest frame once its number differs from `after`, else None."""
        with self.frame_cond:
            self.frame_cond.wait_for(
                lambda: self.frame is not None and self.frame[0] != after, timeout)
            if self.frame is None or self.frame[0] == after:
                return None
            return self.frame

    def state(self):
        now = time.monotonic()
        with self.frame_cond:
            t = [a for a in self.arrivals if now - a < 5.0]
        fps = (len(t) - 1) / (t[-1] - t[0]) if len(t) > 1 and t[-1] > t[0] else 0.0
        hint = self.error
        if not hint and self.want_stream and now - self.stream_started > 3.0 \
                and now - self.last_packet > 3.0:
            hint = ("The camera is streaming, but no packet arrives at "
                    f"{self.local_ip}:{self.rx.port}. ")
            hint += ("Check the firewall of this PC." if self.source_port else
                     "Allow Python in the firewall of this PC (inbound UDP), "
                     "or update camd on the board (make run-camd).")
        return dict(camera=dict(self.info, host=self.host, local_ip=self.local_ip),
                    online=self.online, streaming=self.want_stream, hint=hint,
                    config=self.config, stats=dict(self.stats, fps=round(fps, 2), **self.device))


class Handler(BaseHTTPRequestHandler):
    cam = None                                 # set by main()
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, status, body=b"", ctype="application/json", headers=()):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def reply_json(self, obj, status=200):
        self.reply(status, json.dumps(obj).encode())

    def local_request(self):
        """Refuse requests a web page on another site made the browser send."""
        host = self.headers.get("Host", "").rsplit(":", 1)[0]
        if host in ("127.0.0.1", "localhost"):
            return True
        self.reply_json(dict(error="forbidden"), 403)
        return False

    def do_GET(self):
        if not self.local_request():
            return
        path, _, query = self.path.partition("?")
        if path == "/":
            self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/state":
            self.reply_json(self.cam.state())
        elif path == "/frame":
            try:
                after = int(dict(q.split("=", 1) for q in query.split("&") if "=" in q)
                            .get("after", 0))
            except ValueError:
                after = 0
            frame = self.cam.next_frame(after)
            if frame is None:
                self.reply(204)
                return
            seq, h, data = frame
            self.reply(200, data, "application/octet-stream", (
                ("X-Seq", seq), ("X-Block", h["block"]), ("X-Width", h["width"]),
                ("X-Height", h["height"]), ("X-Pixel-Format", h["pixel_format"]),
                ("X-Complete", int(h["complete"]))))
        else:
            self.reply_json(dict(error="not found"), 404)

    def do_POST(self):
        if not self.local_request():
            return
        cam = self.cam
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or "{}")
            if self.path == "/api/start":
                cam.start()
            elif self.path == "/api/stop":
                cam.stop()
            elif self.path == "/api/config":
                cam.configure(body)
            else:
                self.reply_json(dict(error="not found"), 404)
                return
            self.reply_json(cam.state())
        except gev.GevError as e:
            names = {gev.INVALID_PARAMETER: "the camera rejected a value",
                     gev.BUSY: "the camera is busy", gev.ACCESS_DENIED: "access denied"}
            self.reply_json(dict(cam.state(), error=names.get(e.status, str(e))), 400)
        except (TimeoutError, OSError):
            self.reply_json(dict(cam.state(), error="the camera does not answer"), 504)
        except (ValueError, TypeError, AttributeError) as e:
            self.reply_json(dict(cam.state(), error=f"bad request: {e}"), 400)


def find_camera(port):
    cams = gev.discover_all(port)
    if not cams:
        ips = ", ".join(gev.local_ips()) or "none"
        sys.exit("No camera found.\n"
                 f"  Addresses of this PC: {ips}\n"
                 "  The PC needs an address in the camera's subnet (for a board at\n"
                 "  192.168.10.2, set the network adapter to 192.168.10.1, mask\n"
                 "  255.255.255.0), and camd must run on the board.\n"
                 "  If the firewall hides the answer, name the camera: --host <ip>")
    for cam in cams:
        print(f"Found {cam['manufacturer']} {cam['model']} at {cam['addr']}")
    return cams[0]["addr"]


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", help="camera address (default: search every interface)")
    p.add_argument("--port", type=int, default=gev.GVCP_PORT, help="GVCP port")
    p.add_argument("--http-port", type=int, default=8018, help="port of the viewer page")
    p.add_argument("--packet-size", type=int, default=1500,
                   help="GVSP packet size; above 1500 the PC's adapter needs jumbo frames")
    p.add_argument("--no-browser", action="store_true", help="do not open the page")
    p.add_argument("--no-start", action="store_true", help="do not start the stream")
    args = p.parse_args()

    host = args.host or find_camera(args.port)
    try:
        cam = Camera(host, args.port, args.packet_size)
    except TimeoutError:
        sys.exit(f"No answer from {host}:{args.port}. Is camd running, and is this PC "
                 "in the camera's subnet?")
    except gev.GevError as e:
        if e.status != gev.ACCESS_DENIED:
            raise
        sys.exit(f"{host} is controlled by another application. Close it and try again.")

    Handler.cam = cam
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.http_port), Handler)
    except OSError as e:
        cam.close()
        sys.exit(f"Cannot serve on port {args.http_port} ({e}); try --http-port.")
    server.daemon_threads = True
    url = f"http://127.0.0.1:{args.http_port}/"
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    c = cam.config
    print(f"Camera {cam.info['model']} at {host}: {c['width']}x{c['height']}, "
          f"{c['fps']:g} fps (max {c['fps_max']:g}); receiving on {cam.local_ip}:{cam.rx.port}")
    print(f"Viewer: {url}   (Ctrl+C to stop)")
    try:
        if not args.no_start:
            cam.start()
        if not args.no_browser:
            webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        cam.close()
        print("\nStream stopped, camera released.")


if __name__ == "__main__":
    main()
