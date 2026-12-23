# Nios II interrupt application Makefile.
# The BSP must be generated and built before this Makefile is invoked.
# See ../../../quartus/Makefile which handles the full build pipeline.

BSP_DIR  := ../bsp
ELF      := nios2_interrupts.elf
SRCS     := main.c

CC       := nios2-elf-gcc
CFLAGS   := -DALT_SINGLE_THREADED=1 -DNIOS2 \
             -I$(BSP_DIR) \
             -I$(BSP_DIR)/HAL/inc \
             -I$(BSP_DIR)/drivers/inc \
             -Os -g -Wall -Wextra \
             -mno-hw-div -mno-hw-mul

# -msys-crt0 is the start code of the HAL. Without it, gcc links its own, which
# neither copies the initial values of variables nor switches interrupts on.
LDFLAGS  := -T$(BSP_DIR)/linker.x \
             -L$(BSP_DIR) \
             -msys-crt0=$(BSP_DIR)/obj/HAL/src/crt0.o -msys-lib=hal_bsp \
             -Wl,--gc-sections

.PHONY: all clean

all: $(ELF)

$(ELF): $(SRCS) $(BSP_DIR)/linker.x Makefile
	$(CC) $(CFLAGS) $(SRCS) -o $@ $(LDFLAGS)
	nios2-elf-size $@

clean:
	rm -f $(ELF)
