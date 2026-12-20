library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.cam_pkg.all;

--------------------------------------------------------------------------------
-- isp_stats — per-frame sums for auto exposure and auto white balance.
--
-- Works on 2x2 Bayer cells (G1 R / B G2), after black level and white
-- balance, taken from isp_window's taps whenever the centre is a G2. A cell's
-- green is the mean of G1 and G2.
--
--   all    cells without a saturated sensor value: sums of G, R, B and their
--          number. The cells that are missing from the frame's total are the
--          saturated ones (for auto exposure).
--   grey   the cells of those that look neutral with the white balance in
--          use: R and B between 0.75 G and 1.31 G, and G at least 256. A
--          coloured object does not disturb their R : G : B (for auto white
--          balance).
--
-- The sums restart at in_sof. `latch` copies them to `stats` (words 2..7 of
-- cam_pkg's statistics).
--------------------------------------------------------------------------------
entity isp_stats is
  port (
    clk      : in  std_logic;
    in_valid : in  std_logic;
    in_sof   : in  std_logic;
    in_xodd  : in  std_logic;
    in_yodd  : in  std_logic;
    in_taps  : in  taps_t;
    latch    : in  std_logic;
    stats    : out stat_array_t
  );
end entity isp_stats;

architecture rtl of isp_stats is

  signal s1_valid, s1_clear, s1_sat : std_logic := '0';
  signal s1_g, s1_r, s1_b : unsigned(11 downto 0) := (others => '0');
  signal s2_valid, s2_clear, s2_grey : std_logic := '0';
  signal s2_g, s2_r, s2_b : unsigned(11 downto 0) := (others => '0');

  type sum_array_t is array (0 to 5) of unsigned(39 downto 0);
  signal sum    : sum_array_t := (others => (others => '0'));
  signal n_all  : unsigned(23 downto 0) := (others => '0');
  signal n_grey : unsigned(23 downto 0) := (others => '0');

begin

  process (clk)
    variable g1, r, b, g2 : isp_px_t;
    variable gsum : unsigned(12 downto 0);
    variable g3, g21, r4, r16, b4, b16 : unsigned(16 downto 0);
  begin
    if rising_edge(clk) then
      -- Stage 1: the cell
      g1 := in_taps(5 * 1 + 1);
      r  := in_taps(5 * 1 + 2);
      b  := in_taps(5 * 2 + 1);
      g2 := in_taps(5 * 2 + 2);
      gsum := ('0' & unsigned(g1(11 downto 0))) + ('0' & unsigned(g2(11 downto 0)));
      s1_g     <= gsum(12 downto 1);
      s1_r     <= unsigned(r(11 downto 0));
      s1_b     <= unsigned(b(11 downto 0));
      s1_sat   <= g1(12) or r(12) or b(12) or g2(12);
      s1_valid <= in_valid and in_xodd and in_yodd;
      s1_clear <= in_valid and in_sof;

      -- Stage 2: neutral?
      g3  := resize(s1_g & "0", 17) + s1_g;                  -- 3 G
      g21 := resize(s1_g & "0000", 17) + resize(s1_g & "00", 17) + s1_g;   -- 21 G
      r4  := resize(s1_r & "00", 17);
      r16 := resize(s1_r & "0000", 17);
      b4  := resize(s1_b & "00", 17);
      b16 := resize(s1_b & "0000", 17);
      s2_grey <= '0';
      if r4 >= g3 and r16 <= g21 and b4 >= g3 and b16 <= g21 and s1_g >= 256 then
        s2_grey <= '1';
      end if;
      s2_g     <= s1_g;
      s2_r     <= s1_r;
      s2_b     <= s1_b;
      s2_valid <= s1_valid and not s1_sat;
      s2_clear <= s1_clear;

      -- Stage 3: sums
      if s2_clear = '1' then
        sum    <= (others => (others => '0'));
        n_all  <= (others => '0');
        n_grey <= (others => '0');
      elsif s2_valid = '1' then
        sum(0) <= sum(0) + s2_g;
        sum(1) <= sum(1) + s2_r;
        sum(2) <= sum(2) + s2_b;
        n_all  <= n_all + 1;
        if s2_grey = '1' then
          sum(3) <= sum(3) + s2_g;
          sum(4) <= sum(4) + s2_r;
          sum(5) <= sum(5) + s2_b;
          n_grey <= n_grey + 1;
        end if;
      end if;

      if latch = '1' then
        stats(2) <= std_logic_vector(n_all)  & std_logic_vector(sum(0));
        stats(3) <= x"000000" & std_logic_vector(sum(1));
        stats(4) <= x"000000" & std_logic_vector(sum(2));
        stats(5) <= std_logic_vector(n_grey) & std_logic_vector(sum(3));
        stats(6) <= x"000000" & std_logic_vector(sum(4));
        stats(7) <= x"000000" & std_logic_vector(sum(5));
      end if;
    end if;
  end process;

  stats(0) <= (others => '0');
  stats(1) <= (others => '0');

end architecture rtl;
