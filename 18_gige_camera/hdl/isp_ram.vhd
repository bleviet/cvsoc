library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

--------------------------------------------------------------------------------
-- isp_ram — simple dual-port RAM with a registered read (block RAM).
--
-- The write and read ports may use different clocks. Reading an address in
-- the cycle it is written returns the old or the new data: the ISP never
-- does that.
--------------------------------------------------------------------------------
entity isp_ram is
  generic (
    WIDTH      : positive := 13;
    ADDR_WIDTH : positive := 12
  );
  port (
    wr_clk  : in  std_logic;
    wr_en   : in  std_logic;
    wr_addr : in  unsigned(ADDR_WIDTH - 1 downto 0);
    wr_data : in  std_logic_vector(WIDTH - 1 downto 0);
    rd_clk  : in  std_logic;
    rd_addr : in  unsigned(ADDR_WIDTH - 1 downto 0);
    rd_data : out std_logic_vector(WIDTH - 1 downto 0)
  );
end entity isp_ram;

architecture rtl of isp_ram is

  type ram_t is array (0 to 2**ADDR_WIDTH - 1) of std_logic_vector(WIDTH - 1 downto 0);
  signal ram : ram_t := (others => (others => '0'));

  attribute ramstyle : string;
  attribute ramstyle of ram : signal is "no_rw_check";

begin

  process (wr_clk)
  begin
    if rising_edge(wr_clk) then
      if wr_en = '1' then
        ram(to_integer(wr_addr)) <= wr_data;
      end if;
    end if;
  end process;

  process (rd_clk)
  begin
    if rising_edge(rd_clk) then
      rd_data <= ram(to_integer(rd_addr));
    end if;
  end process;

end architecture rtl;
