library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

--------------------------------------------------------------------------------
-- isp_ccm — 3x3 colour correction matrix on linear RGB.
--
--   R' = (m0 R + m1 G + m2 B) / 1024     G' = (m3 R + m4 G + m5 B) / 1024
--   B' = (m6 R + m7 G + m8 B) / 1024
--
-- The coefficients are signed, 13 bits, in units of 1/1024 (-4 .. +3.999);
-- coefficient k is `matrix`[13k+12 : 13k]. Results are rounded and clamped
-- to 0..4095; with the unit matrix (1024 on the diagonal) the output equals
-- the input. Latency: 3 clock cycles.
--------------------------------------------------------------------------------
entity isp_ccm is
  port (
    clk       : in  std_logic;
    matrix    : in  std_logic_vector(116 downto 0);

    in_valid  : in  std_logic;
    in_sof    : in  std_logic;
    in_eol    : in  std_logic;
    in_r      : in  unsigned(11 downto 0);
    in_g      : in  unsigned(11 downto 0);
    in_b      : in  unsigned(11 downto 0);

    out_valid : out std_logic;
    out_sof   : out std_logic;
    out_eol   : out std_logic;
    out_r     : out unsigned(11 downto 0);
    out_g     : out unsigned(11 downto 0);
    out_b     : out unsigned(11 downto 0)
  );
end entity isp_ccm;

architecture rtl of isp_ccm is

  type prod_array_t is array (0 to 8) of signed(25 downto 0);
  type sum_array_t  is array (0 to 2) of signed(27 downto 0);
  signal prod : prod_array_t := (others => (others => '0'));
  signal sum  : sum_array_t  := (others => (others => '0'));
  signal v1, v2 : std_logic := '0';
  signal sof1, sof2, eol1, eol2 : std_logic := '0';

  function clamp(v : signed(27 downto 0)) return unsigned is
    variable r : signed(27 downto 0);
  begin
    r := shift_right(v, 10);
    if r < 0 then
      return to_unsigned(0, 12);
    elsif r > 4095 then
      return to_unsigned(4095, 12);
    end if;
    return unsigned(r(11 downto 0));
  end function;

begin

  process (clk)
    variable x : signed(12 downto 0);
  begin
    if rising_edge(clk) then
      for k in 0 to 8 loop
        case k mod 3 is
          when 0      => x := signed('0' & in_r);
          when 1      => x := signed('0' & in_g);
          when others => x := signed('0' & in_b);
        end case;
        prod(k) <= x * signed(matrix(13 * k + 12 downto 13 * k));
      end loop;
      v1   <= in_valid;
      sof1 <= in_sof;
      eol1 <= in_eol;

      for i in 0 to 2 loop
        sum(i) <= resize(prod(3 * i), 28) + resize(prod(3 * i + 1), 28) +
                  resize(prod(3 * i + 2), 28) + 512;
      end loop;
      v2   <= v1;
      sof2 <= sof1;
      eol2 <= eol1;

      out_r     <= clamp(sum(0));
      out_g     <= clamp(sum(1));
      out_b     <= clamp(sum(2));
      out_valid <= v2;
      out_sof   <= sof2;
      out_eol   <= eol2;
    end if;
  end process;

end architecture rtl;
