################################################################################
#
# piwebcam-tv
#
################################################################################

PIWEBCAM_TV_VERSION = a54a0dbb2b8dcf9bafdddfc9a9374fb51d97e976
PIWEBCAM_TV_SITE = $(call github,raspberrypi,userland,$(PIWEBCAM_TV_VERSION))
PIWEBCAM_TV_LICENSE = BSD-3-Clause
PIWEBCAM_TV_LICENSE_FILES = LICENCE
PIWEBCAM_TV_SUPPORTS_IN_SOURCE_BUILD = NO
PIWEBCAM_TV_CONF_OPTS = -DARM64=ON -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DCMAKE_C_STANDARD=11
PIWEBCAM_TV_BUILD_OPTS = --target piwebcam-tv piwebcam-screen

define PIWEBCAM_TV_ADD_CONTROL
	printf '\nadd_subdirectory("%s" piwebcam-tv)\n' '$(PIWEBCAM_TV_PKGDIR)' >> $(@D)/CMakeLists.txt
endef
PIWEBCAM_TV_POST_PATCH_HOOKS += PIWEBCAM_TV_ADD_CONTROL

define PIWEBCAM_TV_INSTALL_TARGET_CMDS
	$(INSTALL) -D -m 0755 $(@D)/build/bin/piwebcam-tv $(TARGET_DIR)/usr/sbin/piwebcam-tv
	$(INSTALL) -D -m 0755 $(@D)/build/bin/piwebcam-screen $(TARGET_DIR)/usr/sbin/piwebcam-screen
	$(INSTALL) -D -m 0755 $(@D)/build/lib/libvcos.so $(TARGET_DIR)/usr/lib/libvcos.so
	$(INSTALL) -D -m 0755 $(@D)/build/lib/libvchiq_arm.so $(TARGET_DIR)/usr/lib/libvchiq_arm.so
	$(INSTALL) -D -m 0755 $(@D)/build/lib/libvchostif.so $(TARGET_DIR)/usr/lib/libvchostif.so
endef

$(eval $(cmake-package))
