/* Read or switch the active composite mode without changing boot settings. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "interface/vmcs_host/vc_tvservice.h"

static int composite_active(const TV_DISPLAY_STATE_T *state)
{
    return state->state & (VC_SDTV_NTSC | VC_SDTV_PAL);
}

static void print_pixel_aspect(const SDTV_DISPLAY_STATE_T *display)
{
    unsigned int width = 4, height = 3;
    if (display->display_options.aspect == SDTV_ASPECT_14_9) {
        width = 14;
        height = 9;
    } else if (display->display_options.aspect == SDTV_ASPECT_16_9) {
        width = 16;
        height = 9;
    }
    /* The legacy composite framebuffer uses the 720-pixel raster even in progressive modes. */
    unsigned int lines = (display->mode & SDTV_MODE_FORMAT_MASK) == SDTV_MODE_PAL ? 576 : 480;
    printf("%u:%u\n", width * lines, height * 720);
}

static int control_tv(long requested, int pixel_aspect, int screen_format)
{
    TV_DISPLAY_STATE_T state;
    if (vc_tv_get_display_state(&state) != 0) {
        fputs("Could not read the firmware display state\n", stderr);
        return EXIT_FAILURE;
    }
    if (screen_format) {
        if (composite_active(&state)) {
            fputs("0 0 ", stdout);
            print_pixel_aspect(&state.display.sdtv);
        } else if (state.state & (VC_HDMI_HDMI | VC_HDMI_DVI)) {
            printf("%u %u 1:1\n", state.display.hdmi.width, state.display.hdmi.height);
        } else {
            return 2;
        }
        return EXIT_SUCCESS;
    }
    if (!composite_active(&state))
        return 2;
    if (pixel_aspect) {
        print_pixel_aspect(&state.display.sdtv);
        return EXIT_SUCCESS;
    }

    if (requested >= 0 && state.display.sdtv.mode != (SDTV_MODE_T)requested) {
        SDTV_OPTIONS_T options = state.display.sdtv.display_options;
        if (vc_tv_sdtv_power_on((SDTV_MODE_T)requested, &options) != 0) {
            fputs("Firmware rejected the composite mode\n", stderr);
            return EXIT_FAILURE;
        }
        /* Switching is asynchronous. Wait for firmware to report the new mode. */
        const struct timespec delay = { .tv_nsec = 50000000 };
        for (unsigned int attempt = 0; attempt < 30; ++attempt) {
            nanosleep(&delay, NULL);
            if (vc_tv_get_display_state(&state) == 0 && composite_active(&state) &&
                state.display.sdtv.mode == (SDTV_MODE_T)requested) {
                printf("%u\n", (unsigned int)state.display.sdtv.mode);
                return EXIT_SUCCESS;
            }
        }
        fputs("Firmware did not report the requested composite mode\n", stderr);
        return EXIT_FAILURE;
    }

    printf("%u\n", (unsigned int)state.display.sdtv.mode);
    return EXIT_SUCCESS;
}

int main(int argc, char *argv[])
{
    long requested = -1;
    int pixel_aspect = argc == 2 && strcmp(argv[1], "--pixel-aspect") == 0;
    int screen_format = argc == 2 && strcmp(argv[1], "--screen-format") == 0;
    if (argc > 1 && !pixel_aspect && !screen_format) {
        char *end;
        requested = strtol(argv[1], &end, 10);
        if (argc != 2 || end == argv[1] || *end ||
            (requested != 0 && requested != 1 && requested != 2 && requested != 3 &&
             requested != 16 && requested != 18)) {
            fputs("Usage: piwebcam-tv [0|1|2|3|16|18|--pixel-aspect|--screen-format]\n", stderr);
            return EXIT_FAILURE;
        }
    }

    VCHI_INSTANCE_T instance;
    VCHI_CONNECTION_T *connection = NULL;
    if (vcos_init() != VCOS_SUCCESS || vchi_initialise(&instance) != 0 ||
        vchi_connect(NULL, 0, instance) != 0) {
        fputs("Could not connect to Raspberry Pi firmware via VCHIQ\n", stderr);
        return EXIT_FAILURE;
    }
    vc_vchi_tv_init(instance, &connection, 1);
    int result = control_tv(requested, pixel_aspect, screen_format);
    vc_vchi_tv_stop();
    vchi_disconnect(instance);
    return result;
}
