/*
 * source_fpga.c — frames written into reserved DDR by cam_frame_writer (see
 * hdl/cam_frame_writer.vhd for the CSR map).
 *
 * The FPGA fills a ring of buffers in memory that Linux does not manage
 * (boot with mem=960M, buffers at 0x3C000000). camd waits for FRAME_COUNT to
 * advance and streams the buffer STATUS names as last completed. The mapping
 * is uncached (/dev/mem above the mem= limit), which ADR-001 measured as
 * fast enough for M1.
 *
 * With TestPattern Off the frames come from the D5M. camd configures the
 * MT9P001 over I2C, bit-banged through the writer's I2C register (ADR-009):
 * window = ROI, blanking = AcquisitionFrameRate, shutter and gain from the
 * auto exposure (ae.h), or fixed from the command line.
 *
 * Clocks: the FPGA's cam_pll sends the sensor a 24 MHz XCLKIN, from which
 * the sensor's PLL makes its pixel clock (32 MHz, or 48, or 24 with the PLL
 * off: --pixclk-mhz), and samples every line of the pixel bus each 5.2 ns
 * with a 96 MHz clock of its own (hdl/d5m_sampler.vhd). At start camd
 * finds, with the sensor's test patterns, which sample to use for each line
 * and the phase of that clock (phase_calibrate).
 *
 * Image pipeline (hdl/cam_pix.vhd): BayerGR8 is the sensor's data untouched;
 * RGB8 and Mono8 come through the FPGA's black level, white balance,
 * demosaic, colour matrix, binning and gamma stages, which camd sets up
 * here. The pipeline's statistics drive auto exposure and white balance for
 * every format.
 *
 * HDMI (hdl/hdmi_preview.vhd) shows the writer's latest frame 1:1, centered.
 * While no client streams, camd keeps the writer running as a preview, so
 * the monitor shows a live image for aiming and focusing.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#include "adv7513.h"
#include "ae.h"
#include "mt9p001.h"
#include "source.h"
#include "util.h"

#define LW_BRIDGE_BASE   0xFF200000u
#define FPGAMGR_BASE     0xFF706000u
#define RSTMGR_PAGE      0xFFD05000u
#define BRGMODRST_OFF    0x01Cu
#define BRGMODRST_F2H    (1u << 2)
#define FPGAMGR_USER_MODE 0x4u

#define FABRIC_CLK_HZ    50000000u
#define SAMPLE_CLK_HZ    96e6            /* cam_pll outclk0: samples the pixel bus on both edges */
#define XCLKIN_HZ        24e6            /* cam_pll outclk1 */
#define CAM_ID           0x43564333u     /* "CVC3": bitstream with the ISP */
#define CAM_ID_M2        0x43564332u
#define FRAME_TIMEOUT_NS 2000000000ull

/* cam_frame_writer CSRs (word offsets) */
enum {
    CSR_ID, CSR_CTRL, CSR_STATUS, CSR_FRAME_COUNT, CSR_WIDTH, CSR_HEIGHT,
    CSR_OFFSET_X, CSR_OFFSET_Y, CSR_PATTERN, CSR_FORMAT, CSR_FRAME_INTERVAL,
    CSR_BUF_BASE, CSR_BUF_STRIDE, CSR_BUF_COUNT, CSR_SENSOR_WIDTH, CSR_FRAME_CYCLES,
    CSR_SENSOR_CTRL, CSR_I2C, CSR_CAP_FRAMES, CSR_CAP_SIZE, CSR_CAP_LINE_PERIOD,
    CSR_CAP_BITS, CSR_CAP_FLAGS, CSR_CAP_OVERFLOWS, CSR_FRAME_PERIOD, CSR_BAD_FRAMES,
    CSR_ISP_CTRL, CSR_ISP_BLACK, CSR_ISP_GAIN_R, CSR_ISP_GAIN_G, CSR_ISP_GAIN_B,
    CSR_ISP_CCM,                        /* 9 words */
    CSR_ISP_COMMIT = 40, CSR_ISP_GAMMA, CSR_PHASE, CSR_CLK_DIV,
    CSR_CAP_BITS0,                      /* 4 words: OR/AND per Bayer position */
    CSR_STAT = 48,                      /* 12 words: 6 sums, low and high */
    CSR_CAP_PIXCLK = 60,
    CSR_SAMPLE_TAPS,                    /* 2 words: 4 bits per line of the bus */
};

#define ISP_FMT_RAW     0u
#define ISP_FMT_RGB     1u
#define ISP_FMT_MONO    2u
#define ISP_BLACK       168u            /* MT9P001 Row_Black_Target, 12 bit */
#define PHASE_UP        (1u << 16)
#define PHASE_BUSY      (1u << 31)
#define PHASE_LOCKED    (1u << 30)
/* cam_pll steps its 96 MHz sampling clock by 1/8 of a VCO period (measured:
 * camd --sensor-test). d5m_sampler takes a sample every half period. */
#define PHASE_STEP_PS   130.2
#define TAP_STEPS       40              /* phase steps between two taps (5.2 ns) */
#define PHASE_STRIDE    4               /* phase steps per sampling point tried */

/* Typical correction for the MT9P001's colour filters under daylight-like
 * light: sensor RGB to sRGB primaries, each row summing to 1 so grey stays
 * grey. Not measured on this unit (that needs a colour chart). */
static const double color_matrix[9] = {
     1.55, -0.45, -0.10,
    -0.28,  1.50, -0.22,
    -0.05, -0.55,  1.60,
};

/* hdmi_preview CSRs (word offsets from the LW bridge base, at 0x100) */
#define HDMI_BASE       0x40u
enum {
    HDMI_ID = HDMI_BASE, HDMI_CTRL, HDMI_STATUS, HDMI_SRC_X, HDMI_SRC_Y,
    HDMI_FRAMES, HDMI_UNDERFLOWS, HDMI_I2C, HDMI_LUT,
};
#define HDMI_ID_VALUE   0x48444D31u      /* "HDM1" */
#define HDMI_SHOW       (1u << 0)
#define HDMI_MAP        (1u << 3)        /* the frame through the LUT */
#define HDMI_MIRROR     (1u << 4)        /* left and right exchanged */
#define HDMI_WIDTH      1280
#define HDMI_HEIGHT     720

/* Auto exposure */
#define AE_CELLS            4096        /* 2x2 cells sampled per frame */
#define AE_SETTLE_FRAMES    3           /* frames until a change is fully visible */
#define AE_EXPOSURE_MIN_US  50.0
#define AE_GAIN_MAX         63.0        /* analog 15.75 x digital 4 */

#define SENSOR_RESET_N  (1u << 0)
#define SENSOR_XCLK     (1u << 1)
#define SENSOR_TRIGGER  (1u << 2)
#define SENSOR_CAPTURE  (1u << 3)
#define SENSOR_TRIM     (1u << 4)       /* d5m_capture drops the MT9P001_TRIM pixels */
#define SENSOR_RUN      (SENSOR_XCLK | SENSOR_RESET_N | SENSOR_CAPTURE | SENSOR_TRIM)

struct fpga {
    volatile uint32_t *csr;
    uint8_t  *fb;
    uint32_t  fb_base, fb_size, stride, nbufs;
    struct image_cfg applied;
    int       running;
    uint32_t  last_count;
    uint64_t  overruns;
    uint64_t  timeout_ns;

    /* Sensor */
    struct i2c_bus i2c;
    int       sensor;                   /* MT9P001 answered on I2C */
    int       warned_no_sensor;
    uint32_t  sensor_width, sensor_height;
    uint32_t  hb_min;
    double    pixclk_hz;
    int       phase;                    /* PLL phase steps from where the sampling clock started */
    int       eye_ps;                   /* sampling margin found, 0: none */
    int       gamma_srgb;               /* table loaded: -1 none, 0 linear, 1 sRGB */
    struct sensor_opts opts;
    uint32_t  overflows0, bad0;         /* counters when camd started */
    uint32_t  ae_next;                  /* FRAME_COUNT of the next frame to measure */
    int       ae_moving;                /* changed since the last "settled" log */
    uint64_t  ae_log_ns;
    uint64_t  focus_ns;
    double    focus_best;

    /* HDMI */
    int       hdmi;                     /* hdmi_preview present */
    int       hdmi_hpd;                 /* last hot-plug state logged */
    struct i2c_bus hdmi_i2c;
};

