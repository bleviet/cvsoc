/*
 * mt9p001.c — MT9P001 timing model and configuration (see mt9p001.h).
 */
#define _POSIX_C_SOURCE 199309L
#include <math.h>
#include <time.h>

#include "mt9p001.h"

static double clampd(double v, double lo, double hi)
{
    return v < lo ? lo : v > hi ? hi : v;
}

/* Analog gain in 1/8 steps, with the 2x multiplier above 7.875. Beyond the
 * analog maximum (15.75) the digital gain takes over, 1 + n/8 with n up to
 * 120: white balance still works when the exposure needs all the analog
 * gain (red or blue gain = gain * ratio). */
static uint16_t gain_code(double gain)
{
    unsigned digital;

    gain = clampd(gain, 1.0, MT9P001_GAIN_MAX);
    if (gain <= 63 / 8.0)
        return (uint16_t)clampd(round(gain * 8), 8, 63);
    if (gain <= 15.75)
        return (uint16_t)(1u << 6 | (unsigned)clampd(round(gain * 4), 8, 63));
    digital = (unsigned)clampd(round((gain / 15.75 - 1.0) * 8), 0, 120);
    return (uint16_t)(digital << 8 | 1u << 6 | 63);
}

static uint32_t binning(const struct mt9p001_mode *m)
{
    return m->binning == 2 || m->binning == 4 ? m->binning : 1;
}

/* Rows binned together (Row_Bin + 1). */
static uint32_t row_bin(const struct mt9p001_mode *m)
{
    return m->skip_rows ? 1 : binning(m);
}

/* HBmin of a mode from the measured one (no binning): see mt9p001.h. */
static uint32_t hb_min(const struct mt9p001_mode *m)
{
    return m->hb_min + MT9P001_ROW_BIN_HB * (row_bin(m) - 1) - (40 - 40 / binning(m));
}

double mt9p001_max_frame_rate(const struct mt9p001_mode *m)
{
    double lrow = (m->width + 2 * MT9P001_TRIM) / 2.0 + hb_min(m);

    return m->pixclk_hz / (2.0 * lrow * (m->height + 2 * MT9P001_TRIM + MT9P001_VB_MIN));
}

/* Where a binned window starts, relative to the unbinned one. Columns: the
 * trim columns move outwards, so the kept image is the active array (window
 * columns 14..2609 and 12..2611). Rows, measured on the board with the
 * mirrored readout (2026-12-19): 2x needs Row_Start = 4n + 2, and 50 is the
 * only start with a clean first and last row. 4x with binned rows reads a
 * few rows beyond the window's top; its first row is dark unless the
 * window ends 8 rows lower, which the array has no room for at 486 rows:
 * hence MT9P001_BIN4_HEIGHT_MAX, and Row_Start = 44 (8n + 4) at full height. */
#define ROW_START_ADJUST(bin)    ((bin) == 4 ? -18 : (bin) == 2 ? -4 : 0)
#define COLUMN_START_ADJUST(bin) ((bin) == 1 ? 0 : -(int)(bin))

