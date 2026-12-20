library ieee;
use ieee.std_logic_1164.all;

library altera_mf;
use altera_mf.altera_mf_components.all;

--------------------------------------------------------------------------------
-- cam_ddr_in — one input pin sampled on both edges of `clk`, in the two
-- input registers of its I/O cell (the same delay from the pin for both).
--
-- After a rising edge of `clk`:
--   q_fall  the pin at the falling edge half a period before that edge
--   q_rise  the pin at that edge
--
-- This is the synthesis version (Altera's ALTDDIO_IN). Simulations use
-- sim/cam_ddr_in_sim.vhd, which behaves the same.
--------------------------------------------------------------------------------
entity cam_ddr_in is
  port (
    clk    : in  std_logic;
    pad    : in  std_logic;
    q_rise : out std_logic;
    q_fall : out std_logic
  );
end entity cam_ddr_in;

architecture rtl of cam_ddr_in is
  signal din, h, l : std_logic_vector(0 downto 0);
begin

  din(0) <= pad;

  ddio : altddio_in
    generic map (
      intended_device_family => "Cyclone V",
      invert_input_clocks    => "OFF",
      lpm_hint               => "UNUSED",
      lpm_type               => "altddio_in",
      power_up_high          => "OFF",
      width                  => 1
    )
    port map (
      datain    => din,
      inclock   => clk,
      dataout_h => h,
      dataout_l => l
    );

  q_rise <= h(0);
  q_fall <= l(0);

end architecture rtl;