static void *map_phys(uint32_t addr, size_t len)
{
    int fd = open("/dev/mem", O_RDWR | O_SYNC);
    void *p;

    if (fd < 0) {
        perror("camd: /dev/mem");
        return NULL;
    }
    p = mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_SHARED, fd, (off_t)addr);
    close(fd);
    if (p == MAP_FAILED) {
        fprintf(stderr, "camd: mmap 0x%08x: %s\n", addr, strerror(errno));
        return NULL;
    }
    return p;
}

/* Refuse to let the FPGA write into memory Linux is using. */
static int region_is_free(uint32_t base, uint32_t size)
{
    FILE *f = fopen("/proc/iomem", "r");
    char line[256];
    int ok = 1;

    if (!f) {
        perror("camd: /proc/iomem");
        return 0;
    }
    while (fgets(line, sizeof(line), f)) {
        uint64_t lo, hi;

        if (strstr(line, "System RAM") && sscanf(line, "%" SCNx64 "-%" SCNx64, &lo, &hi) == 2 &&
            lo < (uint64_t)base + size && hi >= base) {
            fprintf(stderr, "camd: frame buffers 0x%08x+0x%x overlap Linux RAM "
                    "(%08" PRIx64 "-%08" PRIx64 "); boot with mem=960M\n",
                    base, size, lo, hi);
            ok = 0;
        }
    }
    fclose(f);
    return ok;
}

static int fpga_ready(void)
{
    volatile uint32_t *mgr = map_phys(FPGAMGR_BASE, 4096);
    uint32_t stat;

    if (!mgr)
        return 0;
    stat = mgr[0];
    munmap((void *)mgr, 4096);
    if ((stat & 0x7) != FPGAMGR_USER_MODE) {
        fprintf(stderr, "camd: FPGA not configured (FPGA Manager state %u)\n", stat & 0x7);
        return 0;
    }
    return 1;
}

static void release_f2h_bridge(void)
{
    volatile uint32_t *rst = map_phys(RSTMGR_PAGE, 4096);

    if (!rst)
        return;
    rst[BRGMODRST_OFF / 4] &= ~BRGMODRST_F2H;
    munmap((void *)rst, 4096);
}

static void sleep_ms(long ms)
{
    struct timespec ts = { ms / 1000, (ms % 1000) * 1000000L };

    nanosleep(&ts, NULL);
}

/* Map the CSRs and check the bitstream. */
static volatile uint32_t *open_csr(uint32_t sensor_width)
{
    volatile uint32_t *csr = map_phys(LW_BRIDGE_BASE, 4096);
    uint32_t id, w;

    if (!csr)
        return NULL;
    id = csr[CSR_ID];
    if (id != CAM_ID) {
        fprintf(stderr, "camd: no cam_frame_writer at 0x%08x (ID 0x%08x%s)\n",
                LW_BRIDGE_BASE, id,
                id == CAM_ID_M2 ? ", a bitstream without the image pipeline: load the new cam.rbf" : "");
        goto fail;
    }
    w = csr[CSR_SENSOR_WIDTH];
    if (w != sensor_width) {
        fprintf(stderr, "camd: FPGA SENSOR_WIDTH %u != %u\n", w, sensor_width);
        goto fail;
    }
    return csr;
fail:
    munmap((void *)csr, 4096);
    return NULL;
}

/* ── Sensor ──────────────────────────────────────────────────────────────── */

/* Both I2C registers (sensor and ADV7513) share one layout; ctx points at
 * the register. */
static void i2c_drive(void *ctx, int scl_low, int sda_low)
{
    volatile uint32_t *reg = ctx;

    *reg = (uint32_t)((scl_low ? 1 : 0) | (sda_low ? 2 : 0));
}

static int i2c_sense(void *ctx)
{
    volatile uint32_t *reg = ctx;
    uint32_t v = *reg;

    return (int)((v >> 8) & 1) | (int)((v >> 9) & 1) << 1;
}

static struct i2c_bus i2c_on(volatile uint32_t *reg)
{
    return (struct i2c_bus){
        .ctx = (void *)reg, .drive = i2c_drive, .sense = i2c_sense,
        .half_period_ns = 5000,
    };
}

/* Wait for `n` more sensor frames; returns 0, or -1 after `timeout_ms`. */
static int wait_cap_frames(volatile uint32_t *csr, uint32_t n, long timeout_ms)
{
    uint32_t start = csr[CSR_CAP_FRAMES];

    for (long t = 0; t < timeout_ms; t += 5) {
        if (csr[CSR_CAP_FRAMES] - start >= n)
            return 0;
        sleep_ms(5);
    }
    return -1;
}

/* How many cycles of the FPGA's 96 MHz sampling clock a pixel lasts, or 0
 * for a pixel clock camd does not offer. */
static unsigned sample_period(double pixclk_hz)
{
    static const unsigned periods[] = { 2, 3, 4 };

    for (size_t i = 0; i < sizeof(periods) / sizeof(periods[0]); i++)
        if (fabs(pixclk_hz * periods[i] - SAMPLE_CLK_HZ) < 1.0)
            return periods[i];
    return 0;
}

/* Clock the sensor, pulse RESETn, and look for it on I2C. */
static int sensor_power_up(volatile uint32_t *csr, struct i2c_bus *bus, uint16_t *version,
                           double pixclk_hz)
{
    if (!sample_period(pixclk_hz)) {
        fprintf(stderr, "camd: the pixel clock must be 48, 32 or 24 MHz\n");
        return -1;
    }
    if (!(csr[CSR_PHASE] & PHASE_LOCKED)) {
        fprintf(stderr, "camd: cam_pll is not locked\n");
        return -1;
    }
    csr[CSR_CLK_DIV] = sample_period(pixclk_hz) << 4;
    csr[CSR_ISP_CTRL] = ISP_FMT_RAW;
    *bus = i2c_on(&csr[CSR_I2C]);
    csr[CSR_I2C] = 0;
    csr[CSR_SENSOR_CTRL] = SENSOR_XCLK;               /* in reset, clocked */
    sleep_ms(10);
    csr[CSR_SENSOR_CTRL] = SENSOR_XCLK | SENSOR_RESET_N;
    sleep_ms(10);
    if (mt9p001_probe(bus, version) < 0 || (*version >> 8) != 0x18) {
        csr[CSR_SENSOR_CTRL] = 0;
        return -1;
    }
    if (mt9p001_setup(bus, XCLKIN_HZ, pixclk_hz) < 0) {
        fprintf(stderr, "camd: cannot set the sensor to a %.1f MHz pixel clock\n",
                pixclk_hz / 1e6);
        return -1;
    }
    return 0;
}

/* Capture with the trim (MT9P001_TRIM): keep width x height of the larger
 * window the sensor sends. The writer's WIDTH/HEIGHT set the kept size. */
static void trim_to(volatile uint32_t *csr, uint32_t width, uint32_t height)
{
    csr[CSR_WIDTH] = width;
    csr[CSR_HEIGHT] = height;
    csr[CSR_SENSOR_CTRL] = SENSOR_RUN;
}

/* The image pipeline's binning: only RGB8 and Mono8 from the sensor pass
 * through it. */
static uint32_t digital_binning(const struct image_cfg *img)
{
    if (img->pixel_format == PFNC_BAYER_GR8 || img->test_pattern != TEST_PATTERN_OFF)
        return 1;
    return img->digital_binning ? img->digital_binning : 1;
}

static uint32_t isp_format(const struct image_cfg *img)
{
    return img->pixel_format == PFNC_RGB8 ? ISP_FMT_RGB :
           img->pixel_format == PFNC_MONO8 ? ISP_FMT_MONO : ISP_FMT_RAW;
}

/* What the sensor must send: the image before the pipeline bins it. */
static struct mt9p001_mode sensor_mode(const struct fpga *f, const struct image_cfg *img)
{
    uint32_t db = digital_binning(img);

    return (struct mt9p001_mode){
        .width = img->width * db, .height = img->height * db,
        .offset_x = img->offset_x * db, .offset_y = img->offset_y * db,
        .binning = img->binning, .skip_rows = (int)img->skip_rows,
        .frame_rate = img->frame_rate, .exposure_us = f->opts.exposure_us,
        .gain = f->opts.gain, .wb_red = f->opts.wb_red, .wb_blue = f->opts.wb_blue,
        .pixclk_hz = f->pixclk_hz, .hb_min = f->hb_min,
    };
}

/* ── Sampling the pixel bus ──────────────────────────────────────────────── */

