library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.cam_pkg.all;

--------------------------------------------------------------------------------
-- isp_pack — packs the image bytes into 64-bit words for async_fifo and adds
-- the frame's trailer and statistics (word format: cam_pkg).
--
-- A pixel brings one byte (in_bytes[7:0]) or, with `in_three`, three
-- (R in [7:0], G in [15:8], B in [23:16]: the byte order of RGB8). A line
-- whose bytes do not fill its last word is padded with zeros.
--
-- A pixel word that finds the FIFO full is dropped, and the trailer says so.
-- The trailer and the fill words wait for room instead. The trailer goes out
-- once `frame_done` has come and the pipeline before this block has been
-- quiet (`busy` low, no pixels) for 64 cycles; `stats_latch` pulses just
-- before, for isp_stats.
--------------------------------------------------------------------------------
entity isp_pack is
  port (
    clk        : in  std_logic;

    in_valid   : in  std_logic;
    in_sof     : in  std_logic;
    in_eol     : in  std_logic;
    in_three   : in  std_logic;
    in_bytes   : in  std_logic_vector(23 downto 0);

    frame_done : in  std_logic;
    busy       : in  std_logic;
    st_lines       : in  std_logic_vector(11 downto 0);
    st_last_px     : in  std_logic_vector(11 downto 0);
    st_line_period : in  std_logic_vector(15 downto 0);
    st_irregular   : in  std_logic;
    st_bits        : in  std_logic_vector(95 downto 0);
    st_pixclk      : in  std_logic_vector(1 downto 0);
    stats          : in  stat_array_t;       -- words 2..7
    stats_latch    : out std_logic;

    wr_en      : out std_logic;
    wr_data    : out std_logic_vector(CAP_WORD_WIDTH - 1 downto 0);
    wr_full    : in  std_logic
  );
end entity isp_pack;

architecture rtl of isp_pack is

  -- Bytes waiting for a full word: at most 7, plus the 3 of a pixel
  signal acc      : std_logic_vector(79 downto 0) := (others => '0');
  signal n        : unsigned(3 downto 0) := (others => '0');
  signal sof_pend : std_logic := '0';
  signal flush    : std_logic := '0';

  signal e_valid  : std_logic := '0';
  signal e_word   : std_logic_vector(CAP_WORD_WIDTH - 1 downto 0) := (others => '0');

  signal o_valid  : std_logic := '0';
  signal o_ctrl   : std_logic := '0';
  signal o_word   : std_logic_vector(CAP_WORD_WIDTH - 1 downto 0) := (others => '0');

  signal overflow     : std_logic := '0';
  signal done_pend    : std_logic := '0';
  signal trailer_pend : std_logic := '0';
  signal idle         : unsigned(6 downto 0) := (others => '0');
  signal fill_left    : unsigned(4 downto 0) := (others => '0');
  signal fill_idx     : unsigned(3 downto 0) := (others => '0');
  signal latch        : std_logic := '0';

begin

  stats_latch <= latch;

  wr_en   <= o_valid;
  wr_data <= o_word;

  process (clk)
    variable a        : std_logic_vector(79 downto 0);
    variable cnt      : unsigned(3 downto 0);
    variable sp       : std_logic;
    variable emit     : boolean;
    variable accepted : boolean;
    variable ovf      : std_logic;
    variable or_all, and_all : std_logic_vector(11 downto 0);
    variable fill     : std_logic_vector(63 downto 0);
  begin
    if rising_edge(clk) then
      -- ── Bytes to words ──────────────────────────────────────────────
      a    := acc;
      cnt  := n;
      sp   := sof_pend;
      emit := false;
      if in_valid = '1' then
        if in_sof = '1' then
          a   := (others => '0');
          cnt := (others => '0');
          sp  := '1';
        end if;
        for pos in 0 to 9 loop
          if pos = to_integer(cnt) then
            a(8 * pos + 7 downto 8 * pos) := in_bytes(7 downto 0);
          end if;
          if in_three = '1' and pos = to_integer(cnt) + 1 then
            a(8 * pos + 7 downto 8 * pos) := in_bytes(15 downto 8);
          end if;
          if in_three = '1' and pos = to_integer(cnt) + 2 then
            a(8 * pos + 7 downto 8 * pos) := in_bytes(23 downto 16);
          end if;
        end loop;
        if in_three = '1' then
          cnt := cnt + 3;
        else
          cnt := cnt + 1;
        end if;
        if cnt >= 8 then
          emit := true;
          cnt  := cnt - 8;
        end if;
        flush <= '0';
        if in_eol = '1' and cnt /= 0 then
          flush <= '1';
        end if;
      elsif flush = '1' then
        emit  := true;
        cnt   := (others => '0');
        flush <= '0';
      end if;

      e_valid <= '0';
      if emit then
        e_valid <= '1';
        if sp = '1' then
          e_word <= TAG_SOF & "00" & a(63 downto 0);
        else
          e_word <= TAG_PIXELS & "00" & a(63 downto 0);
        end if;
        sp := '0';
        a  := x"0000000000000000" & a(79 downto 64);   -- up to 2 bytes remain
      end if;
      acc      <= a;
      n        <= cnt;
      sof_pend <= sp;

      -- ── End of frame ────────────────────────────────────────────────
      latch <= '0';
      if frame_done = '1' then
        done_pend <= '1';
      end if;
      if busy = '1' or in_valid = '1' or e_valid = '1' or done_pend = '0' then
        idle <= (others => '0');
      elsif idle = 63 then
        idle         <= (others => '0');
        done_pend    <= '0';
        trailer_pend <= '1';
        latch        <= '1';
      else
        idle <= idle + 1;
      end if;

      -- ── FIFO write register ─────────────────────────────────────────
      accepted := o_valid = '1' and wr_full = '0';
      ovf      := overflow;
      if o_valid = '1' and wr_full = '1' and o_ctrl = '0' then
        ovf := '1';                          -- this pixel word is lost
      end if;

      if o_valid = '1' and o_ctrl = '1' and not accepted then
        if e_valid = '1' then
          ovf := '1';                        -- no room behind a waiting trailer
        end if;
      elsif e_valid = '1' then
        o_valid <= '1';
        o_ctrl  <= '0';
        o_word  <= e_word;
      elsif trailer_pend = '1' and latch = '0' then
        or_all  := st_bits(11 downto 0) or st_bits(35 downto 24) or
                   st_bits(59 downto 48) or st_bits(83 downto 72);
        and_all := st_bits(23 downto 12) and st_bits(47 downto 36) and
                   st_bits(71 downto 60) and st_bits(95 downto 84);
        o_valid <= '1';
        o_ctrl  <= '1';
        o_word  <= TAG_TRAILER & st_irregular & ovf & and_all & or_all &
                   st_line_period & st_last_px & st_lines;
        ovf          := '0';
        trailer_pend <= '0';
        fill_left    <= to_unsigned(FILL_WORDS, 5);
        fill_idx     <= (others => '0');
      elsif fill_left /= 0 then
        fill := (others => '0');
        case to_integer(fill_idx) is
          when 0      => fill(49 downto 0) := st_pixclk & st_bits(47 downto 0);
          when 1      => fill(47 downto 0) := st_bits(95 downto 48);
          when 2 to 7 => fill := stats(to_integer(fill_idx));
          when others => null;
        end case;
        o_valid   <= '1';
        o_ctrl    <= '1';
        o_word    <= TAG_FILL & "00" & fill;
        fill_left <= fill_left - 1;
        fill_idx  <= fill_idx + 1;
      else
        o_valid <= '0';
      end if;
      overflow <= ovf;
    end if;
  end process;

end architecture rtl;
