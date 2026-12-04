/* Display rpicam-vid's packed widescreen YUV420 frames on the legacy framebuffer. */
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/kd.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

static volatile sig_atomic_t stopping;

struct video_frame {
    unsigned int width;
    unsigned int height;
    size_t luma_size;
    uint8_t *pixels;
};

struct picture {
    unsigned int left;
    unsigned int top;
    unsigned int width;
    unsigned int height;
};

static void stop(int signal_number)
{
    (void)signal_number;
    stopping = 1;
}

static bool read_frame(struct video_frame *frame)
{
    size_t size = frame->luma_size * 3 / 2;
    size_t offset = 0;
    while (!stopping && offset < size) {
        ssize_t count = read(STDIN_FILENO, frame->pixels + offset, size - offset);
        if (count > 0)
            offset += (size_t)count;
        else if (count < 0 && errno == EINTR)
            continue;
        else
            break;
    }
    return !stopping && offset == size;
}

static unsigned int clamp(int value)
{
    if (value < 0)
        return 0;
    if (value > 255)
        return 255;
    return (unsigned int)value;
}

static uint32_t component(unsigned int value, struct fb_bitfield field)
{
    return ((value * ((1u << field.length) - 1) + 127) / 255) << field.offset;
}

static bool valid_channel(struct fb_bitfield field, unsigned int depth)
{
    return field.length <= 8 && field.offset < depth && field.length <= depth - field.offset &&
           !field.msb_right;
}

static bool supported(struct fb_fix_screeninfo fixed, struct fb_var_screeninfo info)
{
    unsigned int depth = info.bits_per_pixel;
    if (fixed.type != FB_TYPE_PACKED_PIXELS || fixed.visual != FB_VISUAL_TRUECOLOR ||
        (depth != 16 && depth != 24 && depth != 32) || !info.xres || !info.yres)
        return false;
    if (!info.red.length || !info.green.length || !info.blue.length ||
        !valid_channel(info.red, depth) || !valid_channel(info.green, depth) ||
        !valid_channel(info.blue, depth) || (info.transp.length && !valid_channel(info.transp, depth)))
        return false;

    uint64_t row_end = ((uint64_t)info.xoffset + info.xres) * (depth / 8);
    uint64_t last_row = (uint64_t)info.yoffset + info.yres - 1;
    return row_end <= fixed.line_length && last_row < fixed.smem_len / fixed.line_length &&
           last_row * fixed.line_length + row_end <= fixed.smem_len;
}

static inline void store_pixel(uint8_t *dest, unsigned int bytes, uint32_t pixel)
{
    if (bytes == 4) {
        memcpy(dest, &pixel, sizeof(pixel));
    } else {
        dest[0] = pixel & 0xff;
        dest[1] = (pixel >> 8) & 0xff;
        if (bytes == 3)
            dest[2] = (pixel >> 16) & 0xff;
    }
}

static void clear_display(uint8_t *pixels, struct fb_fix_screeninfo fixed,
                          struct fb_var_screeninfo info, uint32_t black)
{
    unsigned int bytes = info.bits_per_pixel / 8;
    pixels += (size_t)info.yoffset * fixed.line_length + (size_t)info.xoffset * bytes;
    for (unsigned int y = 0; y < info.yres; ++y)
        for (unsigned int x = 0; x < info.xres; ++x)
            store_pixel(pixels + (size_t)y * fixed.line_length + (size_t)x * bytes, bytes, black);
}

static struct picture fit_picture(unsigned int width, unsigned int height,
                                  unsigned int pixel_width, unsigned int pixel_height)
{
    uint64_t ratio_width = 16 * pixel_height;
    uint64_t ratio_height = 9 * pixel_width;
    struct picture picture = { .width = width, .height = height };
    if (width * ratio_height <= height * ratio_width)
        picture.height = (width * ratio_height + ratio_width / 2) / ratio_width;
    else
        picture.width = (height * ratio_width + ratio_height / 2) / ratio_height;
    if (!picture.width)
        picture.width = 1;
    if (!picture.height)
        picture.height = 1;
    picture.left = (width - picture.width) / 2;
    picture.top = (height - picture.height) / 2;
    return picture;
}

static void draw(uint8_t *pixels, struct fb_fix_screeninfo fixed, struct fb_var_screeninfo info,
                 struct picture picture, const struct video_frame *frame, const unsigned int *columns,
                 const uint32_t colors[3][256], uint32_t alpha)
{
    unsigned int bytes = info.bits_per_pixel / 8;
    for (unsigned int y = 0; y < picture.height; ++y) {
        unsigned int source_y = (uint64_t)y * frame->height / picture.height;
        const uint8_t *luma = frame->pixels + source_y * frame->width;
        const uint8_t *u = frame->pixels + frame->luma_size + (source_y / 2) * (frame->width / 2);
        const uint8_t *v = u + frame->luma_size / 4;
        uint8_t *dest = pixels + (size_t)(picture.top + y + info.yoffset) * fixed.line_length +
                        (size_t)(picture.left + info.xoffset) * bytes;
        for (unsigned int x = 0; x < picture.width; ++x, dest += bytes) {
            unsigned int source_x = columns[x];
            int luma_value = luma[source_x];
            int cb = u[source_x / 2] - 128;
            int cr = v[source_x / 2] - 128;
            /* rpicam-vid uses full-range sYCC for its YUV420 output. */
            unsigned int r = clamp(luma_value + ((359 * cr + 128) >> 8));
            unsigned int g = clamp(luma_value - ((88 * cb + 183 * cr + 128) >> 8));
            unsigned int b = clamp(luma_value + ((454 * cb + 128) >> 8));
            store_pixel(dest, bytes, colors[0][r] | colors[1][g] | colors[2][b] | alpha);
        }
    }
}