#define EYE_WIDTH   320
#define EYE_HEIGHT  32
#define BUS_LINES   14                  /* DOUT[0..11], LINE_VALID, FRAME_VALID */
#define LINE_LVAL   12
#define LINE_FVAL   13
#define TAPS        12                  /* samples d5m_sampler keeps per line */
#define TAP_DEFAULT 5
#define TAP_POINTS  (TAP_STEPS / PHASE_STRIDE)      /* sampling points between two taps */
#define EYE_POINTS  (TAPS * TAP_POINTS)

static void sleep_us(long us)
{
    struct timespec ts = { 0, us * 1000L };

    nanosleep(&ts, NULL);
}

/* Move the sampling clock by PLL phase steps: later (steps > 0) or earlier. */
static void phase_step(struct fpga *f, int steps)
{
    if (!steps)
        return;
    f->csr[CSR_PHASE] = (uint32_t)abs(steps) | (steps > 0 ? PHASE_UP : 0);
    for (int i = 0; i < 20000 && (f->csr[CSR_PHASE] & PHASE_BUSY); i++)
        sleep_us(50);
    f->phase = (int16_t)(f->csr[CSR_PHASE] & 0xFFFF);
}

/* Where the sampling clock stands for sampling point k of a tap: k = 0 is
 * the latest instant. Counted in steps from the phase the PLL starts with
 * (the FPGA keeps the count), so every start of camd works in the same
 * range and the clock does not wander off over many starts. */
static int phase_of(int k)
{
    return (TAP_POINTS - 1 - k) * PHASE_STRIDE;
}

static void set_taps(struct fpga *f, const uint8_t *taps)
{
    uint64_t v = 0;

    for (int i = 0; i < BUS_LINES; i++)
        v |= (uint64_t)(taps[i] & 0xF) << (4 * i);
    f->csr[CSR_SAMPLE_TAPS] = (uint32_t)v;
    f->csr[CSR_SAMPLE_TAPS + 1] = (uint32_t)(v >> 32);
}

/* All data lines on one tap, LINE_VALID and FRAME_VALID on another. */
static void set_taps_groups(struct fpga *f, int data, int ctrl)
{
    uint8_t taps[BUS_LINES];

    memset(taps, data, LINE_LVAL);
    taps[LINE_LVAL] = taps[LINE_FVAL] = (uint8_t)ctrl;
    set_taps(f, taps);
}

static int wait_cap_fast(volatile uint32_t *csr, uint32_t n, long timeout_ms)
{
    uint32_t start = csr[CSR_CAP_FRAMES];

    for (long t = 0; t < timeout_ms * 5; t++) {
        if (csr[CSR_CAP_FRAMES] - start >= n)
            return 0;
        sleep_us(200);
    }
    return -1;
}

#define EYE_BAD_SIZE    0x1000u         /* not EYE_WIDTH x EYE_HEIGHT */
#define EYE_BAD_LINES   0x2000u         /* lines of different lengths, FIFO overflow */
#define EYE_NO_FRAMES   0x4000u
#define EYE_BAD_FRAME   (EYE_BAD_SIZE | EYE_BAD_LINES | EYE_NO_FRAMES)

/* Do LINE_VALID and FRAME_VALID give frames of the right shape? Three in a
 * row: a FRAME_VALID that picks up crosstalk still gets one right at times. */
static uint32_t frame_check(volatile uint32_t *csr)
{
    uint32_t err = 0;

    wait_cap_fast(csr, 1, 100);                       /* one that started after a change */
    for (int i = 0; i < 3 && !err; i++) {
        if (wait_cap_fast(csr, 1, 100) < 0)
            return EYE_NO_FRAMES;
        if (csr[CSR_CAP_SIZE] != ((uint32_t)EYE_WIDTH << 16 | EYE_HEIGHT))
            err |= EYE_BAD_SIZE;
        if (csr[CSR_CAP_FLAGS])
            err |= EYE_BAD_LINES;
    }
    return err;
}

/* Color fields, { green, red and blue }: a row reads g r g r or b g b g.
 * In the first four every data line switches at every pixel, all the same
 * way or neighbours in opposite ways, which moves a line's edges by several
 * ns. A line sampled one pixel early or late reads the complement there.
 * In the other six every third line keeps its level while the rest switch:
 * that line then reads wrong for some 6 ns in the middle of the time the
 * first four patterns call good (crosstalk), which is what a sensor image
 * does to the upper data lines. */
#define EYE_PATTERNS    10
static const uint16_t eye_values[EYE_PATTERNS][2] = {
    { 0xFFF, 0x000 }, { 0x000, 0xFFF }, { 0xAAA, 0x555 }, { 0x555, 0xAAA },
    { 0xDB6, 0x000 }, { 0xB6D, 0x000 }, { 0x6DB, 0x000 },
    { 0x249, 0xFFF }, { 0x492, 0xFFF }, { 0x924, 0xFFF },
};

static void eye_pattern(struct fpga *f, int i)
{
    mt9p001_test_colors(&f->i2c, eye_values[i][0], eye_values[i][1], eye_values[i][1]);
    wait_cap_fast(f->csr, 2, 200);                    /* takes effect at a frame start */
}

/* With eye_pattern(i) on: the data lines that read wrongly at any Bayer
 * position of the last frames (bits 11:0), and EYE_BAD_* flags. */
static uint32_t eye_check(volatile uint32_t *csr, int i)
{
    uint16_t green = eye_values[i][0], other = eye_values[i][1];
    uint32_t err = frame_check(csr);

    if (err & EYE_NO_FRAMES)
        return err | 0xFFF;
    for (int p = 0; p < 4; p++) {
        uint32_t bits = csr[CSR_CAP_BITS0 + p];
        uint32_t want = (p == 0 || p == 3) ? green : other;

        err |= ((bits & 0xFFF) ^ want) | (((bits >> 16) & 0xFFF) ^ want);
    }
    return err;
}

/* With eye_pattern(i) on and well-formed frames: 1 if every data line reads
 * the pattern, 2 if every line reads it with green and red/blue exchanged
 * (the lines start one pixel off), 0 if neither. */
static int eye_alignment(volatile uint32_t *csr, int i)
{
    uint16_t green = eye_values[i][0], other = eye_values[i][1];
    uint32_t straight = 0, swapped = 0;

    if (frame_check(csr))
        return 0;
    for (int p = 0; p < 4; p++) {
        uint32_t bits = csr[CSR_CAP_BITS0 + p];
        uint32_t or_ = bits & 0xFFF, and_ = (bits >> 16) & 0xFFF;
        uint32_t want = (p == 0 || p == 3) ? green : other;

        straight |= (or_ ^ want) | (and_ ^ want);
        swapped |= (or_ ^ want ^ green ^ other) | (and_ ^ want ^ green ^ other);
    }
    return !straight ? 1 : !swapped ? 2 : 0;
}

/* The small frame the calibration works with, at the highest frame rate. */
static int eye_mode(struct fpga *f)
{
    struct image_cfg roi = {
        .width = EYE_WIDTH, .height = EYE_HEIGHT, .frame_rate = 1000.0f,
        .pixel_format = PFNC_BAYER_GR8, .binning = 1, .digital_binning = 1,
    };
    struct mt9p001_mode m = sensor_mode(f, &roi);
    struct mt9p001_regs r;

    m.exposure_us = 100;
    mt9p001_compute(&m, &r);
    if (mt9p001_apply(&f->i2c, &r) < 0)
        return -1;
    f->csr[CSR_ISP_CTRL] = ISP_FMT_RAW;
    trim_to(f->csr, roi.width, roi.height);
    return 0;
}

/* How far index i is from the nearest bad entry of bad[0..n), the ends
 * counting as bad (what lies beyond them was not measured). 0: i is bad. */
static int margin_at(const uint8_t *bad, int n, int i)
{
    int m = 0;

    while (i - m >= 0 && i + m < n && !bad[i - m] && !bad[i + m])
        m++;
    return m;
}

static void map_print(const char *name, const uint8_t *bad, int n, int chosen)
{
    fprintf(stderr, "  %-7s", name);
    for (int i = 0; i < n; i++)
        putc(i == chosen ? (bad[i] ? '!' : 'O') : bad[i] ? '#' : '.', stderr);
    putc('\n', stderr);
}

