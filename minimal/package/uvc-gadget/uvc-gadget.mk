################################################################################
#
# uvc-gadget
#
################################################################################

UVC_GADGET_VERSION = 84c10c5ec828c70fabb40fd24f6699fe5c1037f1
UVC_GADGET_SITE = https://gitlab.freedesktop.org/camera/uvc-gadget.git
UVC_GADGET_SITE_METHOD = git
UVC_GADGET_LICENSE = LGPL-2.1+
UVC_GADGET_DEPENDENCIES = host-pkgconf libcamera jpeg
UVC_GADGET_INSTALL_STAGING = NO
# Upstream builds with -Werror; Buildroot's fortify flags add harmless
# "unused return value" warnings, so don't turn warnings into errors.
UVC_GADGET_CONF_OPTS = -Dwerror=false

$(eval $(meson-package))
