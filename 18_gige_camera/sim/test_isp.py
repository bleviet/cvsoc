"""cocotb tests of the image pipeline in hdl/cam_pix.vhd, through
cam_frame_writer: a model of the D5M's bus sends 12-bit frames, and the bytes
that land in the frame buffers, and the statistics registers, must equal
sim/isp_model.py exactly.

Run with: python3 sim/run.py --isp
"""

import random

import cocotb
import numpy as np
from cocotb.triggers import ClockCycles, FallingEdge

import isp_model
from test_cam_frame_writer import (BAD_FRAMES, CAP_FLAGS, CAP_FRAMES, CAP_OVERFLOWS, CTRL, D5M,
                                   SENSOR_CAPTURE, SENSOR_CTRL, SENSOR_RESET_N, SENSOR_TRIM,
                                   SENSOR_XCLK, sensor_setup, wait_frames)

# CSR word indices of the ISP
ISP_CTRL, ISP_BLACK, ISP_GAIN_R, ISP_GAIN_G, ISP_GAIN_B, ISP_CCM = 26, 27, 28, 29, 30, 31
ISP_COMMIT, ISP_GAMMA, PHASE, CLK_DIV, CAP_BITS0, STAT = 40, 41, 42, 43, 44, 48
CAP_PIXCLK = 60

FMT = {"raw": 0, "rgb": 1, "mono": 2}
BASE, STRIDE = 0x3C000000, 0x10000