/*
 * A sampling point for every line of the bus: at the faster pixel clocks the
 * lines do not share one good sampling instant (d5m_sampler).
 * Sampling points are numbered along the time axis:
 * point = tap * TAP_POINTS + k, where the tap selects one of the samples the
 * FPGA takes every 5.2 ns and k = 0 .. TAP_POINTS - 1 moves the sampling
 * clock in between; a higher number is an earlier instant. First the points
 * at which LINE_VALID and FRAME_VALID give well-formed frames are found, then,
 * with those two in the middle of their good range, the points at which each
 * data line reads the test patterns. All lines share k, so the k is chosen
 * that leaves the worst line the most distance to its nearest bad point.
 * Returns that distance in points (0: no solution).
 */
static int taps_calibrate(struct fpga *f, int verbose)
{
    static uint8_t ctrl_bad[EYE_POINTS], data_bad[LINE_LVAL][EYE_POINTS];
    uint8_t taps[BUS_LINES], best_taps[BUS_LINES];
    int ctrl_tap[TAP_POINTS];
    int start, len, best_k = 0, best = 0;
    char name[8];

    memset(ctrl_bad, 0, sizeof(ctrl_bad));
    memset(data_bad, 0, sizeof(data_bad));

    /* LINE_VALID and FRAME_VALID. */
    eye_pattern(f, 0);
    for (int k = 0; k < TAP_POINTS; k++) {
        phase_step(f, phase_of(k) - f->phase);
        for (int t = 0; t < TAPS; t++) {
            set_taps_groups(f, TAP_DEFAULT, t);
            ctrl_bad[t * TAP_POINTS + k] = frame_check(f->csr) != 0;
        }
    }
    /* LINE_VALID rises somewhere in every pixel period, and the check above
     * rarely sees where: sampled a little before or after its edge, the
     * frames have the same shape. But the lines then start one pixel earlier
     * or later, and the data would be calibrated against two alignments.
     * With the data lines held, the test pattern tells: it reads as it is,
     * or with green and red/blue exchanged. The edge is between the two
     * neighbouring taps where that changes; LINE_VALID and FRAME_VALID get
     * the tap half a pixel from it, the same for every k. */
    {
        int pixel = 2 * (int)sample_period(f->pixclk_hz);     /* taps per pixel */
        int edge = -1;

        phase_step(f, phase_of(0) - f->phase);
        for (int d = 0; d < pixel && edge < 0; d++) {         /* until the data taps read cleanly */
            int state[TAPS];

            for (int t = 0; t < TAPS; t++) {
                set_taps_groups(f, (TAP_DEFAULT + d) % TAPS, t);
                state[t] = eye_alignment(f->csr, 0);
            }
            for (int t = 0; t + 1 < TAPS && edge < 0; t++)
                if (state[t] && state[t + 1] && state[t] != state[t + 1])
                    edge = t;
        }
        len = 0;
        if (edge >= 0) {
            int best_d = TAPS;

            for (int c = (edge + pixel / 2) % pixel; c < TAPS; c += pixel) {
                int ok = 1;

                for (int k = 0; k < TAP_POINTS; k++)
                    ok &= !ctrl_bad[c * TAP_POINTS + k];
                if (ok && abs(c - TAP_DEFAULT) < best_d) {    /* near the middle: room for the data taps */
                    best_d = abs(c - TAP_DEFAULT);
                    start = c;
                    len = 1;
                }
            }
        }
    }
    if (verbose)
        map_print("valid", ctrl_bad, EYE_POINTS, len ? start * TAP_POINTS + TAP_POINTS / 2 : -1);
    if (!len)
        return 0;
    for (int k = 0; k < TAP_POINTS; k++)
        ctrl_tap[k] = start;

    /* The data lines, all 12 at once: each reads right or wrong by itself.
     * A point is good for a line if it reads every pattern there. */
    for (int pattern = 0; pattern < EYE_PATTERNS; pattern++) {
        set_taps_groups(f, TAP_DEFAULT, ctrl_tap[0] >= 0 ? ctrl_tap[0] : TAP_DEFAULT);
        eye_pattern(f, pattern);
        for (int k = 0; k < TAP_POINTS; k++) {
            phase_step(f, phase_of(k) - f->phase);
            for (int t = 0; t < TAPS; t++) {
                uint32_t err = 0xFFF;

                if (ctrl_tap[k] >= 0) {
                    set_taps_groups(f, t, ctrl_tap[k]);
                    err = eye_check(f->csr, pattern);
                    if (err & EYE_BAD_FRAME)
                        err = 0xFFF;
                }
                for (int line = 0; line < LINE_LVAL; line++)
                    data_bad[line][t * TAP_POINTS + k] |= err >> line & 1;
            }
        }
    }

    /* The k that suits the worst line best. */
    for (int k = 0; k < TAP_POINTS; k++) {
        int worst = EYE_POINTS;

        if (ctrl_tap[k] < 0)
            continue;
        taps[LINE_LVAL] = taps[LINE_FVAL] = (uint8_t)ctrl_tap[k];
        worst = margin_at(ctrl_bad, EYE_POINTS, ctrl_tap[k] * TAP_POINTS + k);
        for (int line = 0; line < LINE_LVAL; line++) {
            int best_m = 0;

            taps[line] = TAP_DEFAULT;
            for (int t = 0; t < TAPS; t++) {
                int m = margin_at(data_bad[line], EYE_POINTS, t * TAP_POINTS + k);

                if (m > best_m) {
                    best_m = m;
                    taps[line] = (uint8_t)t;
                }
            }
            if (best_m < worst)
                worst = best_m;
        }
        if (worst > best) {
            best = worst;
            best_k = k;
            memcpy(best_taps, taps, sizeof(taps));
        }
    }
    if (verbose) {
        for (int line = LINE_LVAL - 1; line >= 0; line--) {
            snprintf(name, sizeof(name), "D%d", line);
            map_print(name, data_bad[line], EYE_POINTS,
                      best ? best_taps[line] * TAP_POINTS + best_k : -1);
        }
        fprintf(stderr, "  (one column = %.0f ps, earlier to the right; . right, # wrong, "
                "O the point used; %d columns = one tap, %u = one pixel)\n",
                PHASE_STRIDE * PHASE_STEP_PS, TAP_POINTS,
                2 * sample_period(f->pixclk_hz) * TAP_POINTS);
    }
    if (!best)
        return 0;
    phase_step(f, phase_of(best_k) - f->phase);
    set_taps(f, best_taps);
    if (verbose) {
        fprintf(stderr, "  taps:");
        for (int line = BUS_LINES - 1; line >= 0; line--)
            fprintf(stderr, " %d", best_taps[line]);
        fprintf(stderr, " (FVAL, LVAL, D11..D0), clock phase %d steps\n", phase_of(best_k));
    }
    return best;
}

/*
 * Set up the sampling of the pixel bus with the sensor's test patterns. The
 * sensor's pixel clock and the FPGA's sampling clock come from the same
 * 24 MHz, so the result holds until the sensor is reset.
 * Returns the distance to the nearest bad sampling point in ps (0: failed).
 */
static int phase_calibrate(struct fpga *f, int verbose)
{
    double point_ps = PHASE_STRIDE * PHASE_STEP_PS;
    int points, ok = 1;

    f->eye_ps = 0;
    if (eye_mode(f) < 0)
        return 0;
    points = taps_calibrate(f, verbose);
    for (int i = 0; points && i < EYE_PATTERNS; i++) { /* the result, with all patterns */
        uint32_t err;

        eye_pattern(f, i);
        err = eye_check(f->csr, i);
        if (err && verbose)
            fprintf(stderr, "  with green 0x%03x: data lines wrong 0x%03x%s\n", eye_values[i][0],
                    err & 0xFFF, err & EYE_BAD_FRAME ? ", malformed frames" : "");
        if (err)
            ok = 0;
    }
    mt9p001_color_field(&f->i2c, 0, 0);
    if (points && ok) {
        f->eye_ps = (int)(points * point_ps);
        fprintf(stderr, "camd: pixel bus at %.0f MHz: sampling %.1f ns from the nearest "
                "bad point (pixel period %.1f ns)\n", f->pixclk_hz / 1e6,
                f->eye_ps / 1e3, 1e9 / f->pixclk_hz);
    } else {
        fprintf(stderr, "camd: pixel bus at %.0f MHz: %s (camd --sensor-test shows the "
                "details)\n", f->pixclk_hz / 1e6,
                points ? "the sampling found does not hold for all test patterns" :
                "no sampling reads the sensor's test patterns correctly");
    }
    return f->eye_ps;
}

/* An eye this far from the nearest bad sampling point is taken as good. */
#define MARGIN_MIN_PS   1500

