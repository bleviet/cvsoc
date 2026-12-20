library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

--------------------------------------------------------------------------------
-- isp_bin — averages blocks of 1x1, 2x2 or 4x4 RGB pixels (`log2` = 0, 1, 2).
--
-- Unlike the sensor's own binning this uses every pixel, after demosaicing
-- and in linear light: the image gets smaller with less noise and without
-- aliasing. Pixels are summed along the line first; the sums of the lines of
-- a block accumulate in a RAM, one entry per output pixel.
--
-- The width and height of the input must be multiples of the block size.
-- `log2` must be stable during a frame. Latency: 2 clock cycles after the
-- last pixel of a block.
--------------------------------------------------------------------------------
entity isp_bin is
  port (
    clk       : in  std_logic;
    log2      : in  std_logic_vector(1 downto 0);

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
end entity isp_bin;

architecture rtl of isp_bin is

  signal mask   : unsigned(1 downto 0);
  signal hx, vy : unsigned(1 downto 0) := (others => '0');   -- position in the block
  signal ox     : unsigned(10 downto 0) := (others => '0');  -- output column
  signal hr, hg, hb : unsigned(13 downto 0) := (others => '0');

  -- Stage A: the sum of one line of a block
  signal a_valid, a_sof, a_eol, a_first, a_last : std_logic := '0';
  signal a_ox        : unsigned(10 downto 0) := (others => '0');
  signal a_r, a_g, a_b : unsigned(15 downto 0) := (others => '0');
  signal sof_seen    : std_logic := '0';

  signal ram_q, ram_d : std_logic_vector(47 downto 0);
  signal ram_we       : std_logic;
  signal v_r, v_g, v_b : unsigned(15 downto 0);

  function scale(v : unsigned(15 downto 0); l : std_logic_vector(1 downto 0))
    return unsigned is
  begin
    case l is
      when "00"   => return v(11 downto 0);
      when "01"   => return resize(shift_right(v + 2, 2), 12);
      when others => return resize(shift_right(v + 8, 4), 12);
    end case;
  end function;

begin

  mask <= "00" when log2 = "00" else "01" when log2 = "01" else "11";

  -- Stage B: add the lines of the block above (from the RAM)
  v_r <= a_r when a_first = '1' else a_r + unsigned(ram_q(15 downto 0));
  v_g <= a_g when a_first = '1' else a_g + unsigned(ram_q(31 downto 16));
  v_b <= a_b when a_first = '1' else a_b + unsigned(ram_q(47 downto 32));

  ram_d  <= std_logic_vector(v_b) & std_logic_vector(v_g) & std_logic_vector(v_r);
  ram_we <= a_valid and not a_last;

  ram : entity work.isp_ram
    generic map (WIDTH => 48, ADDR_WIDTH => 11)
    port map (clk, ram_we, a_ox, ram_d, clk, ox, ram_q);

  process (clk)
    variable x, y : unsigned(1 downto 0);
    variable sr, sg, sb : unsigned(13 downto 0);
    variable cur_ox     : unsigned(10 downto 0);
  begin
    if rising_edge(clk) then
      a_valid <= '0';
      if in_valid = '1' then
        x := hx;
        y := vy;
        cur_ox := ox;
        if in_sof = '1' then
          x := "00";
          y := "00";
          cur_ox := (others => '0');
        end if;
        if x = 0 then
          sr := resize(in_r, 14);
          sg := resize(in_g, 14);
          sb := resize(in_b, 14);
        else
          sr := hr + in_r;
          sg := hg + in_g;
          sb := hb + in_b;
        end if;
        hr <= sr;
        hg <= sg;
        hb <= sb;

        if in_sof = '1' then
          sof_seen <= '1';
        end if;

        if x = mask then                      -- last pixel of the block's line
          a_valid <= '1';
          a_r     <= resize(sr, 16);
          a_g     <= resize(sg, 16);
          a_b     <= resize(sb, 16);
          a_ox <= cur_ox;
          cur_ox := cur_ox + 1;
          if y = 0 then a_first <= '1'; else a_first <= '0'; end if;
          if y = mask then a_last <= '1'; else a_last <= '0'; end if;
          a_sof    <= sof_seen or in_sof;
          a_eol    <= in_eol;
          if y = mask then
            sof_seen <= '0';
          end if;
          x := "00";
        else
          x := x + 1;
        end if;

        if in_eol = '1' then
          x      := "00";
          cur_ox := (others => '0');
          if y = mask then
            y := "00";
          else
            y := y + 1;
          end if;
        end if;
        hx <= x;
        vy <= y;
        ox <= cur_ox;
      end if;

      out_valid <= a_valid and a_last;
      out_sof   <= a_valid and a_last and a_sof;
      out_eol   <= a_valid and a_last and a_eol;
      out_r     <= scale(v_r, log2);
      out_g     <= scale(v_g, log2);
      out_b     <= scale(v_b, log2);
    end if;
  end process;

end architecture rtl;
