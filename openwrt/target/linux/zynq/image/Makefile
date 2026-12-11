# SPDX-License-Identifier: GPL-2.0-only
#
# Copyright (C) 2015 OpenWrt.org

include $(TOPDIR)/rules.mk
include $(INCLUDE_DIR)/image.mk

FAT32_BLOCK_SIZE=1024
FAT32_BLOCKS=$(shell echo $$(($(CONFIG_TARGET_KERNEL_PARTSIZE)*1024*1024/$(FAT32_BLOCK_SIZE))))

define Build/zynq-sdcard
	rm -f $@.boot
	mkfs.fat $@.boot -C $(FAT32_BLOCKS)
	mcopy -i $@.boot $(STAGING_DIR_IMAGE)/$(DEVICE_NAME)-boot.bin ::boot.bin
	mcopy -i $@.boot $(STAGING_DIR_IMAGE)/$(DEVICE_NAME)-u-boot.img ::u-boot.img
	mcopy -i $@.boot $(STAGING_DIR_IMAGE)/$(DEVICE_NAME)-uboot.bin ::uboot.bin
	mcopy -i $@.boot $(STAGING_DIR_IMAGE)/$(DEVICE_NAME)-uEnv.txt ::uEnv.txt
	mcopy -i $@.boot $(STAGING_DIR_IMAGE)/$(DEVICE_NAME)-system.bit.gz ::system.bit.gz
	mcopy -i $@.boot $(STAGING_DIR_IMAGE)/$(DEVICE_NAME)-uboot_env.bin ::uboot_env.bin
	mcopy -i $@.boot $(IMAGE_KERNEL) ::fit.itb
	./gen_zynq_sdcard_img.sh $@ \
		$@.boot \
		$(IMAGE_ROOTFS) \
		$(CONFIG_TARGET_KERNEL_PARTSIZE) \
		$(CONFIG_TARGET_ROOTFS_PARTSIZE)
	rm -f $@.boot
endef

# Antminer S9: SPL BOOT.BIN + u-boot.img (mainline U-Boot with the board
# patches of alpine_linux_manual); distro boot runs boot.scr from the FAT
# partition. boot-nand.scr and fpga.img are for nand_install (NAND boot).
define Build/antminer-s9-sdcard
	rm -rf $@.files $@.boot
	mkdir -p $@.files
	mkimage -A arm -O linux -T script -C none -n boot \
		-d antminer_s9-boot.cmd $@.files/boot.scr
	mkimage -A arm -O linux -T script -C none -n boot-nand \
		-d antminer_s9-boot-nand.cmd $@.files/boot-nand.scr
	# The bitstream is optional: without $(DEVICE_NAME)-system.bit.gz the card
	# gets no system.bit/fpga.img and the PL stays unconfigured (as in alpine).
	# U-Boot of the S9 has no unzip: the bitstream goes on the card unpacked.
	# fpga.img (NAND, fpga loadmk) wraps the raw .bin data, not the .bit file.
	if [ -f $(STAGING_DIR_IMAGE)/$(DEVICE_NAME)-system.bit.gz ]; then \
		gzip -dc $(STAGING_DIR_IMAGE)/$(DEVICE_NAME)-system.bit.gz > $@.files/system.bit && \
		./bit2bin.py $@.files/system.bit $@.files/system.bin && \
		mkimage -A arm -T firmware -C none -n bitstream \
			-d $@.files/system.bin $@.files/fpga.img; \
	fi
	mkfs.fat $@.boot -C $(FAT32_BLOCKS)
	mcopy -i $@.boot $(STAGING_DIR_IMAGE)/$(DEVICE_NAME)-BOOT.BIN ::BOOT.BIN
	mcopy -i $@.boot $(STAGING_DIR_IMAGE)/$(DEVICE_NAME)-u-boot.img ::u-boot.img
	mcopy -i $@.boot $(IMAGE_KERNEL) ::fit.itb
	mcopy -i $@.boot $@.files/boot.scr ::boot.scr
	mcopy -i $@.boot $@.files/boot-nand.scr ::boot-nand.scr
	[ ! -f $@.files/system.bit ] || mcopy -i $@.boot $@.files/system.bit ::system.bit
	[ ! -f $@.files/fpga.img ] || mcopy -i $@.boot $@.files/fpga.img ::fpga.img
	./gen_zynq_sdcard_img.sh $@ \
		$@.boot \
		$(IMAGE_ROOTFS) \
		$(CONFIG_TARGET_KERNEL_PARTSIZE) \
		$(CONFIG_TARGET_ROOTFS_PARTSIZE)
	rm -rf $@.files $@.boot
endef

#################################################
# Default and templates
#################################################

define Device/Default
	PROFILES := Default
	DTS_DIR := $(DTS_DIR)/xilinx
	DEVICE_DTS := $(lastword $(subst _, ,$(1)))
	KERNEL_DEPENDS = $$(wildcard $(DTS_DIR)/$$(DEVICE_DTS).dts)
	KERNEL_LOADADDR := 0x8000
	IMAGES := sdcard.img.gz
	IMAGE/sdcard.img.gz := zynq-sdcard | gzip
endef

define Device/FitImageGzip
	KERNEL_SUFFIX := -fit-uImage.itb
	KERNEL = kernel-bin | gzip | fit gzip $$(DTS_DIR)/$$(DEVICE_DTS).dtb
	KERNEL_NAME := Image
endef

#################################################
# Devices
#################################################

define Device/avnet_zynq-zed
	$(call Device/FitImageGzip)
	DEVICE_VENDOR := Avnet
	DEVICE_MODEL := ZedBoard
endef
TARGET_DEVICES += avnet_zynq-zed

define Device/digilent_zynq-zybo
	$(call Device/FitImageGzip)
	DEVICE_VENDOR := Digilent
	DEVICE_MODEL := Zybo
endef
TARGET_DEVICES += digilent_zynq-zybo

define Device/digilent_zynq-zybo-z7
	$(call Device/FitImageGzip)
	DEVICE_VENDOR := Digilent
	DEVICE_MODEL := Zybo Z7
endef
TARGET_DEVICES += digilent_zynq-zybo-z7

define Device/xlnx_zynq-zc702
	$(call Device/FitImageGzip)
	DEVICE_VENDOR := Xilinx
	DEVICE_MODEL := ZC702
	DEVICE_PACKAGES:=kmod-can kmod-can-xilinx-can
endef
TARGET_DEVICES += xlnx_zynq-zc702

# Antminer S9: self-decompressing zImage in the FIT, loaded at 32 MiB.
# Device/FitImageGzip (gzip Image at 0x8000) is not used here: with it the
# kernel drops all of RAM ("OF: fdt: Ignoring memory block 0x0 - 0x20000000").
# zImage relocates itself and works out PHYS_OFFSET on its own.
define Device/Antminer_s9
  KERNEL_SUFFIX := -fit-zImage.itb
  KERNEL = kernel-bin | fit none $$(DTS_DIR)/$$(DEVICE_DTS).dtb
  KERNEL_NAME := zImage
  KERNEL_LOADADDR := 0x2000000
  DEVICE_VENDOR := Antminer
  DEVICE_MODEL := S9 (C45)
  DEVICE_DTS := zynq-s9
  DEVICE_PACKAGES := nand-utils ubi-utils kmod-fs-vfat
  IMAGE/sdcard.img.gz := antminer-s9-sdcard | gzip
endef
TARGET_DEVICES += Antminer_s9

$(eval $(call BuildImage))