/*
 * Power the sensor up at `want_hz`, or (want_hz <= 0) at the fastest of its
 * pixel clocks at which the bus can be sampled with MARGIN_MIN_PS to spare,
 * and calibrate the sampling. Returns 0 with f->pixclk_hz and f->eye_ps set
 * (eye_ps 0: no clean sampling found, the image will have errors), or -1
 * without a sensor.
 */
static int sensor_start(struct fpga *f, double want_hz, uint16_t *version, int verbose)
{
    /* 48 MHz is left to --pixclk-mhz: on the DE10-Nano with the D5M's flat
     * cable it leaves about 1 ns (doc/README.md). */
    static const double rates[] = { 32e6, 24e6 };

    f->phase = (int16_t)(f->csr[CSR_PHASE] & 0xFFFF);

    for (size_t i = 0; i < sizeof(rates) / sizeof(rates[0]); i++) {
        double hz = want_hz > 0 ? want_hz : rates[i];
        int margin = 0;

        /* Now and then the sensor sends malformed frames after its clock
         * switched to the PLL: start it again. */
        for (int attempt = 0; attempt < 3 && !margin; attempt++) {
            if (sensor_power_up(f->csr, &f->i2c, version, hz) < 0)
                return -1;
            f->pixclk_hz = hz;
            if (verbose)
                fprintf(stderr, "pixel clock %.0f MHz:\n", hz / 1e6);
            margin = phase_calibrate(f, verbose);
        }
        if (want_hz > 0 || margin >= MARGIN_MIN_PS || i + 1 == sizeof(rates) / sizeof(rates[0]))
            break;
        if (margin)
            fprintf(stderr, "camd: that is too little; trying a slower pixel clock\n");
    }
    return 0;
}

/* ── Image pipeline ──────────────────────────────────────────────────────── */

/* The table the pipeline's 12-bit linear values go through: the sRGB curve
 * (what monitors and image files expect), or just the top 8 bits. */
static void isp_load_gamma(struct fpga *f, int srgb)
{
    if (f->gamma_srgb == srgb)
        return;
    for (unsigned i = 0; i < 4096; i++) {
        double x = i / 4095.0;
        double y = x <= 0.0031308 ? 12.92 * x : 1.055 * pow(x, 1.0 / 2.4) - 0.055;

        f->csr[CSR_ISP_GAMMA] = i << 16 | (srgb ? (unsigned)floor(255.0 * y + 0.5) : i >> 4);
    }
    f->gamma_srgb = srgb;
}

static void isp_load_matrix(struct fpga *f, int on)
{
    for (int i = 0; i < 9; i++) {
        double c = on ? color_matrix[i] : (i % 4 == 0 ? 1.0 : 0.0);

        f->csr[CSR_ISP_CCM + i] = (uint32_t)lround(c * 1024.0) & 0x1FFF;
    }
}

/*
 * White balance in two parts. The sensor's analog gains do most of it, before
 * the ADC, where it costs the least noise; but they move in steps of 1/8 and
 * larger (up to 6 % off). The pipeline's digital gains supply the rest: what
 * each channel should have over what its gain register gives. They are
 * scaled so the smallest is 1.0, or a saturated channel would end below
 * white and tint the highlights.
 */
static void isp_set_gains(struct fpga *f, const struct mt9p001_regs *r)
{
    double want[3] = { f->opts.gain * f->opts.wb_red, f->opts.gain,
                       f->opts.gain * f->opts.wb_blue };
    double got[3] = { mt9p001_gain_value(r->gain_red), mt9p001_gain_value(r->gain_green),
                      mt9p001_gain_value(r->gain_blue) };
    double ratio[3], min = 1e9;

    for (int i = 0; i < 3; i++) {
        ratio[i] = want[i] / got[i];
        if (ratio[i] < min)
            min = ratio[i];
    }
    for (int i = 0; i < 3; i++) {
        long v = lround(256.0 * ratio[i] / min);

        f->csr[CSR_ISP_GAIN_R + i] = (uint32_t)(v < 256 ? 256 : v > 4095 ? 4095 : v);
    }
    f->csr[CSR_ISP_BLACK] = ISP_BLACK;
    f->csr[CSR_ISP_COMMIT] = 1;                       /* all together, at a frame start */
}

/*
 * The pipeline's sums of the last sensor frame as the statistics ae.h works
 * with (8-bit values that include the black level). The sums are of 12-bit
 * values after black level and white balance, over the 2x2 cells without a
 * saturated pixel.
 */
static int isp_stats(const struct fpga *f, const struct image_cfg *img, struct ae_stats *s)
{
    const uint64_t mask = (1ull << 40) - 1;
    uint32_t db = digital_binning(img), frames;
    double total = (double)(img->width * db / 2) * (img->height * db / 2), n, ng;
    uint64_t w[6];
    int tries = 0;

    do {                                              /* all six from one frame */
        frames = f->csr[CSR_CAP_FRAMES];
        for (int i = 0; i < 6; i++)
            w[i] = f->csr[CSR_STAT + 2 * i] | (uint64_t)f->csr[CSR_STAT + 2 * i + 1] << 32;
    } while (f->csr[CSR_CAP_FRAMES] != frames && ++tries < 4);

    n = (double)(w[0] >> 40);
    ng = (double)(w[3] >> 40);
    if (tries == 4 || total < 1.0 || n > total)
        return -1;                                    /* a frame of another size */
    memset(s, 0, sizeof(*s));
    s->cells = (uint32_t)total;
    s->clipped = (total - n) / total;
    if (n > 0) {
        s->green = (double)(w[0] & mask) / n / 16.0 + AE_BLACK_LEVEL;
        s->red = (double)(w[1] & mask) / n / 16.0 + AE_BLACK_LEVEL;
        s->blue = (double)(w[2] & mask) / n / 16.0 + AE_BLACK_LEVEL;
    }
    s->mean = (2.0 * s->green + s->red + s->blue) / 4.0 * (n / total) + 255.0 * s->clipped;
    s->grey = ng / total;
    if (ng > 0) {
        s->grey_green = (double)(w[3] & mask) / ng / 16.0 + AE_BLACK_LEVEL;
        s->grey_red = (double)(w[4] & mask) / ng / 16.0 + AE_BLACK_LEVEL;
        s->grey_blue = (double)(w[5] & mask) / ng / 16.0 + AE_BLACK_LEVEL;
    }
    return 0;
}

/* HBmin from the line period of a full-width frame with Horizontal_Blank = 0
 * (LROW = W/2 + HBmin, W including the trim pixels). The datasheet's value
 * depends on the revision. */
static void sensor_calibrate(struct fpga *f)
{
    struct image_cfg full = {
        .width = f->sensor_width, .height = f->sensor_height, .frame_rate = 1000.0f,
        .pixel_format = PFNC_BAYER_GR8, .binning = 1, .digital_binning = 1,
    };
    struct mt9p001_mode m = sensor_mode(f, &full);
    struct mt9p001_regs r;
    uint32_t period, size, half;
    double fps[3];

    m.exposure_us = 1000;
    mt9p001_compute(&m, &r);
    if (mt9p001_apply(&f->i2c, &r) < 0)
        return;
    trim_to(f->csr, full.width, full.height);
    if (wait_cap_frames(f->csr, 3, 3000) < 0) {
        fprintf(stderr, "camd: sensor answers on I2C but sends no frames "
                "(check PIXCLK, FVAL, LVAL)\n");
        return;
    }
    period = f->csr[CSR_CAP_LINE_PERIOD];
    size = f->csr[CSR_CAP_SIZE];
    fprintf(stderr, "camd: sensor frame %ux%u, line %u PIXCLKs, frame %.1f ms\n",
            size >> 16, size & 0xFFF, period, f->csr[CSR_FRAME_PERIOD] / 50e3);
    half = (r.column_size + 1u) / 2;                  /* columns read / 2 */
    if (period / 2 > half && period / 2 - half < 4096)
        f->hb_min = period / 2 - half;

    m.hb_min = f->hb_min;
    for (int i = 0; i < 3; i++) {                     /* full field of view */
        m.binning = 1u << i;
        m.width = f->sensor_width >> i;
        m.height = i == 2 ? MT9P001_BIN4_HEIGHT_MAX : f->sensor_height >> i;
        fps[i] = mt9p001_max_frame_rate(&m);
    }
    fprintf(stderr, "camd: HBmin %u; full field of view at %.0f MHz PIXCLK: %.2f fps, "
            "binning 2 %.1f fps, binning 4 %.1f fps (more with rows skipped)\n",
            f->hb_min, f->pixclk_hz / 1e6, fps[0], fps[1], fps[2]);
}

