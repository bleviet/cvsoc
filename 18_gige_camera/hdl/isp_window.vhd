library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.cam_pkg.all;

--------------------------------------------------------------------------------
-- isp_window — the 5x5 neighbourhood of every pixel of a frame.
--
-- Four line buffers hold the previous four lines; with the incoming line
-- they give a column of five pixels, which shifts through a 5x5 register
-- window. The window's centre therefore lags the input by two lines and two
-- pixels. The output has exactly the size of the input: at the borders the
-- missing neighbours are mirrored (pixel -1 = pixel 1, -2 = 2, W = W - 2,
-- W + 1 = W - 3, and the same for lines), which keeps every tap on its own
-- Bayer colour.
--
-- To deliver the last two pixels of a line and the last two lines of a frame
-- the block shifts on its own: two cycles after each line, and two whole
-- lines (at full speed) after line `height` - 1. The sensor's blanking is
-- much longer than that. `busy` is high during those flushes.
--
-- `width` (4..4094, even) and `height` (4..4094, even) must be stable from
-- one in_sof to the end of the frame. in_sof restarts everything, so a
-- frame that ended early does no harm to the next one.
--
-- Latency: 3 clock cycles from the input pixel that completes a window to
-- the outputs.
--------------------------------------------------------------------------------
entity isp_window is
  port (
    clk       : in  std_logic;
    width     : in  unsigned(11 downto 0);
    height    : in  unsigned(11 downto 0);

    in_valid  : in  std_logic;
    in_sof    : in  std_logic;
    in_data   : in  isp_px_t;

    out_valid : out std_logic;
    out_sof   : out std_logic;
    out_eol   : out std_logic;
    out_xodd  : out std_logic;      -- centre pixel: odd column
    out_yodd  : out std_logic;      -- centre pixel: odd line
    out_taps  : out taps_t;
    busy      : out std_logic
  );
end entity isp_window;

architecture rtl of isp_window is

  type col_t is array (0 to 4) of isp_px_t;        -- 0 = newest line
  type win_t is array (0 to 4, 0 to 4) of isp_px_t;   -- (line 0 = newest, column 0 = newest)

  -- Position of the next input column (cx, cy); flush counters
  signal cx, cy : unsigned(12 downto 0) := (others => '0');
  signal hfl    : unsigned(1 downto 0) := (others => '0');
  signal vfl    : unsigned(1 downto 0) := (others => '0');

  -- This cycle's column, if any
  signal tick   : std_logic;
  signal tcx    : unsigned(12 downto 0);
  signal tcy    : unsigned(12 downto 0);

  signal w_m1, h_m1 : unsigned(12 downto 0);

  -- Stage 1: line-buffer outputs and the flags of the column
  signal t1_tick : std_logic := '0';
  signal t1_cx   : unsigned(11 downto 0) := (others => '0');
  signal t1_in   : isp_px_t := (others => '0');
  signal q1, q2, q3, q4 : isp_px_t;
  -- flags of the window centre (x = cx - 2, y = cy - 2)
  type flags_t is record
    ok    : std_logic;    -- the centre is inside the frame
    x0    : std_logic;    -- x = 0
    x1    : std_logic;    -- x = 1
    xl1   : std_logic;    -- x = W - 2
    xl    : std_logic;    -- x = W - 1
    y0    : std_logic;
    y1    : std_logic;
    yl1   : std_logic;
    yl    : std_logic;
    xodd  : std_logic;
    yodd  : std_logic;
  end record;
  constant FLAGS_0 : flags_t := (others => '0');
  signal t1_f, t2_f : flags_t := FLAGS_0;
  signal t2_tick    : std_logic := '0';

  signal colm : col_t;
  signal win  : win_t := (others => (others => (others => '0')));