void mt9p001_compute(const struct mt9p001_mode *m, struct mt9p001_regs *r)
{
    double period = m->pixclk_hz / m->frame_rate;     /* frame time, pixclks */
    /* The sensor sends the trim pixels too (see MT9P001_TRIM). */
    uint32_t w2 = m->width / 2 + MT9P001_TRIM, h = m->height + 2 * MT9P001_TRIM;
    uint32_t bin = binning(m), rbin = row_bin(m);
    uint32_t so = MT9P001_SHUTTER_OVERHEAD + MT9P001_ROW_BIN_SO * (rbin - 1);
    uint32_t lrow = w2 + hb_min(m), hb = 1, vb, sw;

    /* Shortest rows first; lengthen them only if the vertical blank alone
     * cannot stretch the frame far enough. */
    vb = (uint32_t)clampd(round(period / (2.0 * lrow) - h), MT9P001_VB_MIN, 1e9);
    if (vb > MT9P001_VB_MAX) {
        lrow = (uint32_t)ceil(period / (2.0 * (h + MT9P001_VB_MAX)));
        hb = lrow - w2;
        if (hb > MT9P001_HB_MAX)
            hb = MT9P001_HB_MAX;
        lrow = w2 + hb;
        vb = (uint32_t)clampd(round(period / (2.0 * lrow) - h),
                              MT9P001_VB_MIN, MT9P001_VB_MAX);
    }

    /* Shutter width in rows; at most one row less than the frame so the
     * exposure does not lengthen it (VBmin = SW - H + 1). */
    sw = (uint32_t)clampd(round((m->exposure_us * 1e-6 * m->pixclk_hz / 2.0 + so) / lrow),
                          1, h + vb - 1);

    /* Mirrored readout: the last row and column of the window come first.
     * Offsets count from the top left of the upright image. The window is
     * the kept image shifted by one pixel towards higher rows and columns,
     * plus the trim; at full size, the kept image includes one border row
     * and column (rows and columns 1998 and 2608) instead of the first active
     * ones.
     * With binning, one output pixel covers `bin` sensor pixels in each
     * direction; the window grows by that factor (trim included) and starts
     * where the sensor allows a binned, mirrored readout to start. */
    r->row_start     = (uint16_t)(MT9P001_ROW_START_ACTIVE + MT9P001_ACTIVE_HEIGHT -
                                  bin * (m->offset_y + m->height) + ROW_START_ADJUST(bin));
    r->column_start  = (uint16_t)(MT9P001_COLUMN_START_ACTIVE + MT9P001_ACTIVE_WIDTH -
                                  bin * (m->offset_x + m->width) + COLUMN_START_ADJUST(bin));
    r->row_size      = (uint16_t)(bin * h - 1);
    r->column_size   = (uint16_t)(bin * 2 * w2 - 1);
    r->row_addr_mode    = (uint16_t)((rbin - 1) << 4 | (bin - 1));
    r->column_addr_mode = (uint16_t)((bin - 1) << 4 | (bin - 1));
    r->horz_blank    = (uint16_t)(hb - 1);
    r->vert_blank    = (uint16_t)(vb - 1);
    r->shutter_upper = (uint16_t)(sw >> 16);
    r->shutter_lower = (uint16_t)sw;
    r->gain_green    = gain_code(m->gain);
    r->gain_red      = gain_code(m->gain * m->wb_red);
    r->gain_blue     = gain_code(m->gain * m->wb_blue);
    r->line_pixclks  = 2 * lrow;
    r->frame_rate    = m->pixclk_hz / (2.0 * lrow * (h + vb));
    r->exposure_us   = (sw * (double)lrow - so) * 2.0 / m->pixclk_hz * 1e6;
}

double mt9p001_pll(double xclkin_hz, double pixclk_hz, struct mt9p001_pll *pll)
{
    double best = 0.0, best_vco = 0.0;
    int best_even = 0;

    /* Nearest to the target; among equals an even P1, then the lowest VCO
     * frequency. Measured on the D5M with XCLKIN = 24 MHz: the sensor sends
     * well-formed frames with M/N = 8 (VCO 192 MHz) and P1 = 2, 4 or 6, and
     * lines of varying length with P1 = 3 and with a VCO of 256, 288 or
     * 320 MHz, though the datasheet allows 180 to 360 MHz. */
    for (unsigned n = 1; n <= 64; n++) {
        double ref = xclkin_hz / n;

        if (ref < 2e6 || ref > 13.5e6)
            continue;
        for (unsigned m = 16; m <= 255; m++) {
            double vco = ref * m, err, best_err = fabs(best - pixclk_hz);
            unsigned p1;
            int even;

            if (vco < 180e6 || vco > 360e6)
                continue;
            p1 = (unsigned)clampd(round(vco / pixclk_hz), 1, 128);
            err = fabs(vco / p1 - pixclk_hz);
            even = p1 % 2 == 0;
            if (err < best_err - 0.5 ||
                (err < best_err + 0.5 &&
                 (even > best_even ||
                  (even == best_even && vco < best_vco - 0.5)))) {
                best = vco / p1;
                best_vco = vco;
                best_even = even;
                *pll = (struct mt9p001_pll){ m, n, p1 };
            }
        }
    }
    return fabs(best / pixclk_hz - 1.0) <= 0.01 ? best : 0.0;
}