/* ── Writer ──────────────────────────────────────────────────────────────── */

static void stop_writer(struct fpga *f)
{
    f->csr[CSR_CTRL] = 0;
    for (int i = 0; i < 2000 && (f->csr[CSR_STATUS] & 1); i++)
        sleep_ms(1);
    f->running = 0;
}

static int same_cfg(const struct image_cfg *a, const struct image_cfg *b)
{
    return a->width == b->width && a->height == b->height &&
           a->offset_x == b->offset_x && a->offset_y == b->offset_y &&
           a->pixel_format == b->pixel_format && a->test_pattern == b->test_pattern &&
           a->frame_rate == b->frame_rate && a->binning == b->binning &&
           a->skip_rows == b->skip_rows && a->digital_binning == b->digital_binning &&
           a->color_correction == b->color_correction && a->srgb == b->srgb;
}

static int start_writer(struct fpga *f, const struct image_cfg *img)
{
    uint32_t db = digital_binning(img), log2 = db == 4 ? 2 : db == 2 ? 1 : 0;

    stop_writer(f);
    f->timeout_ns = FRAME_TIMEOUT_NS;
    /* As many buffers as fit, each one image long. */
    f->stride = (cam_payload_size(img) + 4095) & ~4095u;
    f->nbufs = f->fb_size / f->stride > 16 ? 16 : f->fb_size / f->stride;
    if (f->nbufs < 2) {
        fprintf(stderr, "camd: frame-buffer region too small for this image\n");
        return -1;
    }
    if (img->test_pattern == TEST_PATTERN_OFF) {
        struct mt9p001_mode m = sensor_mode(f, img);
        struct mt9p001_regs r;

        if (!f->sensor) {
            if (!f->warned_no_sensor)
                fprintf(stderr, "camd: TestPattern Off needs the D5M sensor\n");
            f->warned_no_sensor = 1;
            return -1;
        }
        mt9p001_compute(&m, &r);
        if (mt9p001_apply(&f->i2c, &r) < 0) {
            fprintf(stderr, "camd: sensor did not acknowledge its configuration\n");
            return -1;
        }
        isp_load_matrix(f, (int)img->color_correction);
        isp_load_gamma(f, (int)img->srgb);
        isp_set_gains(f, &r);
        f->csr[CSR_ISP_CTRL] = isp_format(img) | log2 << 4;
        f->csr[CSR_FRAME_INTERVAL] = 0;               /* the sensor paces frames */
        f->timeout_ns += (uint64_t)(3e9 / r.frame_rate);
        fprintf(stderr, "camd: %s %ux%u+%u+%u, binning %u%s x %u, at %.3f fps, "
                "exposure %.0f us, gain 0x%02x\n",
                img->pixel_format == PFNC_RGB8 ? "RGB8" :
                img->pixel_format == PFNC_MONO8 ? "Mono8" : "BayerGR8",
                img->width, img->height,
                img->offset_x, img->offset_y, img->binning ? img->binning : 1,
                img->binning > 1 && img->skip_rows ? " (rows skipped)" : "", db,
                r.frame_rate, r.exposure_us, r.gain_green);
    } else {
        f->csr[CSR_ISP_CTRL] = ISP_FMT_RAW;
        f->csr[CSR_FRAME_INTERVAL] = (uint32_t)(FABRIC_CLK_HZ / img->frame_rate);
    }
    f->csr[CSR_WIDTH] = img->width;
    f->csr[CSR_HEIGHT] = img->height;
    f->csr[CSR_OFFSET_X] = img->offset_x;
    f->csr[CSR_OFFSET_Y] = img->offset_y;
    f->csr[CSR_PATTERN] = img->test_pattern;
    f->csr[CSR_FORMAT] = img->pixel_format == PFNC_MONO8 ? 1 : 0;
    f->csr[CSR_BUF_BASE] = f->fb_base;
    f->csr[CSR_BUF_STRIDE] = f->stride;
    f->csr[CSR_BUF_COUNT] = f->nbufs;
    if (f->hdmi) {
        /* 1:1 window centered on the frame (negative: black borders). */
        f->csr[HDMI_SRC_X] = (uint32_t)(((int32_t)img->width - HDMI_WIDTH) / 2);
        f->csr[HDMI_SRC_Y] = (uint32_t)(((int32_t)img->height - HDMI_HEIGHT) / 2);
    }
    f->csr[CSR_CTRL] = 1;
    f->applied = *img;
    f->running = 1;
    f->last_count = 0;
    f->ae_next = AE_SETTLE_FRAMES;                    /* FRAME_COUNT restarts at 0 */
    f->ae_moving = f->opts.auto_exposure || f->opts.auto_wb;   /* until measured */
    return 0;
}

/* camd --focus: log the focus measure of the latest sensor frame once a
 * second, with the best so far, while the lens is turned. Noise counts in the
 * measure and depends on gain, so it pauses while the auto exposure moves and
 * the best starts over afterwards. */
static void focus_run(struct fpga *f)
{
    const struct image_cfg *img = &f->applied;
    double v;

    if (f->ae_moving)
        f->focus_best = 0.0;
    if (!f->opts.focus || f->ae_moving || !f->running ||
        img->pixel_format == PFNC_RGB8 ||             /* one byte per pixel only */
        img->test_pattern != TEST_PATTERN_OFF || f->csr[CSR_FRAME_COUNT] == 0 ||
        now_ns() - f->focus_ns < 1000000000ull)
        return;
    f->focus_ns = now_ns();
    v = ae_focus(f->fb + (size_t)((f->csr[CSR_STATUS] >> 8) & 0xF) * f->stride,
                 img->width, img->height, AE_CELLS);
    if (v > f->focus_best)
        f->focus_best = v;
    fprintf(stderr, "camd: focus %6.2f  (best %6.2f)%s\n", v, f->focus_best,
            v >= f->focus_best * 0.97 ? "  <-- at best" : "");
}

/* Auto exposure and white balance: take the pipeline's statistics of the
 * latest sensor frame and adjust shutter, gain and the red and blue gains.
 * A change written during one frame shows fully only a few frames later
 * (rolling shutter, changes synchronized to frame starts), so the frames in
 * between are not measured. */
static void ae_run(struct fpga *f)
{
    const struct image_cfg *img = &f->applied;
    struct ae_setting set = { f->opts.exposure_us, f->opts.gain };
    struct mt9p001_mode m;
    struct mt9p001_regs r;
    struct ae_limits l;
    struct ae_stats s;
    uint32_t count;
    int changed;

    if (!(f->opts.auto_exposure || f->opts.auto_wb) || !f->running ||
        img->test_pattern != TEST_PATTERN_OFF)
        return;
    count = f->csr[CSR_FRAME_COUNT];
    if ((int32_t)(count - f->ae_next) < 0)
        return;
    if (isp_stats(f, img, &s) < 0)
        return;

    /* The longest exposure is the frame time at the current frame rate. */
    m = sensor_mode(f, img);
    m.exposure_us = 1e9;
    mt9p001_compute(&m, &r);
    l = (struct ae_limits){
        .exposure_min_us = AE_EXPOSURE_MIN_US, .exposure_max_us = r.exposure_us,
        .gain_min = 1.0, .gain_max = AE_GAIN_MAX, .target = f->opts.ae_target,
    };
    if (set.exposure_us > l.exposure_max_us)
        set.exposure_us = l.exposure_max_us;          /* frame rate went up */

    changed = f->opts.auto_exposure && ae_step(&l, &s, &set);
    if (f->opts.auto_wb)
        changed |= awb_step(&s, &f->opts.wb_red, &f->opts.wb_blue);
    if (changed) {
        f->opts.exposure_us = set.exposure_us;
        f->opts.gain = set.gain;
        m = sensor_mode(f, img);
        mt9p001_compute(&m, &r);
        if (mt9p001_set_exposure(&f->i2c, &r) < 0)
            fprintf(stderr, "camd: sensor did not acknowledge the exposure\n");
        isp_set_gains(f, &r);
        f->ae_next = count + AE_SETTLE_FRAMES;
    } else {
        f->ae_next = count + 1;
    }
    /* Log the way there at most once a second, and where it settles. */
    if ((changed && now_ns() - f->ae_log_ns > 1000000000ull) || (!changed && f->ae_moving)) {
        fprintf(stderr, "camd: AE %s: mean %.0f (target %.0f, %.1f %% clipped), "
                "exposure %.0f us, gain %.2f, WB R %.2f B %.2f (G %.0f R %.0f B %.0f)\n",
                changed ? "adjusting" : "settled", s.mean, l.target, 100.0 * s.clipped,
                f->opts.exposure_us, f->opts.gain, f->opts.wb_red, f->opts.wb_blue,
                s.green, s.red, s.blue);
        f->ae_log_ns = now_ns();
    }
    f->ae_moving = changed;
}