int main(int argc, char *argv[])
{
    unsigned int pixel_width = 1, pixel_height = 1;
    struct video_frame frame = { .width = 640, .height = 360 };
    char extra;
    if (argc > 3 ||
        (argc >= 2 && (sscanf(argv[1], "%4u:%4u%c", &pixel_width, &pixel_height, &extra) != 2 ||
                       !pixel_width || !pixel_height || pixel_width > 9999 || pixel_height > 9999)) ||
        (argc == 3 && sscanf(argv[2], "%4ux%4u%c", &frame.width, &frame.height, &extra) != 2) ||
        !((frame.width == 640 && frame.height == 360) ||
          (frame.width == 1920 && frame.height == 1080))) {
        fputs("Usage: piwebcam-screen [pixel-width:pixel-height [640x360|1920x1080]]\n", stderr);
        return EXIT_FAILURE;
    }
    frame.luma_size = (size_t)frame.width * frame.height;
    frame.pixels = malloc(frame.luma_size * 3 / 2);
    if (!frame.pixels) {
        perror("allocate camera frame");
        return EXIT_FAILURE;
    }
    struct sigaction action = { .sa_handler = stop };
    sigemptyset(&action.sa_mask);
    sigaction(SIGINT, &action, NULL);
    sigaction(SIGTERM, &action, NULL);
    sigaction(SIGPIPE, &action, NULL);

    struct fb_fix_screeninfo fixed;
    struct fb_var_screeninfo info;
    int fb = open("/dev/fb0", O_RDWR | O_CLOEXEC);
    if (fb < 0 || ioctl(fb, FBIOGET_FSCREENINFO, &fixed) < 0 ||
        ioctl(fb, FBIOGET_VSCREENINFO, &info) < 0) {
        perror("open display framebuffer");
        return EXIT_FAILURE;
    }
    if (!supported(fixed, info)) {
        fputs("Unsupported display framebuffer format\n", stderr);
        return EXIT_FAILURE;
    }
    uint8_t *pixels = mmap(NULL, fixed.smem_len, PROT_READ | PROT_WRITE, MAP_SHARED, fb, 0);
    if (pixels == MAP_FAILED) {
        perror("map display framebuffer");
        return EXIT_FAILURE;
    }

    struct picture picture = fit_picture(info.xres, info.yres, pixel_width, pixel_height);
    unsigned int *columns = malloc((size_t)picture.width * sizeof(*columns));
    if (!columns) {
        perror("allocate framebuffer column map");
        return EXIT_FAILURE;
    }
    for (unsigned int x = 0; x < picture.width; ++x)
        columns[x] = (uint64_t)x * frame.width / picture.width;
    uint32_t colors[3][256];
    for (unsigned int i = 0; i < 256; ++i) {
        colors[0][i] = component(i, info.red);
        colors[1][i] = component(i, info.green);
        colors[2][i] = component(i, info.blue);
    }
    uint32_t alpha = info.transp.length ? component(255, info.transp) : 0;

    /* Leave the console visible until a complete camera frame is available. */
    if (!read_frame(&frame)) {
        fputs("No complete camera frame received\n", stderr);
        return EXIT_FAILURE;
    }
    int console = open("/dev/tty0", O_RDWR | O_CLOEXEC);
    int console_mode;
    if (console < 0 || ioctl(console, KDGETMODE, &console_mode) < 0 ||
        ioctl(console, KDSETMODE, KD_GRAPHICS) < 0) {
        perror("switch console to graphics mode");
        return EXIT_FAILURE;
    }
    ioctl(fb, FBIOBLANK, FB_BLANK_UNBLANK);
    clear_display(pixels, fixed, info, alpha);
    draw(pixels, fixed, info, picture, &frame, columns, colors, alpha);
    if (write(STDOUT_FILENO, "ready\n", 6) < 0)
        stopping = 1;
    while (read_frame(&frame))
        draw(pixels, fixed, info, picture, &frame, columns, colors, alpha);

    if (ioctl(console, KDSETMODE, console_mode) < 0)
        perror("restore console mode");
    close(console);
    free(frame.pixels);
    free(columns);
    munmap(pixels, fixed.smem_len);
    close(fb);
    return EXIT_SUCCESS;
}
