library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

--------------------------------------------------------------------------------
-- d5m_capture — turns the samples of the TRDB-D5M (MT9P001) parallel pixel
-- bus into a pixel stream.
--
-- Clocking. The sensor's PIXCLK is not used as a clock. An FPGA PLL makes
-- the sensor's 24 MHz XCLKIN, which the sensor's own PLL multiplies to its
-- pixel clock (96, 64, 48 or 24 MHz), and the clocks that sample the bus
-- (d5m_sampler) and run this block (`clk`, 96 MHz): all locked to each
-- other. d5m_sampler delivers one sample of every line per pixel period,
-- marked by `valid` (the two meet in a dual-clock FIFO). This block advances
-- only with `valid`.
--
-- `div` = 1 or 2 uses only every 2nd or 4th sample (for a sampler that
-- delivers more than one per pixel; camd leaves it 0).
--
-- Trim (for the mirrored readout camd uses): the sensor's window starts on an
-- even row and column and has an even size, so a readout mirrored in both
-- directions starts on an odd row and column and the Bayer order becomes
-- G B / R G. With `trim` set, the sensor sends a window one pixel larger on
-- every side, and this block drops the first line of each frame and the
-- first pixel of each line: the first pixel kept is a G1 again (G R / B G).
-- Of what remains, `max_width` pixels of `max_lines` lines are kept. Without
-- trim nothing is dropped; a frame of another size than max_width x
-- max_lines then reaches cam_frame_writer, which rejects it.
--
-- `enable` comes from the fabric clock domain and is synchronized here.
-- `div`, `trim`, `max_width` and `max_lines` are quasi-static: sampled at
-- each frame start. Capture starts at the next FRAME_VALID rise after
-- `enable` goes high, so frames are never cut.
--
-- Outputs: the pixel stream (px_*), `frame_start` with the first sample of
-- FRAME_VALID high, and `frame_done` one pixel period after FRAME_VALID
-- fell. The st_* results are those of the last finished frame and are
-- valid from `frame_done` on.
--------------------------------------------------------------------------------
entity d5m_capture is
  port (
    clk       : in  std_logic;
    valid     : in  std_logic;                   -- d, fval, lval are a new sample
    d         : in  std_logic_vector(11 downto 0);
    fval      : in  std_logic;
    lval      : in  std_logic;
    pixclk    : in  std_logic;                   -- the pin, sampled as data
    enable    : in  std_logic;                   -- asynchronous
    div       : in  std_logic_vector(1 downto 0);   -- use every 1st, 2nd, 4th sample
    trim      : in  std_logic;
    max_width : in  unsigned(11 downto 0);
    max_lines : in  unsigned(11 downto 0);

    px_valid  : out std_logic;
    px_data   : out std_logic_vector(11 downto 0);
    px_sof    : out std_logic;                   -- first pixel of the frame
    px_eol    : out std_logic;                   -- pixel number max_width of the line

    frame_start : out std_logic;
    frame_done  : out std_logic;
    frame_width : out unsigned(11 downto 0);     -- max_width, max_lines of
    frame_lines : out unsigned(11 downto 0);     -- the frame being captured

    st_lines       : out std_logic_vector(11 downto 0);   -- lines kept
    st_last_px     : out std_logic_vector(11 downto 0);   -- pixels kept in the last line
    st_line_period : out std_logic_vector(15 downto 0);
    st_irregular   : out std_logic;
    st_bits        : out std_logic_vector(95 downto 0);   -- per Bayer position p:
                                                          -- OR [24p+11:24p], AND [24p+23:24p+12]
    st_pixclk      : out std_logic_vector(1 downto 0)     -- PIXCLK seen low, high
  );
end entity d5m_capture;

architecture rtl of d5m_capture is

  -- Input registers: placed in the I/O cells (FAST_INPUT_REGISTER).
  signal d_r     : std_logic_vector(11 downto 0) := (others => '0');
  signal fval_r  : std_logic := '0';
  signal lval_r  : std_logic := '0';
  signal pclk_r  : std_logic := '0';

  -- The sample of this pixel period, and of the periods before
  signal d_s     : std_logic_vector(11 downto 0) := (others => '0');
  signal fval_s, fval_p, fval_pp : std_logic := '0';
  signal lval_s, lval_p          : std_logic := '0';
  signal pclk_s  : std_logic := '0';
  signal tick_s  : std_logic := '0';

  signal en_s1, en_s2 : std_logic := '0';
  signal div_cnt      : unsigned(1 downto 0) := (others => '0');

  signal active    : std_logic := '0';
  signal first     : std_logic := '0';
  signal trim_f    : std_logic := '0';
  signal width_f   : unsigned(11 downto 0) := (others => '0');
  signal width_m1  : unsigned(11 downto 0) := (others => '0');
  signal lines_f   : unsigned(11 downto 0) := (others => '0');
  signal col       : unsigned(11 downto 0) := (others => '0');   -- pixels seen in the line
  signal raw_lines : unsigned(11 downto 0) := (others => '0');   -- lines seen in the frame
  signal pix       : unsigned(11 downto 0) := (others => '0');   -- pixels kept in the line
  signal lines     : unsigned(11 downto 0) := (others => '0');   -- lines kept in the frame
  signal last_px   : unsigned(11 downto 0) := (others => '0');
  signal lp_cnt    : unsigned(15 downto 0) := (others => '0');
  signal period    : unsigned(15 downto 0) := (others => '0');
  signal irregular : std_logic := '0';
  signal bits      : std_logic_vector(95 downto 0) := (others => '0');
  signal seen      : std_logic_vector(1 downto 0) := (others => '0');

  attribute altera_attribute : string;
  attribute altera_attribute of en_s1 : signal is
    "-name SYNCHRONIZER_IDENTIFICATION FORCED_IF_ASYNCHRONOUS";

