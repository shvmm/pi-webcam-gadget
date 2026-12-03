include $(sort $(wildcard $(BR2_EXTERNAL_PIWEBCAM_PATH)/package/*/*.mk))

# Build the device-tree overlays (imx708, dwc2, ...) from the same kernel tree,
# so overlays always match the kernel instead of the firmware repository's copy.
define PIWEBCAM_LINUX_BUILD_OVERLAYS
	$(LINUX_MAKE_ENV) $(MAKE) $(LINUX_MAKE_FLAGS) -C $(LINUX_DIR) dtbs
	rm -rf $(BINARIES_DIR)/overlays
	mkdir -p $(BINARIES_DIR)/overlays
	cp $(LINUX_DIR)/arch/arm64/boot/dts/overlays/*.dtbo $(BINARIES_DIR)/overlays/
	cp $(LINUX_DIR)/arch/arm64/boot/dts/overlays/overlay_map.dtb $(BINARIES_DIR)/overlays/ 2>/dev/null || true
endef
LINUX_POST_INSTALL_IMAGES_HOOKS += PIWEBCAM_LINUX_BUILD_OVERLAYS
