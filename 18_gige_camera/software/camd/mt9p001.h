/*
 * mt9p001.h — the TRDB-D5M's MT9P001 sensor: register map, timing model and
 * configuration over I2C.
 *
 * Timing (MT9P001 datasheet, "Frame Time and Exposure"), in pixel clocks:
 *   row time    tROW   = 2 * LROW,  LROW = W/2 + max(HB, HBmin)
 *   frame time  tFRAME = (H + max(VB, VBmin)) * tROW
 *   exposure    tEXP   = SW * tROW - 2 * SO
 * with HB = Horizontal_Blank + 1, VB = Vertical_Blank + 1, SW the shutter
 * width in rows and SO = 398 the shutter overhead (no binning). HBmin is
 * measured on the board rather than taken from the datasheet: source_fpga.c
 * reads the line period of a full-width frame at start-up.
 *
 * Binning (2 or 4) reads the same field of view with 1/2 or 1/4 of the
 * columns and rows, which is what raises the frame rate: W and H above are
 * the output sizes. Columns are always binned (averaged), which costs
 * nothing. Rows are binned too, or only skipped:
 *   HBmin = 346 * (Row_Bin + 1) + 64 + 40 / (Column_Bin + 1)
 *   SO    = 208 * (Row_Bin + 1) + 190
 * so binned rows are longer (less aliasing and noise, lower frame rate)
 * than skipped ones. Line periods measured on the board at full width, in
 * PIXCLKs: 2x 2848 binned, 2156 skipped; 4x 3564 binned, 1488 skipped.
 */
#ifndef MT9P001_H
#define MT9P001_H

#include <stdint.h>

#include "i2c_bitbang.h"

#define MT9P001_I2C_ADDR        0x5D    /* 0xBA/0xBB on the bus (SADDR high) */

/* Registers */
#define MT9P001_CHIP_VERSION    0x00
#define MT9P001_ROW_START       0x01
#define MT9P001_COLUMN_START    0x02
#define MT9P001_ROW_SIZE        0x03
#define MT9P001_COLUMN_SIZE     0x04
#define MT9P001_HORZ_BLANK      0x05
#define MT9P001_VERT_BLANK      0x06
#define MT9P001_OUTPUT_CONTROL  0x07
#define MT9P001_SHUTTER_UPPER   0x08
#define MT9P001_SHUTTER_LOWER   0x09
#define MT9P001_PIXEL_CLOCK     0x0A
#define MT9P001_RESTART         0x0B
#define MT9P001_PLL_CONTROL     0x10
#define MT9P001_PLL_CONFIG_1    0x11    /* M << 8 | (N - 1) */
#define MT9P001_PLL_CONFIG_2    0x12    /* P1 - 1 */
#define MT9P001_READ_MODE_1     0x1E
#define MT9P001_READ_MODE_2     0x20
#define MT9P001_ROW_ADDR_MODE   0x22
#define MT9P001_COL_ADDR_MODE   0x23
#define MT9P001_GREEN1_GAIN     0x2B
#define MT9P001_BLUE_GAIN       0x2C
#define MT9P001_RED_GAIN        0x2D
#define MT9P001_GREEN2_GAIN     0x2E
#define MT9P001_GLOBAL_GAIN     0x35
#define MT9P001_ROW_BLACK_OFFSET 0x4B
#define MT9P001_TEST_PATTERN    0xA0    /* MT9P031-style test pattern block */
#define MT9P001_TEST_GREEN      0xA1
#define MT9P001_TEST_RED        0xA2
#define MT9P001_TEST_BLUE       0xA3

/* Output_Control: Chip_Enable, and the slew rates of DOUT (bits 12:10) and
 * PIXCLK (bits 9:7), 0 slowest to 7 fastest. Rev C of the datasheet does not
 * document bits 12:7; MT9P031-family sensors use them this way.
 *
 * The FPGA samples the bus with its own clock, phase-aligned by camd (see
 * hdl/d5m_capture.vhd), so PIXCLK itself is only observed and gets slow
 * edges: fast ones coupled into LINE_VALID on the D5M's ribbon cable when
 * PIXCLK still was the capture clock (2026-10-26). DOUT needs fast edges at
 * 96 MHz: mt9p001_output_slew() changes the default, and camd --sensor-test
 * prints the width of the data eye for each setting. */
#define MT9P001_OUTPUT_CONTROL_CHIP_ENABLE 0x0002
#define MT9P001_DOUT_SLEW_DEFAULT       7
#define MT9P001_PIXCLK_SLEW_DEFAULT     2
#define MT9P001_SYNCHRONIZE_CHANGES     0x0001
#define MT9P001_PLL_OFF                 0x0050   /* PLL_Control at reset */
#define MT9P001_PLL_POWER               0x0001
#define MT9P001_PLL_USE                 0x0002
#define MT9P001_INVERT_PIXEL_CLOCK      0x8000
#define MT9P001_READ_MODE_2_DEFAULT     0x0040   /* Row_BLC on */
#define MT9P001_MIRROR_ROW              0x8000
#define MT9P001_MIRROR_COLUMN           0x4000
/* Row_BLC on, rows and columns mirrored: the lens projects the scene upside
 * down, so reading the sensor backwards in both directions shows it upright
 * (as Terasic's D5M demos do). */
#define MT9P001_READ_MODE_2_RUN \
    (MT9P001_READ_MODE_2_DEFAULT | MT9P001_MIRROR_ROW | MT9P001_MIRROR_COLUMN)
