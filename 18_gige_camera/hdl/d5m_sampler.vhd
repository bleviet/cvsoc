library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

--------------------------------------------------------------------------------
-- d5m_sampler — samples the D5M's pixel bus every 5.2 ns and picks, for each
-- line separately, the sample to use.
--
-- Why. Each of the 14 lines (DOUT[11:0], LINE_VALID, FRAME_VALID) is stable
-- for only part of a pixel period, and not the same part: measured on the
-- DE10-Nano the lines are up to 3 ns apart (sensor outputs, flat cable, pins
-- all around the FPGA), a line's edges move by several ns with what its
-- neighbours do, and for some 6 ns, starting 8 ns after the bus switched, a
-- line that kept its level reads wrong (crosstalk; worst on DOUT[11:9] and
-- FRAME_VALID). No single sampling instant suits all lines, and the sensor's
-- PIXCLK is no help: it shows where the sensor's edges are, not where the
-- lines are quiet at the FPGA. See doc/README.md for the measurements.
--
-- How. `clk` is 96 MHz; both of its edges sample every pin in the I/O
-- cell's two input registers (cam_ddr_in): one sample every 5.2 ns. Each
-- line keeps its last 12 samples (62 ns). Once per pixel period, which is
-- `period` cycles of `clk` (2, 3 or 4 for a sensor pixel clock of 48, 32 or
-- 24 MHz), one of them, chosen by the line's 4-bit tap, becomes that line's
-- value for the pixel: tap 0 is the newest sample, each tap further is
-- 5.2 ns earlier. camd finds the taps with the sensor's test patterns, and
-- moves the phase of `clk` (the PLL's dynamic phase shift, 130 ps per step)
-- for the instants in between.
--
-- The pixel pipeline runs on its own 96 MHz clock (`rd_clk`) from the same
-- PLL. The phase between the two clocks changes when camd moves `clk`, so
-- the samples cross in a small dual-clock FIFO, read as soon as a word is
-- there. `rd_valid` is high for one cycle of `rd_clk` per pixel.
--
-- `taps`: line i at [4i+3 : 4i], lines 0..11 = DOUT[0..11], 12 = LINE_VALID,
-- 13 = FRAME_VALID; values 0..11. `taps` and `period` are quasi-static (from
-- another clock domain).
--------------------------------------------------------------------------------
entity d5m_sampler is
  port (
    clk      : in  std_logic;                        -- 96 MHz, phase adjustable
    d        : in  std_logic_vector(11 downto 0);
    lval     : in  std_logic;
    fval     : in  std_logic;
    taps     : in  std_logic_vector(55 downto 0);
    period   : in  std_logic_vector(3 downto 0);     -- cycles of clk per pixel, 2..8

    rd_clk   : in  std_logic;                        -- 96 MHz
    rd_valid : out std_logic;
    rd_d     : out std_logic_vector(11 downto 0);
    rd_lval  : out std_logic;
    rd_fval  : out std_logic
  );
end entity d5m_sampler;

architecture rtl of d5m_sampler is

  constant LINES : positive := 14;

  type hist_t is array (0 to LINES - 1) of std_logic_vector(11 downto 0);

  signal pad     : std_logic_vector(LINES - 1 downto 0);
  signal q_rise  : std_logic_vector(LINES - 1 downto 0);
  signal q_fall  : std_logic_vector(LINES - 1 downto 0);
  signal rise_r  : std_logic_vector(LINES - 1 downto 0) := (others => '0');
  signal fall_r  : std_logic_vector(LINES - 1 downto 0) := (others => '0');
  signal hist    : hist_t := (others => (others => '0'));   -- (0) newest
  signal taps_s1 : std_logic_vector(55 downto 0) := (others => '0');
  signal taps_s2 : std_logic_vector(55 downto 0) := (others => '0');
  signal lo      : std_logic_vector(LINES - 1 downto 0) := (others => '0');
  signal mid     : std_logic_vector(LINES - 1 downto 0) := (others => '0');
  signal hi      : std_logic_vector(LINES - 1 downto 0) := (others => '0');
  signal sel     : std_logic_vector(2 * LINES - 1 downto 0) := (others => '0');
  signal per_s1  : unsigned(3 downto 0) := "0010";
  signal per_s2  : unsigned(3 downto 0) := "0010";
  signal count   : unsigned(3 downto 0) := (others => '0');
  signal strobe  : std_logic := '0';
  signal word    : std_logic_vector(LINES - 1 downto 0) := (others => '0');
  signal wr_en   : std_logic := '0';

  signal rd_word  : std_logic_vector(LINES - 1 downto 0);
  signal rd_empty : std_logic;

  -- Keep the registers as registers: a shift register moved into a RAM
  -- block is no synchronizer (taps_s1/s2), and too slow here (hist).
  attribute altera_attribute : string;
  attribute altera_attribute of rtl : architecture is
    "-name AUTO_SHIFT_REGISTER_RECOGNITION OFF";

begin

  pad <= fval & lval & d;

  pins : for i in 0 to LINES - 1 generate
    ddr : entity work.cam_ddr_in
      port map (clk => clk, pad => pad(i), q_rise => q_rise(i), q_fall => q_fall(i));
  end generate;

  process (clk)
    variable tap : unsigned(3 downto 0);
  begin
    if rising_edge(clk) then
      taps_s1 <= taps;
      taps_s2 <= taps_s1;
      per_s1  <= unsigned(period);
      per_s2  <= per_s1;

      -- One strobe per pixel period.
      if count + 1 >= per_s2 then
        count  <= (others => '0');
        strobe <= '1';
      else
        count  <= count + 1;
        strobe <= '0';
      end if;

      -- A register of their own for the samples: the pins are all around
      -- the FPGA, the way out of an I/O cell is slow (up to 4 ns), and the
      -- clock reaches the I/O cells 1 ns later than the fabric.
      rise_r <= q_rise;
      fall_r <= q_fall;

      for i in 0 to LINES - 1 loop
        -- The falling-edge sample is the earlier of each pair.
        hist(i) <= hist(i)(9 downto 0) & fall_r(i) & rise_r(i);

        -- 12:1 selection in two steps: within each pixel period, then the
        -- period. Both `hist` and the first step move every cycle, so the
        -- sample used is that of the cycle before the word is written.
        tap := unsigned(taps_s2(4 * i + 3 downto 4 * i));
        lo(i)  <= hist(i)(to_integer(tap(1 downto 0)));
        mid(i) <= hist(i)(4 + to_integer(tap(1 downto 0)));
        hi(i)  <= hist(i)(8 + to_integer(tap(1 downto 0)));
        sel(2 * i + 1 downto 2 * i) <= std_logic_vector(tap(3 downto 2));

        if strobe = '1' then
          case sel(2 * i + 1 downto 2 * i) is
            when "00"   => word(i) <= lo(i);
            when "01"   => word(i) <= mid(i);
            when others => word(i) <= hi(i);
          end case;
        end if;
      end loop;

      wr_en <= strobe;
    end if;
  end process;

  -- 8 words: the read side takes a word per cycle of its 96 MHz clock, the
  -- write side brings at most that, so it holds two or three and never fills.
  sfifo : entity work.async_fifo
    generic map (WIDTH => LINES, ADDR_WIDTH => 3)
    port map (
      wr_clk => clk, wr_en => wr_en, wr_data => word, wr_full => open,
      rd_clk => rd_clk, rd_en => '1', rd_data => rd_word, rd_empty => rd_empty,
      rd_count => open
    );

  rd_valid <= not rd_empty;
  rd_d     <= rd_word(11 downto 0);
  rd_lval  <= rd_word(12);
  rd_fval  <= rd_word(13);

end architecture rtl;
