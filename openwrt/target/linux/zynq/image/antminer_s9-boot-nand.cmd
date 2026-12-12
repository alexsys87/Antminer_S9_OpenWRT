# Boot script for OpenWrt on the Antminer S9, NAND "script" partition.
# Written by nand_install; distro boot sources it (bootcmd_nand) when no SD
# card boots. NAND layout (U-Boot, zynq-s9.dts and nand_install agree):
#   fpga   0x400000  bitstream as a legacy U-Boot image (fpga.img), optional
#   kernel 0x680000  fit.itb (kernel + DTB)
#   rootfs           UBI, volume "rootfs" (UBIFS)
echo Booting OpenWrt from NAND (UBIFS root)
if env exists wdstop; then run wdstop; fi
if test -n "${ethaddr}" && test -z "${ethaddr_saved}"; then setenv ethaddr_saved 1; echo boot-nand.scr: first boot, saving MAC address ${ethaddr}; if saveenv; then echo boot-nand.scr: MAC address saved; else setenv ethaddr_saved; echo boot-nand.scr: saveenv failed, the MAC address changes at every boot; fi; fi
# fpga.img is a legacy U-Boot image of the raw bitstream (.bin: system.bit
# without its header); fpga loadmk takes data and size from the image header.
# An erased partition fails nboot (bad magic): no bitstream, boot goes on.
if nboot 0x2000000 0 0x400000; then fpga loadmk 0 0x2000000 || echo boot-nand.scr: loading the bitstream failed; else echo boot-nand.scr: no bitstream in fpga, the PL stays unconfigured; fi
# uio_pdrv_genirq binds the "generic-uio" nodes of the PL (/dev/uio*)
setenv bootargs console=ttyPS0,115200 earlycon ubi.mtd=rootfs root=ubi0:rootfs rootfstype=ubifs rw rootwait uio_pdrv_genirq.of_id=generic-uio ${bootargs_extra}
if nboot 0x6000000 0 0x680000; then bootm 0x6000000; fi
echo boot-nand.scr: loading or booting the kernel failed