begin

  frame_width <= width_f;
  frame_lines <= lines_f;

  process (clk)
    variable tick      : boolean;
    variable keep_line : boolean;
    variable p         : natural range 0 to 3;
  begin
    if rising_edge(clk) then
      px_valid    <= '0';
      px_sof      <= '0';
      px_eol      <= '0';
      frame_start <= '0';
      frame_done  <= '0';
      pclk_r      <= pixclk;
      en_s1       <= enable;
      en_s2       <= en_s1;

      if valid = '1' then
        d_r    <= d;
        fval_r <= fval;
        lval_r <= lval;

        -- ── One sample per pixel period ─────────────────────────────────
        tick := div_cnt = 0;
        if (div = "00") or (div = "01" and div_cnt = 1) or div_cnt = 3 then
          div_cnt <= (others => '0');
        else
          div_cnt <= div_cnt + 1;
        end if;

        tick_s <= '0';
        if tick then
          tick_s  <= '1';
          d_s     <= d_r;
          pclk_s  <= pclk_r;
          fval_s  <= fval_r;
          fval_p  <= fval_s;
          fval_pp <= fval_p;
          lval_s  <= lval_r;
          lval_p  <= lval_s;
        end if;

        px_data     <= d_s;

        -- ── Frame start: with the first sample of FRAME_VALID high, so the
        -- counters are ready for a line that starts together with the frame.
        if tick and fval_r = '1' and fval_s = '0' then
          active    <= en_s2;
          first     <= '1';
          trim_f    <= trim;
          width_f   <= max_width;
          width_m1  <= max_width - 1;
          lines_f   <= max_lines;
          col       <= (others => '0');
          raw_lines <= (others => '0');
          pix       <= (others => '0');
          lines     <= (others => '0');
          irregular <= '0';
          seen      <= "00";
          for i in 0 to 3 loop
            bits(24 * i + 11 downto 24 * i)      <= (others => '0');
            bits(24 * i + 23 downto 24 * i + 12) <= (others => '1');
          end loop;
          frame_start <= en_s2;

        elsif tick_s = '1' then
          -- ── Line period (between consecutive LINE_VALID rises) ────────
          if lval_s = '1' and lval_p = '0' then
            if active = '1' and lines /= 0 then
              period <= lp_cnt + 1;
            end if;
            lp_cnt <= (others => '0');
          elsif lp_cnt /= x"FFFE" then
            lp_cnt <= lp_cnt + 1;
          end if;

          if active = '1' then
            keep_line := trim_f = '0' or (raw_lines /= 0 and lines < lines_f);

            -- ── Pixel ───────────────────────────────────────────────────
            if lval_s = '1' then
              if keep_line and (trim_f = '0' or (col /= 0 and pix < width_f)) then
                px_valid <= '1';
                px_sof   <= first;
                first    <= '0';
                if pix = width_m1 then
                  px_eol <= '1';
                end if;
                p := 0;
                if pix(0) = '1' then
                  p := p + 1;
                end if;
                if lines(0) = '1' then
                  p := p + 2;
                end if;
                bits(24 * p + 11 downto 24 * p) <=
                  bits(24 * p + 11 downto 24 * p) or d_s;
                bits(24 * p + 23 downto 24 * p + 12) <=
                  bits(24 * p + 23 downto 24 * p + 12) and d_s;
                if pclk_s = '1' then
                  seen(1) <= '1';
                else
                  seen(0) <= '1';
                end if;
                pix <= pix + 1;
              end if;
              col <= col + 1;
            end if;

            -- ── Line end ────────────────────────────────────────────────
            if lval_s = '0' and lval_p = '1' then
              if keep_line then
                if lines /= 0 and pix /= last_px then
                  irregular <= '1';
                end if;
                last_px <= pix;
                lines   <= lines + 1;
              end if;
              raw_lines <= raw_lines + 1;
              col       <= (others => '0');
              pix       <= (others => '0');
            end if;

            -- ── Frame end, one pixel period after FRAME_VALID fell (a last
            -- line that ends together with the frame is counted first) ────
            if fval_p = '0' and fval_pp = '1' then
              active         <= '0';
              frame_done     <= '1';
              st_lines       <= std_logic_vector(lines);
              st_last_px     <= std_logic_vector(last_px);
              st_line_period <= std_logic_vector(period);
              st_irregular   <= irregular;
              st_bits        <= bits;
              st_pixclk      <= seen;
            end if;
          end if;
        end if;
      end if;
    end if;
  end process;

end architecture rtl;
