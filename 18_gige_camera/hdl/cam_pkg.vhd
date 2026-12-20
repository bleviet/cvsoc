library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

--------------------------------------------------------------------------------
-- cam_pkg — shared by the pixel-domain blocks (d5m_capture, the isp_* stages,
-- isp_pack) and cam_frame_writer.
--
-- 1. The word format isp_pack sends to cam_frame_writer through async_fifo
--    (68 bits per word):
--
--   [67:66] tag
--           TAG_PIXELS  8 bytes of image data, byte 0 in bits [7:0]
--           TAG_SOF     the same, and the first word of a frame
--           TAG_TRAILER end of frame, sent after FRAME_VALID falls
--           TAG_FILL    FILL_WORDS of these follow every trailer, so every
--                       frame brings at least one full burst of words after
--                       its last pixel: the writer never waits for a frame
--                       that ended early (cam_frame_writer starts a burst
--                       only when all its words are in the FIFO). They carry
--                       the frame's statistics, see below.
--   [65:64] flags (trailer only)
--           bit 64: FIFO overflow, words of this frame were dropped
--           bit 65: lines of this frame had different lengths
--   [63:0]  image data, or for a trailer (sizes as the sensor sent them,
--           before any binning in the ISP):
--           [11:0]  lines in the frame
--           [23:12] pixels in the last line
--           [39:24] line period, pixel periods from one LINE_VALID rise to the
--                   next (saturates at 0xFFFF)
--           [51:40] OR  of all 12-bit pixels in the frame
--           [63:52] AND of all 12-bit pixels in the frame
--
--    Fill word n carries statistic n in [63:0]:
--      0  OR/AND of the pixels at Bayer position 0 (even row, even column)
--         in [11:0]/[23:12], position 1 (even row, odd column) in
--         [35:24]/[47:36]; [48] PIXCLK pin seen low, [49] seen high at the
--         sampling instants of the frame's pixels
--      1  the same for positions 2 and 3 (odd rows)
--      2  2x2 cells without a saturated pixel: [39:0] sum of green,
--         [63:40] number of cells
--      3  those cells: [39:0] sum of red        4  [39:0] sum of blue
--      5  near-neutral cells: [39:0] sum of green, [63:40] number of cells
--      6  those cells: [39:0] sum of red        7  [39:0] sum of blue
--      8..14  zero
--    The sums are of 12-bit values after black level and white balance; a
--    cell's green is the mean of its two greens.
--
--    OR and AND expose stuck, swapped or mistimed data lines: with the
--    sensor's color-field test pattern every Bayer position holds one value,
--    so OR = AND = that value.
--
-- 2. The 5x5 neighbourhood isp_window hands to isp_demosaic and isp_stats.
--------------------------------------------------------------------------------
package cam_pkg is

  constant CAP_WORD_WIDTH : positive := 68;

  constant TAG_PIXELS  : std_logic_vector(1 downto 0) := "00";
  constant TAG_SOF     : std_logic_vector(1 downto 0) := "01";
  constant TAG_TRAILER : std_logic_vector(1 downto 0) := "10";
  constant TAG_FILL    : std_logic_vector(1 downto 0) := "11";
  constant FILL_WORDS  : natural := 15;

  constant FLAG_OVERFLOW  : natural := 64;
  constant FLAG_IRREGULAR : natural := 65;

  constant STAT_WORDS : natural := 8;      -- fill words that carry statistics
  type stat_array_t is array (0 to STAT_WORDS - 1) of std_logic_vector(63 downto 0);

  -- A pixel inside the ISP: bit 12 = the sensor value was saturated,
  -- [11:0] = the value after black level and white balance.
  subtype isp_px_t is std_logic_vector(12 downto 0);

  -- 5x5 neighbourhood: tap(row, column) = taps(5 * row + column), row 0 on
  -- top, column 0 on the left, the centre pixel at (2, 2).
  type taps_t is array (0 to 24) of isp_px_t;

  -- Output formats (ISP_CTRL[1:0])
  constant FMT_RAW  : std_logic_vector(1 downto 0) := "00";   -- sensor Bayer, 8 bit
  constant FMT_RGB  : std_logic_vector(1 downto 0) := "01";   -- RGB8
  constant FMT_MONO : std_logic_vector(1 downto 0) := "10";   -- Mono8 (luma)

  -- d5m_sampler's taps after reset: every line uses the same sample, in
  -- the middle of the range.
  constant TAPS_RESET : std_logic_vector(55 downto 0) := x"55555555555555";

end package cam_pkg;