/* ── I2C ─────────────────────────────────────────────────────────────────── */

static int wr(struct i2c_bus *b, uint8_t reg, uint16_t v)
{
    return i2c_write16(b, MT9P001_I2C_ADDR, reg, v);
}

/* Output_Control without Synchronize_Changes. */
static uint16_t output_control = MT9P001_OUTPUT_CONTROL_CHIP_ENABLE |
                                 MT9P001_DOUT_SLEW_DEFAULT << 10 |
                                 MT9P001_PIXCLK_SLEW_DEFAULT << 7;

void mt9p001_output_slew(unsigned dout, unsigned pixclk)
{
    output_control = (uint16_t)(MT9P001_OUTPUT_CONTROL_CHIP_ENABLE |
                                (dout & 7) << 10 | (pixclk & 7) << 7);
}

double mt9p001_gain_value(uint16_t code)
{
    double analog = (code & 0x3F) / 8.0 * ((code & 0x40) ? 2.0 : 1.0);

    return analog * (1.0 + ((code >> 8) & 0x7F) / 8.0);
}

static int write_gains(struct i2c_bus *b, const struct mt9p001_regs *r)
{
    return wr(b, MT9P001_GREEN1_GAIN, r->gain_green) | wr(b, MT9P001_GREEN2_GAIN, r->gain_green) |
           wr(b, MT9P001_RED_GAIN, r->gain_red) | wr(b, MT9P001_BLUE_GAIN, r->gain_blue);
}

int mt9p001_probe(struct i2c_bus *b, uint16_t *chip_version)
{
    i2c_recover(b);
    return i2c_read16(b, MT9P001_I2C_ADDR, MT9P001_CHIP_VERSION, chip_version);
}

/* Power the PLL, set its factors, give it time to lock, then switch to it. */
static int pll_start(struct i2c_bus *b, const struct mt9p001_pll *pll)
{
    struct timespec lock = { 0, 2000000 };          /* datasheet: 1 ms */
    int rc;

    rc = wr(b, MT9P001_PLL_CONTROL, MT9P001_PLL_OFF | MT9P001_PLL_POWER);
    rc |= wr(b, MT9P001_PLL_CONFIG_1, (uint16_t)(pll->m << 8 | (pll->n - 1)));
    rc |= wr(b, MT9P001_PLL_CONFIG_2, (uint16_t)(pll->p1 - 1));
    nanosleep(&lock, NULL);
    rc |= wr(b, MT9P001_PLL_CONTROL, MT9P001_PLL_OFF | MT9P001_PLL_POWER | MT9P001_PLL_USE);
    return rc;
}

int mt9p001_setup(struct i2c_bus *b, double xclkin_hz, double pixclk_hz)
{
    struct mt9p001_pll pll;

    if (pixclk_hz == xclkin_hz) {
        if (wr(b, MT9P001_PLL_CONTROL, MT9P001_PLL_OFF))
            return -1;
    } else {
        if (mt9p001_pll(xclkin_hz, pixclk_hz, &pll) == 0.0)
            return -1;
        if (pll_start(b, &pll))
            return -1;
    }

    /* Everything else stays at the power-up defaults: continuous ERS, no
     * skip or binning. */
    return wr(b, MT9P001_OUTPUT_CONTROL, output_control) |
           wr(b, MT9P001_PIXEL_CLOCK, 0) |
           wr(b, MT9P001_READ_MODE_2, MT9P001_READ_MODE_2_RUN) |
           wr(b, MT9P001_ROW_ADDR_MODE, 0) |
           wr(b, MT9P001_COL_ADDR_MODE, 0);
}