def scene(w, h, seed):
    """A frame with smooth areas, edges, saturated and dark pixels."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w]
    img = 400 + 40 * x + 25 * y + rng.integers(0, 600, (h, w))
    img[:, w // 2:] += 900                      # vertical edge
    img[h // 4:h // 2, w // 4:w // 2] = 4095    # saturated block
    img[0:2, 0:4] = rng.integers(0, 60, (2, 4))  # below the black level
    img[-2:, -3:] = 4080 + rng.integers(0, 16, (2, 3))
    return np.clip(img, 0, 4095).astype(np.int64)


async def load_isp(csr, fmt="rgb", log2=0, black=0, gains=(256, 256, 256),
                   m=isp_model.UNIT_MATRIX, table=None):
    await csr.write(ISP_CTRL, FMT[fmt] | (log2 << 4))
    await csr.write(ISP_BLACK, black)
    for i, g in enumerate(gains):
        await csr.write(ISP_GAIN_R + i, g)
    for i, c in enumerate(m):
        await csr.write(ISP_CCM + i, c & 0x1FFF)
    await csr.write(ISP_COMMIT, 1)
    if table is not None:
        for i, v in enumerate(table):
            await csr.write(ISP_GAMMA, (i << 16) | int(v))


async def run_frames(dut, raw, fmt, log2=0, frames=2, table=None, **isp):
    """Send `frames` copies of `raw`; return (mem, csr, d5m, expected bytes)."""
    h, w = raw.shape
    ow, oh = w >> log2, h >> log2
    table = isp_model.linear_table() if table is None else table
    mem, csr, d5m = await sensor_setup(dut, 10, ow, oh, count=2)
    await load_isp(csr, fmt, log2, table=table, **isp)
    await ClockCycles(dut.clk, 10)
    await csr.write(CTRL, 1)
    for _ in range(frames):
        await d5m.frame(w, h, pixel=lambda x, y, n: int(raw[y, x]))
    await wait_frames(csr, frames)
    await ClockCycles(dut.clk, 100)
    assert await csr.read(BAD_FRAMES) == 0
    assert await csr.read(CAP_OVERFLOWS) == 0
    assert await csr.read(CAP_FLAGS) == 0
    return mem, csr, d5m, isp_model.process(raw, fmt, log2=log2, table=table, **isp)


def diff(got, want, bpp, w):
    """Where two frames differ, for the assertion message."""
    bad = [i for i in range(len(want)) if got[i] != want[i]]
    if not bad:
        return ""
    i = bad[0]
    return (f"{len(bad)} of {len(want)} bytes differ, first at pixel "
            f"({(i // bpp) % w}, {i // bpp // w}) byte {i % bpp}: got {got[i]}, want {want[i]}")


@cocotb.test()
async def test_unit_settings_rgb(dut):
    """Demosaic only: unit gains and matrix, linear table."""
    raw = scene(64, 16, 1)
    mem, csr, d5m, want = await run_frames(dut, raw, "rgb")
    for buf in (0, 1):
        got = mem.read(BASE + buf * STRIDE, len(want))
        assert got == want, diff(got, want, 3, 64)


@cocotb.test()
async def test_full_pipeline_rgb(dut):
    """Black level, gains, a matrix with negative terms, and the sRGB table."""
    raw = scene(64, 16, 2)
    m = (1638, -461, -153, -287, 1536, -225, -51, -563, 1638)
    mem, csr, d5m, want = await run_frames(dut, raw, "rgb", black=168, gains=(390, 256, 471),
                                           m=m, table=isp_model.srgb_table())
    got = mem.read(BASE + STRIDE, len(want))
    assert got == want, diff(got, want, 3, 64)


@cocotb.test()
async def test_mono(dut):
    raw = scene(64, 16, 3)
    mem, csr, d5m, want = await run_frames(dut, raw, "mono", black=100, gains=(300, 256, 350),
                                           table=isp_model.srgb_table())
    got = mem.read(BASE + STRIDE, len(want))
    assert got == want, diff(got, want, 1, 64)


@cocotb.test()
async def test_binning_2_and_4(dut):
    raw = scene(64, 16, 4)
    mem, csr, d5m, want = await run_frames(dut, raw, "rgb", log2=1, black=50, gains=(300, 256, 350))
    got = mem.read(BASE + STRIDE, len(want))
    assert got == want, diff(got, want, 3, 32)
    # Reconfigure to 4x4 without a reset: 64x16 -> 16x4.
    from test_cam_frame_writer import HEIGHT, WIDTH
    await csr.write(CTRL, 0)
    await ClockCycles(dut.clk, 50)
    await csr.write(WIDTH, 16)
    await csr.write(HEIGHT, 4)
    await csr.write(ISP_CTRL, FMT["mono"] | (2 << 4))
    await csr.write(CTRL, 1)
    for _ in range(2):
        await d5m.frame(64, 16, pixel=lambda x, y, n: int(raw[y, x]))
    await wait_frames(csr, 2)
    want = isp_model.process(raw, "mono", black=50, gains=(300, 256, 350), log2=2)
    last = (await csr.read(2) >> 8) & 0xF
    got = mem.read(BASE + last * STRIDE, len(want))
    assert got == want, diff(got, want, 1, 16)
    assert await csr.read(BAD_FRAMES) == 0


@cocotb.test()
async def test_statistics(dut):
    """AE/AWB sums and the per-position OR/AND, in raw and in RGB mode."""
    raw = scene(64, 16, 5)
    raw[8:12, 40:60] = 1800                     # a neutral patch
    black, gains = 120, (256, 256, 256)
    mem, csr, d5m, want = await run_frames(dut, raw, "raw", black=black, gains=gains)
    assert mem.read(BASE + STRIDE, 64 * 16) == bytes((raw >> 4).astype(np.uint8).tobytes())

    async def read_stats():
        v = [await csr.read(STAT + i) for i in range(12)]
        w = [v[2 * i] | (v[2 * i + 1] << 32) for i in range(6)]
        return dict(n=w[0] >> 40, g=w[0] & (2**40 - 1), r=w[1], b=w[2],
                    grey_n=w[3] >> 40, grey_g=w[3] & (2**40 - 1), grey_r=w[4], grey_b=w[5])

    model = isp_model.stats(raw, black, gains)
    assert model["grey_n"] > 20 and model["n"] < 64 * 16 // 4, model   # the scene exercises both
    assert await read_stats() == model
    for p in range(4):
        px = raw[p // 2::2, p % 2::2]
        bits = await csr.read(CAP_BITS0 + p)
        assert bits & 0xFFF == int(np.bitwise_or.reduce(px, axis=None))
        assert bits >> 16 == int(np.bitwise_and.reduce(px, axis=None))

    # New gains apply to a whole frame, after COMMIT.
    gains = (410, 256, 300)
    for i, g in enumerate(gains):
        await csr.write(ISP_GAIN_R + i, g)
    await d5m.frame(64, 16, pixel=lambda x, y, n: int(raw[y, x]))
    await ClockCycles(dut.clk, 100)
    assert await read_stats() == model, "gains used before COMMIT"
    await csr.write(ISP_COMMIT, 1)
    await ClockCycles(dut.clk, 10)
    await d5m.frame(64, 16, pixel=lambda x, y, n: int(raw[y, x]))
    await ClockCycles(dut.clk, 100)
    assert await read_stats() == isp_model.stats(raw, black, gains)


@cocotb.test()
async def test_trim_and_slow_pixel_clock(dut):
    """Mirrored readout (trim) into the ISP, with the sensor at half and at a
    quarter of the sampling clock."""
    raw = scene(64, 16, 6)
    full = np.zeros((18, 66), dtype=np.int64)
    full[1:17, 1:65] = raw
    full[0, :] = 4095
    full[:, 0] = 4095
    mem, csr, d5m = await sensor_setup(dut, 10, 64, 16, count=2)
    await load_isp(csr, "rgb", black=64, gains=(300, 256, 350), table=isp_model.linear_table())
    want = isp_model.process(raw, "rgb", black=64, gains=(300, 256, 350))
    for div in (1, 2):
        await csr.write(CTRL, 0)
        await csr.write(CLK_DIV, div | 2 << 4)
        await csr.write(SENSOR_CTRL, SENSOR_RESET_N | SENSOR_XCLK | SENSOR_CAPTURE | SENSOR_TRIM)
        await ClockCycles(dut.clk, 20)
        d5m.hold = 1 << div
        await csr.write(CTRL, 1)
        before = await csr.read(3)
        for _ in range(2):
            await d5m.frame(66, 18, pixel=lambda x, y, n: int(full[y, x]))
        await wait_frames(csr, before + 2)
        last = (await csr.read(2) >> 8) & 0xF
        got = mem.read(BASE + last * STRIDE, len(want))
        assert got == want, (div, diff(got, want, 3, 64))
        assert await csr.read(BAD_FRAMES) == 0


@cocotb.test()
async def test_phase_stepper(dut):
    """PHASE steps the PLL: one phase_en pulse per step, direction on updn."""
    mem, csr, d5m = await sensor_setup(dut, 10, 64, 16)
    pulses = []

    async def count():
        prev = 0
        while True:
            await FallingEdge(dut.clk)
            en = int(dut.pll_phase_en.value)
            if en and not prev:
                pulses.append((int(dut.pll_updn.value), int(dut.pll_cntsel.value)))
            prev = en

    cocotb.start_soon(count())
    await csr.write(PHASE, 5 | (1 << 16))
    assert await csr.read(PHASE) >> 31 == 1
    await ClockCycles(dut.clk, 5 * 64 + 20)
    assert await csr.read(PHASE) == 1 << 30 | 5      # idle, PLL locked, position +5
    await csr.write(PHASE, 3)
    await ClockCycles(dut.clk, 3 * 64 + 20)
    assert await csr.read(PHASE) & 0xFFFF == 2
    assert pulses == [(1, 0)] * 5 + [(0, 0)] * 3