#define MT9P001_ROW_BLACK_OFFSET_DEFAULT 0x0028

/* The 2592 x 1944 active image starts at column 16, row 54 (datasheet
 * Tables 4 and 5). Unmirrored, its first row reads G1 R G1 R..., so the CFA
 * is GR. Mirrored, readout starts at Row_Start + Row_Size and Column_Start +
 * Column_Size; the starts must be even and the sizes odd, so it starts on an
 * odd row and column and the order becomes G B / R G (measured: the Red_Gain
 * register acted on the pixels below the first G). mt9p001_compute therefore
 * asks for a window one pixel larger on every side, and d5m_capture's trim
 * drops the first and last line and column: the first pixel kept is a G1,
 * and the output stays GR. */
#define MT9P001_TRIM                1       /* extra pixels on each side */
#define MT9P001_COLUMN_START_ACTIVE 16
#define MT9P001_ROW_START_ACTIVE    54
#define MT9P001_ACTIVE_WIDTH        2592
#define MT9P001_ACTIVE_HEIGHT       1944

/* Binning 4: the image is at most this high, not 1944 / 4 = 486 (see
 * ROW_START_ADJUST in mt9p001.c). */
#define MT9P001_BIN4_HEIGHT_MAX     484
#define MT9P001_GAIN_MAX            (15.75 * 16)    /* analog x digital */

#define MT9P001_SHUTTER_OVERHEAD    398     /* no row binning */
#define MT9P001_ROW_BIN_HB          346     /* HBmin and ... */
#define MT9P001_ROW_BIN_SO          208     /* ... SO grow by this per binned row */
#define MT9P001_HB_MAX              4096    /* Horizontal_Blank + 1 */
#define MT9P001_VB_MIN              9       /* Vertical_Blank + 1 */
#define MT9P001_VB_MAX              2048
#define MT9P001_HBMIN_DEFAULT       450     /* until measured */

struct mt9p001_mode {
    uint32_t width, height, offset_x, offset_y;   /* kept image, upright (mirrored),
                                                     in output (binned) pixels */
    uint32_t binning;                             /* 1, 2 or 4 (0 counts as 1) */
    int      skip_rows;                           /* binning: skip rows, don't bin them */
    double   frame_rate;                          /* requested, Hz */
    double   exposure_us;                         /* requested */
    double   gain;                                /* green, 1.0 .. 15.75 (analog only) */
    double   wb_red, wb_blue;                     /* red, blue gain / green gain */
    double   pixclk_hz;
    uint32_t hb_min;                              /* HBmin without binning */
};

struct mt9p001_regs {
    uint16_t row_start, column_start, row_size, column_size;
    uint16_t row_addr_mode, column_addr_mode;     /* skip and bin */
    uint16_t horz_blank, vert_blank, shutter_upper, shutter_lower;
    uint16_t gain_green, gain_red, gain_blue;
    /* What the registers give: */
    double   frame_rate, exposure_us;
    uint32_t line_pixclks;                        /* tROW in pixel clocks */
};

/* Pure: register values for a mode (frame rate and exposure clamped to what
 * the sensor can do; the exposure never extends the frame). */
void   mt9p001_compute(const struct mt9p001_mode *m, struct mt9p001_regs *r);
/* The highest frame rate of a mode (its frame_rate and exposure are ignored). */
double mt9p001_max_frame_rate(const struct mt9p001_mode *m);

/* PLL: fPIXCLK = fXCLKIN * M / (N * P1), with fXCLKIN / N within 2 to
 * 13.5 MHz and the VCO (fXCLKIN * M / N) within 180 to 360 MHz (datasheet,
 * "PLL-Generated Master Clock"). Finds the factors closest to pixclk_hz and
 * returns the clock they give, or 0 if none is within 1 %. */
struct mt9p001_pll {
    unsigned m, n, p1;
};
double mt9p001_pll(double xclkin_hz, double pixclk_hz, struct mt9p001_pll *pll);

/* I2C. All return 0, or -1 if the sensor did not acknowledge. */
int mt9p001_probe(struct i2c_bus *bus, uint16_t *chip_version);
/* Once after reset. pixclk_hz == xclkin_hz runs the sensor from XCLKIN
 * directly; anything else through its PLL (-1 if the PLL cannot make it). */
int mt9p001_setup(struct i2c_bus *bus, double xclkin_hz, double pixclk_hz);
int mt9p001_apply(struct i2c_bus *bus, const struct mt9p001_regs *r);
/* Shutter and gains only, from the next frame on, without a restart (auto
 * exposure: no frame is lost or torn). */
int mt9p001_set_exposure(struct i2c_bus *bus, const struct mt9p001_regs *r);
/* Test pattern: on = 0 restores the image; otherwise every pixel = value.
 * The pattern enters the data path ahead of the digital black-level
 * correction, so Row BLC (which would turn every value into
 * Row_Black_Target) and the default black offset are switched off while it
 * is on. */
int mt9p001_color_field(struct i2c_bus *bus, int on, uint16_t value);
/* Color field with one value per Bayer colour: neighbours differ, so the
 * data lines switch at every pixel (for the sampling phase, see
 * source_fpga.c). */
int mt9p001_test_colors(struct i2c_bus *bus, uint16_t green, uint16_t red, uint16_t blue);
/* Slew rates (0..7) used from the next mt9p001_setup on. */
void mt9p001_output_slew(unsigned dout, unsigned pixclk);
/* The gain a gain register value gives (analog x digital). */
double mt9p001_gain_value(uint16_t code);

#endif /* MT9P001_H */
