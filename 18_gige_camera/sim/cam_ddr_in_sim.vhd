library ieee;
use ieee.std_logic_1164.all;

--------------------------------------------------------------------------------
-- Simulation version of hdl/cam_ddr_in.vhd (no vendor library needed).
--------------------------------------------------------------------------------
entity cam_ddr_in is
  port (
    clk    : in  std_logic;
    pad    : in  std_logic;
    q_rise : out std_logic;
    q_fall : out std_logic
  );
end entity cam_ddr_in;

architecture sim of cam_ddr_in is
  signal fall : std_logic := '0';
begin

  process (clk)
  begin
    if falling_edge(clk) then
      fall <= pad;
    end if;
    if rising_edge(clk) then
      q_rise <= pad;
      q_fall <= fall;
    end if;
  end process;

end architecture sim;