begin

  w_m1 <= ('0' & width) - 1;
  h_m1 <= ('0' & height) - 1;

  -- ── Which column this cycle: an input pixel, or a flush column ────────
  process (in_valid, in_sof, cx, cy, hfl, vfl)
  begin
    tick <= '0';
    tcx  <= cx;
    tcy  <= cy;
    if in_valid = '1' then
      tick <= '1';
      if in_sof = '1' then
        tcx <= (others => '0');
        tcy <= (others => '0');
      end if;
    elsif hfl /= 0 or vfl /= 0 then
      tick <= '1';
    end if;
  end process;

  busy <= '1' when hfl /= 0 or vfl /= 0 else '0';

  process (clk)
    variable f : flags_t;
  begin
    if rising_edge(clk) then
      -- ── Stage 0: advance the position ───────────────────────────────
      t1_tick <= tick;
      if tick = '1' then
        t1_cx <= tcx(11 downto 0);
        t1_in <= in_data;

        f := FLAGS_0;
        if tcx >= 2 and tcy >= 2 then
          f.ok := '1';
        end if;
        if tcx = 2 then f.x0 := '1'; end if;
        if tcx = 3 then f.x1 := '1'; end if;
        if tcx = ('0' & width) then f.xl1 := '1'; end if;
        if tcx = ('0' & width) + 1 then f.xl := '1'; end if;
        if tcy = 2 then f.y0 := '1'; end if;
        if tcy = 3 then f.y1 := '1'; end if;
        if tcy = ('0' & height) then f.yl1 := '1'; end if;
        if tcy = ('0' & height) + 1 then f.yl := '1'; end if;
        f.xodd := tcx(0);
        f.yodd := tcy(0);
        t1_f <= f;

        cx <= tcx + 1;
        cy <= tcy;
        if in_valid = '1' then
          if in_sof = '1' then
            vfl <= (others => '0');
            hfl <= (others => '0');
          end if;
          if tcx = w_m1 then
            hfl <= "10";
          end if;
        elsif hfl /= 0 then
          hfl <= hfl - 1;
          if hfl = 1 then                    -- the line is complete
            cx <= (others => '0');
            cy <= cy + 1;
            if cy = h_m1 then
              vfl <= "10";
            elsif vfl /= 0 then
              vfl <= vfl - 1;
            end if;
          end if;
        else                                 -- a column of a flush line
          if cx = w_m1 then
            hfl <= "10";
          end if;
        end if;
      end if;

      -- ── Stage 1: the column of five lines, mirrored at top and bottom,
      -- enters the window ───────────────────────────────────────────────
      t2_tick <= t1_tick;
      t2_f    <= t1_f;
      if t1_tick = '1' then
        for r in 0 to 4 loop
          for c in 1 to 4 loop
            win(r, c) <= win(r, c - 1);
          end loop;
          win(r, 0) <= colm(r);
        end loop;
      end if;

      -- ── Stage 2: the taps, mirrored at the left and right edges ─────
      out_valid <= t2_tick and t2_f.ok;
      out_sof   <= t2_tick and t2_f.ok and t2_f.x0 and t2_f.y0;
      out_eol   <= t2_tick and t2_f.ok and t2_f.xl;
      out_xodd  <= t2_f.xodd;
      out_yodd  <= t2_f.yodd;
      for r in 0 to 4 loop
        -- tap row r (top = 0) is window line 4 - r; tap column c (left = 0)
        -- is window column 4 - c.
        out_taps(5 * r + 2) <= win(4 - r, 2);
        -- left neighbours: window columns 3 (x - 1) and 4 (x - 2)
        if t2_f.x0 = '1' then
          out_taps(5 * r + 1) <= win(4 - r, 1);
          out_taps(5 * r + 0) <= win(4 - r, 0);
        elsif t2_f.x1 = '1' then
          out_taps(5 * r + 1) <= win(4 - r, 3);
          out_taps(5 * r + 0) <= win(4 - r, 2);
        else
          out_taps(5 * r + 1) <= win(4 - r, 3);
          out_taps(5 * r + 0) <= win(4 - r, 4);
        end if;
        -- right neighbours: window columns 1 (x + 1) and 0 (x + 2)
        if t2_f.xl = '1' then
          out_taps(5 * r + 3) <= win(4 - r, 3);
          out_taps(5 * r + 4) <= win(4 - r, 4);
        elsif t2_f.xl1 = '1' then
          out_taps(5 * r + 3) <= win(4 - r, 1);
          out_taps(5 * r + 4) <= win(4 - r, 2);
        else
          out_taps(5 * r + 3) <= win(4 - r, 1);
          out_taps(5 * r + 4) <= win(4 - r, 0);
        end if;
      end loop;
    end if;
  end process;

  -- ── Line buffers: line n at the input, lines n-1 .. n-4 from the RAMs ──
  -- Column x is read when its pixel arrives and rewritten, one line older in
  -- each RAM, a cycle later.
  lines : block
    signal wr_addr : unsigned(11 downto 0);
    signal rd_addr : unsigned(11 downto 0);
  begin
    wr_addr <= t1_cx;
    rd_addr <= tcx(11 downto 0);
    ram1 : entity work.isp_ram
      port map (clk, t1_tick, wr_addr, t1_in, clk, rd_addr, q1);
    ram2 : entity work.isp_ram
      port map (clk, t1_tick, wr_addr, q1, clk, rd_addr, q2);
    ram3 : entity work.isp_ram
      port map (clk, t1_tick, wr_addr, q2, clk, rd_addr, q3);
    ram4 : entity work.isp_ram
      port map (clk, t1_tick, wr_addr, q3, clk, rd_addr, q4);
  end block;

  -- Column index 0 = line cy (newest) .. 4 = line cy - 4; the centre line is
  -- index 2. Mirror at the top (y = 0, 1) and the bottom (y = H - 2, H - 1).
  process (t1_in, q1, q2, q3, q4, t1_f)
  begin
    colm(2) <= q2;
    -- lines below the centre: index 1 (y + 1), 0 (y + 2)
    if t1_f.yl = '1' then
      colm(1) <= q3;
      colm(0) <= q4;
    elsif t1_f.yl1 = '1' then
      colm(1) <= q1;
      colm(0) <= q2;
    else
      colm(1) <= q1;
      colm(0) <= t1_in;
    end if;
    -- lines above the centre: index 3 (y - 1), 4 (y - 2)
    if t1_f.y0 = '1' then
      colm(3) <= q1;
      colm(4) <= t1_in;
    elsif t1_f.y1 = '1' then
      colm(3) <= q3;
      colm(4) <= q2;
    else
      colm(3) <= q3;
      colm(4) <= q4;
    end if;
  end process;

end architecture rtl;
