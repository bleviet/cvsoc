library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.cam_pkg.all;

--------------------------------------------------------------------------------
-- isp_demosaic — Bayer (G R / B G) to RGB, 12 bits per channel.
--
-- Malvar-He-Cutler linear interpolation ("High-quality linear interpolation
-- for demosaicing of Bayer-patterned color images", 2004): bilinear
-- interpolation of the missing colour, corrected by the gradient of the
-- colour that is known at the pixel. It needs the 5x5 neighbourhood and only
-- additions and shifts. With c the centre, N S W E its direct neighbours,
-- D the sum of the four diagonal ones and N2 S2 W2 E2 those two pixels away
-- (all times 16):
--
--   green at red or blue      8c + 4(N+S+W+E) - 2(N2+S2+W2+E2)
--   colour left and right     10c + 8(W+E) - 2D - 2(W2+E2) + (N2+S2)
--   colour above and below    10c + 8(N+S) - 2D - 2(N2+S2) + (W2+E2)
--   red at blue, blue at red  12c + 4D - 3(N2+S2+W2+E2)
--
-- Results are rounded and clamped to 0..4095. Latency: 3 clock cycles.
--------------------------------------------------------------------------------
entity isp_demosaic is
  port (
    clk       : in  std_logic;
    in_valid  : in  std_logic;
    in_sof    : in  std_logic;
    in_eol    : in  std_logic;
    in_xodd   : in  std_logic;
    in_yodd   : in  std_logic;
    in_taps   : in  taps_t;

    out_valid : out std_logic;
    out_sof   : out std_logic;
    out_eol   : out std_logic;
    out_r     : out unsigned(11 downto 0);
    out_g     : out unsigned(11 downto 0);
    out_b     : out unsigned(11 downto 0)
  );
end entity isp_demosaic;

architecture rtl of isp_demosaic is

  function tap(t : taps_t; r, c : natural) return signed is
  begin
    return signed(resize(unsigned(t(5 * r + c)(11 downto 0)), 19));
  end function;

  function clamp(v : signed(18 downto 0)) return unsigned is
    variable r : signed(18 downto 0);
  begin
    r := shift_right(v + 8, 4);
    if r < 0 then
      return to_unsigned(0, 12);
    elsif r > 4095 then
      return to_unsigned(4095, 12);
    end if;
    return unsigned(r(11 downto 0));
  end function;

  -- Stage 1: partial sums
  signal s1_c, s1_hs, s1_vs, s1_ds, s1_h2, s1_v2 : signed(18 downto 0) := (others => '0');
  signal s1_valid, s1_sof, s1_eol, s1_xodd, s1_yodd : std_logic := '0';
  -- Stage 2: the four interpolations (times 16)
  signal s2_c, s2_fg, s2_fh, s2_fv, s2_fd : signed(18 downto 0) := (others => '0');
  signal s2_valid, s2_sof, s2_eol, s2_xodd, s2_yodd : std_logic := '0';

begin

  process (clk)
  begin
    if rising_edge(clk) then
      s1_c  <= tap(in_taps, 2, 2);
      s1_hs <= tap(in_taps, 2, 1) + tap(in_taps, 2, 3);
      s1_vs <= tap(in_taps, 1, 2) + tap(in_taps, 3, 2);
      s1_ds <= tap(in_taps, 1, 1) + tap(in_taps, 1, 3) +
               tap(in_taps, 3, 1) + tap(in_taps, 3, 3);
      s1_h2 <= tap(in_taps, 2, 0) + tap(in_taps, 2, 4);
      s1_v2 <= tap(in_taps, 0, 2) + tap(in_taps, 4, 2);
      s1_valid <= in_valid;
      s1_sof   <= in_sof;
      s1_eol   <= in_eol;
      s1_xodd  <= in_xodd;
      s1_yodd  <= in_yodd;

      s2_c  <= shift_left(s1_c, 4);
      s2_fg <= shift_left(s1_c, 3) + shift_left(s1_hs + s1_vs, 2) -
               shift_left(s1_h2 + s1_v2, 1);
      s2_fh <= shift_left(s1_c, 3) + shift_left(s1_c, 1) + shift_left(s1_hs, 3) -
               shift_left(s1_ds, 1) - shift_left(s1_h2, 1) + s1_v2;
      s2_fv <= shift_left(s1_c, 3) + shift_left(s1_c, 1) + shift_left(s1_vs, 3) -
               shift_left(s1_ds, 1) - shift_left(s1_v2, 1) + s1_h2;
      s2_fd <= shift_left(s1_c, 3) + shift_left(s1_c, 2) + shift_left(s1_ds, 2) -
               shift_left(s1_h2 + s1_v2, 1) - (s1_h2 + s1_v2);
      s2_valid <= s1_valid;
      s2_sof   <= s1_sof;
      s2_eol   <= s1_eol;
      s2_xodd  <= s1_xodd;
      s2_yodd  <= s1_yodd;

      out_valid <= s2_valid;
      out_sof   <= s2_sof;
      out_eol   <= s2_eol;
      if s2_yodd = '0' and s2_xodd = '0' then      -- green, red left and right
        out_r <= clamp(s2_fh);
        out_g <= clamp(s2_c);
        out_b <= clamp(s2_fv);
      elsif s2_yodd = '0' then                     -- red
        out_r <= clamp(s2_c);
        out_g <= clamp(s2_fg);
        out_b <= clamp(s2_fd);
      elsif s2_xodd = '0' then                     -- blue
        out_r <= clamp(s2_fd);
        out_g <= clamp(s2_fg);
        out_b <= clamp(s2_c);
      else                                         -- green, blue left and right
        out_r <= clamp(s2_fv);
        out_g <= clamp(s2_c);
        out_b <= clamp(s2_fh);
      end if;
    end if;
  end process;

end architecture rtl;