static const uint8_t *fpga_next(struct frame_source *src, const struct image_cfg *img,
                                uint32_t n)
{
    struct fpga *f = src->priv;
    uint64_t deadline;
    uint32_t count, status;

    (void)n;
    if (!f->running || !same_cfg(&f->applied, img)) {
        if (start_writer(f, img) < 0) {
            sleep_ms(500);                            /* don't spin on the error */
            return NULL;
        }
    }

    deadline = now_ns() + f->timeout_ns;
    while ((count = f->csr[CSR_FRAME_COUNT]) == f->last_count) {
        if (now_ns() > deadline) {
            fprintf(stderr, "camd: no frame from FPGA within %.1f s (STATUS 0x%08x, "
                    "sensor frames %u, bad %u)\n", f->timeout_ns / 1e9,
                    f->csr[CSR_STATUS], f->csr[CSR_CAP_FRAMES], f->csr[CSR_BAD_FRAMES]);
            f->running = 0;                           /* reconfigure on retry */
            return NULL;
        }
        sleep_ms(1);
    }
    status = f->csr[CSR_STATUS];
    if (status & 2)
        fprintf(stderr, "camd: FPGA reported a DDR write error\n");
    if (count - f->last_count > 1 && f->last_count != 0)
        f->overruns += count - f->last_count - 1;   /* frames skipped by the streamer */
    f->last_count = count;
    ae_run(f);
    focus_run(f);
    return f->fb + (size_t)((status >> 8) & 0xF) * f->stride;
}

/* No client is streaming: keep frames coming for the HDMI preview. */
static void fpga_preview(struct frame_source *src, const struct image_cfg *img)
{
    struct fpga *f = src->priv;
    struct image_cfg p = *img;

    /* The monitor gets the image pipeline's output (demosaic, white balance,
     * color matrix, gamma) whatever format the next client will ask for.
     * Not for --hdmi grey and --focus, which want the sensor's own values,
     * and not for test patterns, which do not pass through the pipeline. */
    if (f->opts.hdmi_mode == 0 && !f->opts.focus && p.test_pattern == TEST_PATTERN_OFF)
        p.pixel_format = PFNC_RGB8;
    if (!f->running || !same_cfg(&f->applied, &p))
        start_writer(f, &p);
    ae_run(f);
    focus_run(f);
}

static void fpga_poll(struct frame_source *src)
{
    struct fpga *f = src->priv;
    int hpd = 0, rc;

    if (!f->hdmi)
        return;
    rc = adv7513_poll(&f->hdmi_i2c, &hpd);
    if (rc >= 0 && hpd != f->hdmi_hpd)
        fprintf(stderr, "camd: HDMI monitor %s\n", hpd ? "connected" : "disconnected");
    if (rc == 1)
        fprintf(stderr, "camd: ADV7513 configured\n");
    if (rc >= 0)
        f->hdmi_hpd = hpd;
}

/* The sensor's values are linear in light; a monitor expects them encoded
 * with the sRGB curve, or shadows look black. The LUT removes the black
 * level and applies the curve (the GigE stream stays linear). */
static void hdmi_load_lut(volatile uint32_t *csr)
{
    for (unsigned i = 0; i < 256; i++) {
        double x = (i - AE_BLACK_LEVEL) / (255.0 - AE_BLACK_LEVEL), y;

        x = x < 0.0 ? 0.0 : x > 1.0 ? 1.0 : x;
        y = x <= 0.0031308 ? 12.92 * x : 1.055 * pow(x, 1.0 / 2.4) - 0.055;
        csr[HDMI_LUT] = i << 8 | (unsigned)lround(255.0 * y);
    }
}

static float fpga_max_frame_rate(struct frame_source *src, const struct image_cfg *img)
{
    struct fpga *f = src->priv;
    struct mt9p001_mode m;
    double max;

    if (img->test_pattern != TEST_PATTERN_OFF || !f->sensor)
        return FRAME_RATE_MAX;
    m = sensor_mode(f, img);
    max = mt9p001_max_frame_rate(&m);
    /* Round down to what a float register holds, so writing Max back works. */
    return max < FRAME_RATE_MAX ? (float)(max * 0.9999) : FRAME_RATE_MAX;
}

static void fpga_counters(struct frame_source *src, uint32_t *overflows, uint32_t *bad)
{
    struct fpga *f = src->priv;

    *overflows = f->csr[CSR_CAP_OVERFLOWS] - f->overflows0;
    *bad = f->csr[CSR_BAD_FRAMES] - f->bad0;
}

static void fpga_close(struct frame_source *src)
{
    struct fpga *f = src->priv;

    stop_writer(f);
    f->csr[CSR_SENSOR_CTRL] = 0;                      /* sensor in reset, unclocked */
    if (f->hdmi)
        f->csr[HDMI_CTRL] = 0;
    munmap(f->fb, f->fb_size);
    munmap((void *)f->csr, 4096);
    free(f);
    free(src);
}

struct frame_source *source_fpga_open(uint32_t sensor_width, uint32_t sensor_height,
                                      uint32_t fb_base, uint32_t fb_size,
                                      const struct sensor_opts *opts)
{
    struct frame_source *src;
    struct fpga *f;
    uint16_t version;

    if (!region_is_free(fb_base, fb_size) || !fpga_ready())
        return NULL;

    src = calloc(1, sizeof(*src));
    f = calloc(1, sizeof(*f));
    if (!src || !f)
        goto fail;

    f->csr = open_csr(sensor_width);
    if (!f->csr)
        goto fail;

    f->fb_base = fb_base;
    f->fb_size = fb_size;
    f->gamma_srgb = -1;
    if (fb_size / (sensor_width * sensor_height * 3) < 2) {      /* two RGB8 frames */
        fprintf(stderr, "camd: frame-buffer region too small\n");
        goto fail;
    }
    f->fb = map_phys(fb_base, fb_size);
    if (!f->fb)
        goto fail;

    release_f2h_bridge();
    stop_writer(f);

    f->sensor_width = sensor_width;
    f->sensor_height = sensor_height;
    f->opts = *opts;
    f->hb_min = MT9P001_HBMIN_DEFAULT;
    f->pixclk_hz = 24e6;
    if (opts->dout_slew >= 0)
        mt9p001_output_slew((unsigned)opts->dout_slew, MT9P001_PIXCLK_SLEW_DEFAULT);
    if (sensor_start(f, opts->pixclk_hz, &version, 0) == 0) {
        f->sensor = 1;
        fprintf(stderr, "camd: MT9P001 chip version 0x%04x, pixel clock %.0f MHz\n", version,
                f->pixclk_hz / 1e6);
        sensor_calibrate(f);
    } else {
        fprintf(stderr, "camd: no MT9P001 on I2C (is the D5M on JP1?); "
                "test patterns only\n");
    }
    f->overflows0 = f->csr[CSR_CAP_OVERFLOWS];
    f->bad0 = f->csr[CSR_BAD_FRAMES];

    if (f->csr[HDMI_ID] == HDMI_ID_VALUE) {
        f->hdmi = 1;
        f->hdmi_i2c = i2c_on(&f->csr[HDMI_I2C]);
        f->csr[HDMI_I2C] = 0;
        i2c_recover(&f->hdmi_i2c);
        hdmi_load_lut(f->csr);
        f->csr[HDMI_CTRL] = HDMI_SHOW | (uint32_t)opts->hdmi_mode |
                            (opts->hdmi_linear ? 0 : HDMI_MAP) |
                            (opts->hdmi_mirror ? HDMI_MIRROR : 0);
        if (adv7513_init(&f->hdmi_i2c) < 0)
            fprintf(stderr, "camd: ADV7513 does not answer on I2C\n");
        else
            fprintf(stderr, "camd: HDMI preview 1280x720p60, ADV7513 configured\n");
    }

    *src = (struct frame_source){
        .name = "fpga", .paced = 0, .next = fpga_next, .preview = fpga_preview,
        .poll = fpga_poll,
        .max_frame_rate = fpga_max_frame_rate, .counters = fpga_counters,
        .close = fpga_close, .has_sensor = f->sensor, .rgb_needs_sensor = 1, .priv = f,
    };
    fprintf(stderr, "camd: FPGA source, %u MB of frame buffers at 0x%08x\n",
            fb_size >> 20, fb_base);
    return src;
fail:
    if (f && f->csr)
        munmap((void *)f->csr, 4096);
    free(f);
    free(src);
    return NULL;
}