int mt9p001_apply(struct i2c_bus *b, const struct mt9p001_regs *r)
{
    int rc;

    /* Hold the changes and release them together at a frame boundary, then
     * restart so the next frame already uses them. */
    rc = wr(b, MT9P001_OUTPUT_CONTROL,
            output_control | MT9P001_SYNCHRONIZE_CHANGES);
    rc |= wr(b, MT9P001_ROW_START, r->row_start);
    rc |= wr(b, MT9P001_COLUMN_START, r->column_start);
    rc |= wr(b, MT9P001_ROW_SIZE, r->row_size);
    rc |= wr(b, MT9P001_COLUMN_SIZE, r->column_size);
    rc |= wr(b, MT9P001_ROW_ADDR_MODE, r->row_addr_mode);
    rc |= wr(b, MT9P001_COL_ADDR_MODE, r->column_addr_mode);
    rc |= wr(b, MT9P001_HORZ_BLANK, r->horz_blank);
    rc |= wr(b, MT9P001_VERT_BLANK, r->vert_blank);
    rc |= wr(b, MT9P001_SHUTTER_UPPER, r->shutter_upper);
    rc |= wr(b, MT9P001_SHUTTER_LOWER, r->shutter_lower);
    rc |= write_gains(b, r);
    rc |= wr(b, MT9P001_OUTPUT_CONTROL, output_control);
    rc |= wr(b, MT9P001_RESTART, 1);
    return rc ? -1 : 0;
}

int mt9p001_set_exposure(struct i2c_bus *b, const struct mt9p001_regs *r)
{
    int rc;

    rc = wr(b, MT9P001_OUTPUT_CONTROL,
            output_control | MT9P001_SYNCHRONIZE_CHANGES);
    rc |= wr(b, MT9P001_SHUTTER_UPPER, r->shutter_upper);
    rc |= wr(b, MT9P001_SHUTTER_LOWER, r->shutter_lower);
    rc |= write_gains(b, r);
    rc |= wr(b, MT9P001_OUTPUT_CONTROL, output_control);
    return rc ? -1 : 0;
}

int mt9p001_test_colors(struct i2c_bus *b, uint16_t green, uint16_t red, uint16_t blue)
{
    return wr(b, MT9P001_READ_MODE_2, MT9P001_READ_MODE_2_RUN & ~MT9P001_READ_MODE_2_DEFAULT) |
           wr(b, MT9P001_ROW_BLACK_OFFSET, 0) |
           wr(b, MT9P001_TEST_GREEN, green) | wr(b, MT9P001_TEST_RED, red) |
           wr(b, MT9P001_TEST_BLUE, blue) | wr(b, MT9P001_TEST_PATTERN, 0x0001);
}

int mt9p001_color_field(struct i2c_bus *b, int on, uint16_t value)
{
    if (!on)
        return wr(b, MT9P001_TEST_PATTERN, 0) |
               wr(b, MT9P001_READ_MODE_2, MT9P001_READ_MODE_2_RUN) |
               wr(b, MT9P001_ROW_BLACK_OFFSET, MT9P001_ROW_BLACK_OFFSET_DEFAULT);
    return wr(b, MT9P001_READ_MODE_2, MT9P001_READ_MODE_2_RUN & ~MT9P001_READ_MODE_2_DEFAULT) |
           wr(b, MT9P001_ROW_BLACK_OFFSET, 0) |
           wr(b, MT9P001_TEST_GREEN, value) | wr(b, MT9P001_TEST_RED, value) |
           wr(b, MT9P001_TEST_BLUE, value) | wr(b, MT9P001_TEST_PATTERN, 0x0001);
}
