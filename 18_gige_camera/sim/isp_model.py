"""Bit-exact model of the FPGA's image pipeline (hdl/cam_pix.vhd and the
isp_* stages), in NumPy integers.

The RTL tests compare frames and statistics from the simulated hardware with
these functions, byte for byte. Each function is one stage, in the order of
the pipeline:

    raw 12 bit -> black_wb -> demosaic -> ccm -> binning -> gamma -> RGB8/Mono8
                     |
                     +-> stats (auto exposure / auto white balance sums)

Images are arrays indexed [y, x]; the Bayer pattern is G R / B G.
"""

import numpy as np

UNIT_MATRIX = (1024, 0, 0, 0, 1024, 0, 0, 0, 1024)


def srgb_table():
    """Linear 12 bit -> sRGB 8 bit, the table camd loads by default."""
    x = np.arange(4096) / 4095.0
    y = np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1 / 2.4) - 0.055)
    return np.clip(np.floor(y * 255.0 + 0.5), 0, 255).astype(np.uint8)


def linear_table():
    return (np.arange(4096) >> 4).astype(np.uint8)


def black_wb(raw, black=0, gains=(256, 256, 256)):
    """Black level, then white balance. gains = (R, G, B) in 1/256.
    Returns (values 0..4095, saturated flags)."""
    raw = np.asarray(raw, dtype=np.int64)
    gain = np.empty(raw.shape, dtype=np.int64)
    gain[0::2, 0::2] = gains[1]
    gain[0::2, 1::2] = gains[0]
    gain[1::2, 0::2] = gains[2]
    gain[1::2, 1::2] = gains[1]
    v = np.maximum(raw - black, 0)
    out = np.minimum((v * gain + 128) >> 8, 4095)
    return out, (raw >> 4) == 0xFF


def demosaic(bayer):
    """Malvar-He-Cutler; borders mirrored. Returns (r, g, b), 0..4095."""
    p = np.pad(np.asarray(bayer, dtype=np.int64), 2, mode="reflect")
    h, w = bayer.shape

    def t(dy, dx):
        return p[2 + dy:2 + dy + h, 2 + dx:2 + dx + w]

    c = t(0, 0)
    hs = t(0, -1) + t(0, 1)
    vs = t(-1, 0) + t(1, 0)
    ds = t(-1, -1) + t(-1, 1) + t(1, -1) + t(1, 1)
    h2 = t(0, -2) + t(0, 2)
    v2 = t(-2, 0) + t(2, 0)

    def fin(v):
        return np.clip((v + 8) >> 4, 0, 4095)

    fc = fin(16 * c)
    fg = fin(8 * c + 4 * (hs + vs) - 2 * (h2 + v2))
    fh = fin(10 * c + 8 * hs - 2 * ds - 2 * h2 + v2)
    fv = fin(10 * c + 8 * vs - 2 * ds - 2 * v2 + h2)
    fd = fin(12 * c + 4 * ds - 3 * (h2 + v2))

    r = np.empty((h, w), dtype=np.int64)
    g = np.empty((h, w), dtype=np.int64)
    b = np.empty((h, w), dtype=np.int64)
    for (ys, xs, rr, gg, bb) in ((0, 0, fh, fc, fv),     # green, red left and right
                                 (0, 1, fc, fg, fd),     # red
                                 (1, 0, fd, fg, fc),     # blue
                                 (1, 1, fv, fc, fh)):    # green, blue left and right
        r[ys::2, xs::2] = rr[ys::2, xs::2]
        g[ys::2, xs::2] = gg[ys::2, xs::2]
        b[ys::2, xs::2] = bb[ys::2, xs::2]
    return r, g, b


def ccm(rgb, m=UNIT_MATRIX):
    """3x3 matrix in 1/1024, rows R', G', B'."""
    r, g, b = rgb
    return tuple(np.clip((m[3 * i] * r + m[3 * i + 1] * g + m[3 * i + 2] * b + 512) >> 10, 0, 4095)
                 for i in range(3))


def binning(rgb, log2=0):
    """Mean of 2**log2 x 2**log2 blocks, rounded."""
    if log2 == 0:
        return rgb
    f = 1 << log2
    out = []
    for ch in rgb:
        h, w = ch.shape
        s = ch.reshape(h // f, f, w // f, f).sum(axis=(1, 3))
        out.append((s + (f * f) // 2) >> (2 * log2))
    return tuple(out)


def gamma(rgb, table):
    return tuple(np.asarray(table, dtype=np.int64)[ch] for ch in rgb)


def luma(rgb8):
    r, g, b = rgb8
    return (77 * r + 150 * g + 29 * b + 128) >> 8


def process(raw, fmt="rgb", black=0, gains=(256, 256, 256), m=UNIT_MATRIX, log2=0, table=None):
    """The whole pipeline: 12-bit raw frame -> the bytes cam_frame_writer
    stores (RGB8: R, G, B per pixel; Mono8: luma)."""
    table = linear_table() if table is None else table
    v, _ = black_wb(raw, black, gains)
    rgb8 = gamma(binning(ccm(demosaic(v), m), log2), table)
    if fmt == "mono":
        return luma(rgb8).astype(np.uint8).tobytes()
    return np.stack(rgb8, axis=-1).astype(np.uint8).tobytes()


def stats(raw, black=0, gains=(256, 256, 256)):
    """The sums of isp_stats: dict with the unsaturated cells ('n', 'g', 'r',
    'b') and the near-neutral ones ('grey_n', 'grey_g', 'grey_r', 'grey_b')."""
    v, sat = black_wb(raw, black, gains)
    g = (v[0::2, 0::2] + v[1::2, 1::2]) >> 1
    r = v[0::2, 1::2]
    b = v[1::2, 0::2]
    ok = ~(sat[0::2, 0::2] | sat[0::2, 1::2] | sat[1::2, 0::2] | sat[1::2, 1::2])
    grey = ok & (4 * r >= 3 * g) & (16 * r <= 21 * g) & (4 * b >= 3 * g) & (16 * b <= 21 * g) & (g >= 256)
    return dict(n=int(ok.sum()), g=int(g[ok].sum()), r=int(r[ok].sum()), b=int(b[ok].sum()),
                grey_n=int(grey.sum()), grey_g=int(g[grey].sum()),
                grey_r=int(r[grey].sum()), grey_b=int(b[grey].sum()))