/* ── camd --sensor-test ──────────────────────────────────────────────────── */

#define SENSOR_TEST_FRAMES 20

/*
 * Two parts. First the sampling, as camd sets it up at start: the map of
 * sampling points at which each line of the bus reads correctly
 * (taps_calibrate), which shows how much margin the pixel clock leaves; with
 * no pixel clock given, for each one down to the first with enough margin.
 * Then, with that sampling, the sensor's color-field test pattern
 * with every pixel the same 12-bit value: OR = AND = value over a frame if
 * all 12 data lines work. All-0, all-1 and alternating values find stuck
 * lines; walking ones find lines shorted together or swapped.
 */
int source_fpga_sensor_test(double pixclk_hz, int dout_slew)
{
    static const uint16_t fixed[] = { 0x000, 0xFFF, 0x555, 0xAAA };
    volatile uint32_t *csr;
    struct fpga f = { 0 };
    struct image_cfg roi = {
        .width = 640, .height = 480, .frame_rate = 1000.0f,
        .pixel_format = PFNC_BAYER_GR8, .binning = 1, .digital_binning = 1,
    };
    struct mt9p001_mode m;
    struct mt9p001_regs r;
    uint16_t version, values[16];
    uint32_t stuck0 = 0, stuck1 = 0, flaky = 0, total_glitches = 0;
    int n = 0, bad = 0;

    if (!fpga_ready() || !(csr = open_csr(2592)))
        return 2;
    f.csr = csr;
    f.hb_min = MT9P001_HBMIN_DEFAULT;
    f.opts = (struct sensor_opts){ .exposure_us = 1000, .gain = 1.0, .wb_red = 1.0,
                                   .wb_blue = 1.0 };
    if (dout_slew >= 0)
        mt9p001_output_slew((unsigned)dout_slew, MT9P001_PIXCLK_SLEW_DEFAULT);
    if (sensor_start(&f, pixclk_hz, &version, 1) < 0) {
        fprintf(stderr, "sensor-test: no MT9P001 on I2C (SCLK/SDATA, RESETn, XCLKIN)\n");
        return 1;
    }
    printf("MT9P001 chip version 0x%04x, pixel clock %.0f MHz\n", version, f.pixclk_hz / 1e6);
    if (!f.eye_ps) {
        printf("FAIL: no sampling reads the test patterns correctly\n");
        csr[CSR_SENSOR_CTRL] = 0;
        return 1;
    }

    m = sensor_mode(&f, &roi);
    mt9p001_compute(&m, &r);
    if (mt9p001_apply(&f.i2c, &r) < 0)
        return 1;
    trim_to(csr, roi.width, roi.height);
    if (wait_cap_frames(csr, 2, 3000) < 0) {
        fprintf(stderr, "sensor-test: no frames (FVAL, LVAL)\n");
        return 1;
    }
    printf("frames arrive: %ux%u, %u pixel periods per line\n", csr[CSR_CAP_SIZE] >> 16,
           csr[CSR_CAP_SIZE] & 0xFFF, csr[CSR_CAP_LINE_PERIOD]);

    for (size_t i = 0; i < sizeof(fixed) / sizeof(fixed[0]); i++)
        values[n++] = fixed[i];
    for (int bit = 0; bit < 12; bit++)
        values[n++] = (uint16_t)(1u << bit);

    /* Per value: every frame must be 640x480 with OR = AND = value. A frame
     * with a wrong size or irregular lines means LINE_VALID or FRAME_VALID
     * glitched (signal integrity, plan risk R3). */
    printf("value  OR     AND    glitched frames\n");
    for (int i = 0; i < n; i++) {
        uint32_t or_ = 0, and_ = 0xFFF, glitches = 0, seen;

        mt9p001_color_field(&f.i2c, 1, values[i]);
        wait_cap_frames(csr, 3, 3000);                /* let the change settle */
        seen = csr[CSR_CAP_FRAMES];
        for (int k = 0; k < SENSOR_TEST_FRAMES; k++) {
            uint32_t bits, size;

            if (wait_cap_frames(csr, 1, 3000) < 0)
                break;
            if (csr[CSR_CAP_FRAMES] - seen > 1)
                k += (int)(csr[CSR_CAP_FRAMES] - seen - 1);   /* missed polls */
            seen = csr[CSR_CAP_FRAMES];
            bits = csr[CSR_CAP_BITS];
            size = csr[CSR_CAP_SIZE];
            or_ |= bits & 0xFFF;
            and_ &= (bits >> 16) & 0xFFF;
            if (size != (640u << 16 | 480u) || csr[CSR_CAP_FLAGS])
                glitches++;
        }
        printf("0x%03x  0x%03x  0x%03x  %u/%d%s\n", values[i], or_, and_, glitches,
               SENSOR_TEST_FRAMES,
               or_ == values[i] && and_ == values[i] ? "" : "  <-- data mismatch");
        if (or_ != values[i] || and_ != values[i])
            bad++;
        total_glitches += glitches;
        stuck1 |= and_ & ~values[i];
        stuck0 |= ~or_ & values[i] & 0xFFF;
        flaky |= (or_ ^ and_) & 0xFFF;
    }
    mt9p001_color_field(&f.i2c, 0, 0);
    csr[CSR_SENSOR_CTRL] = 0;

    if (!bad && !total_glitches) {
        printf("PASS: all 12 data lines, no glitched frames\n");
        return 0;
    }
    if (bad)
        printf("FAIL: lines read 1 when 0 (stuck high or shorted): 0x%03x, "
               "read 0 when 1 (stuck low or open): 0x%03x, wrong in some pixels only "
               "(sampling or crosstalk): 0x%03x\n", stuck1, stuck0, flaky & ~stuck1 & ~stuck0);
    if (total_glitches)
        printf("FAIL: %u glitched frames (sync or clock integrity)\n", total_glitches);
    return 1;
}

/* ── camd --sensor-reg ───────────────────────────────────────────────────── */

int source_fpga_sensor_regs(char **specs, int n)
{
    volatile uint32_t *csr;
    struct i2c_bus bus;
    uint16_t version;
    int rc = 0;

    if (!fpga_ready() || !(csr = open_csr(2592)))
        return 2;
    bus = i2c_on(&csr[CSR_I2C]);
    /* Power the sensor up only if it is held in reset (camd not running). */
    if (!(csr[CSR_SENSOR_CTRL] & SENSOR_RESET_N)) {
        if (sensor_power_up(csr, &bus, &version, XCLKIN_HZ) < 0) {
            fprintf(stderr, "sensor-reg: no MT9P001 on I2C\n");
            return 1;
        }
        csr[CSR_SENSOR_CTRL] = SENSOR_XCLK | SENSOR_RESET_N | SENSOR_CAPTURE;
    }
    for (int i = 0; i < n; i++) {
        char *eq;
        unsigned long reg = strtoul(specs[i], &eq, 0);
        uint16_t v;

        if (*eq == '=') {
            v = (uint16_t)strtoul(eq + 1, NULL, 0);
            if (i2c_write16(&bus, MT9P001_I2C_ADDR, (uint8_t)reg, v) < 0) {
                printf("R0x%02lx write: no ACK\n", reg);
                rc = 1;
            } else {
                printf("R0x%02lx <- 0x%04x\n", reg, v);
            }
        } else if (i2c_read16(&bus, MT9P001_I2C_ADDR, (uint8_t)reg, &v) < 0) {
            printf("R0x%02lx read: no ACK\n", reg);
            rc = 1;
        } else {
            printf("R0x%02lx = 0x%04x\n", reg, v);
        }
    }
    if (wait_cap_frames(csr, 3, 3000) == 0) {
        uint32_t size = csr[CSR_CAP_SIZE], bits = csr[CSR_CAP_BITS];

        printf("capture: %ux%u, %u PIXCLKs per line, frame %.1f ms, "
               "OR 0x%03x AND 0x%03x, flags %u\n", size >> 16, size & 0xFFF,
               csr[CSR_CAP_LINE_PERIOD], csr[CSR_FRAME_PERIOD] / 50e3,
               bits & 0xFFF, (bits >> 16) & 0xFFF, csr[CSR_CAP_FLAGS]);
    } else {
        printf("capture: no frames\n");
    }
    return rc;
}
