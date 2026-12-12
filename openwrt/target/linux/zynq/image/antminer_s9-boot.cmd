# Boot script for OpenWrt on the Antminer S9, SD card.
# U-Boot (SPL BOOT.BIN + u-boot.img from alpine_linux_manual) runs it through
# distro boot. Memory map: 0x2000000 bitstream, 0x3000000 this script,
# 0x4000000 compressed bitstream, 0x6000000 fit.itb (kernel + DTB).
echo Booting OpenWrt from the SD card
# devtype/devnum/distro_bootpart are set by the distro boot scan only
if test -z "${devtype}"; then setenv devtype mmc; setenv devnum 0; setenv distro_bootpart 1; fi
# U-Boot starts the watchdog and does not feed it
if env exists wdstop; then run wdstop; fi
# The S9 has no stored MAC: keep the random one U-Boot picked on first boot
if test -n "${ethaddr}" && test -z "${ethaddr_saved}"; then setenv ethaddr_saved 1; echo boot.scr: first boot, saving MAC address ${ethaddr}; if saveenv; then echo boot.scr: MAC address saved; else setenv ethaddr_saved; echo boot.scr: saveenv failed, the MAC address changes at every boot; fi; fi
# Bitstream, optional: system.bit as Vivado writes it, or system.bit.gz
# (gzip of it; U-Boot unpacks it with unzip). fpga loadb reads the .bit header.
setenv bitpart ${devtype} ${devnum}:${distro_bootpart}
if test -e ${bitpart} system.bit; then echo boot.scr: loading the bitstream system.bit; if load ${bitpart} 0x2000000 system.bit && fpga loadb 0 0x2000000 ${filesize}; then echo boot.scr: system.bit loaded into the PL; else echo boot.scr: loading system.bit failed, booting without it; fi; elif test -e ${bitpart} system.bit.gz; then echo boot.scr: loading the bitstream system.bit.gz; if load ${bitpart} 0x4000000 system.bit.gz && unzip 0x4000000 0x2000000 && fpga loadb 0 0x2000000 ${filesize}; then echo boot.scr: system.bit.gz loaded into the PL; else echo boot.scr: loading system.bit.gz failed, booting without it; fi; fi
setenv bitpart
# uio_pdrv_genirq binds the "generic-uio" nodes of the PL (/dev/uio*)
setenv bootargs console=ttyPS0,115200 earlycon root=/dev/mmcblk0p2 rootwait uio_pdrv_genirq.of_id=generic-uio ${bootargs_extra}
if load ${devtype} ${devnum}:${distro_bootpart} 0x6000000 fit.itb; then bootm 0x6000000; fi
echo boot.scr: loading or booting the kernel failed
