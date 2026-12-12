# Boot script for OpenWrt on the Antminer S9, NAND "script" partition.
# Written by nand_install; distro boot sources it (bootcmd_nand) when no SD
# card boots. NAND layout (U-Boot, zynq-s9.dts and nand_install agree):
#   fpga   0x400000  bitstream, optional: system.bit (Vivado .bit), its gzip
#                    system.bit.gz, or a legacy U-Boot image (fpga.img of
#                    older installs); erased when there is none
#   kernel 0x680000  fit.itb (kernel + DTB)
#   rootfs           UBI, volume "rootfs" (UBIFS)
echo Booting OpenWrt from NAND (UBIFS root)
if env exists wdstop; then run wdstop; fi
if test -n "${ethaddr}" && test -z "${ethaddr_saved}"; then setenv ethaddr_saved 1; echo boot-nand.scr: first boot, saving MAC address ${ethaddr}; if saveenv; then echo boot-nand.scr: MAC address saved; else setenv ethaddr_saved; echo boot-nand.scr: saveenv failed, the MAC address changes at every boot; fi; fi
# Read the whole fpga partition (nand read skips bad blocks) and tell the
# format by its first bytes (itest reads little-endian words):
#   00 09 0f f0  Vivado .bit -> fpga loadb (takes the length from the header)
#   1f 8b        gzip        -> unzip, then fpga loadb
#   27 05 19 56  legacy image (fpga.img) -> fpga loadmk
#   anything else (ff ff ff ff when erased): no bitstream, boot goes on
if nand read 0x4000000 0x400000 0x280000; then if itest.l *0x4000000 == 0xf00f0900; then fpga loadb 0 0x4000000 0x280000 || echo boot-nand.scr: loading the bitstream failed; elif itest.w *0x4000000 == 0x8b1f; then unzip 0x4000000 0x2000000 && fpga loadb 0 0x2000000 ${filesize} || echo boot-nand.scr: loading the bitstream failed; elif itest.l *0x4000000 == 0x56190527; then fpga loadmk 0 0x4000000 || echo boot-nand.scr: loading the bitstream failed; else echo boot-nand.scr: no bitstream in fpga, the PL stays unconfigured; fi; else echo boot-nand.scr: reading the fpga partition failed; fi
# uio_pdrv_genirq binds the "generic-uio" nodes of the PL (/dev/uio*)
setenv bootargs console=ttyPS0,115200 earlycon ubi.mtd=rootfs root=ubi0:rootfs rootfstype=ubifs rw rootwait uio_pdrv_genirq.of_id=generic-uio ${bootargs_extra}
if nboot 0x6000000 0 0x680000; then bootm 0x6000000; fi
echo boot-nand.scr: loading or booting the kernel failed
