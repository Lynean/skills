// Library: oled_display.c — SSD1306 128x64 I2C OLED Driver & Renderer

#include "oled_display.h"
#include <string.h>

#ifdef ESP_PLATFORM
#include "driver/i2c.h"
#endif

// @desc Sets up ESP32 I2C_NUM_0 at 400kHz (SDA=21, SCL=22) and sends the SSD1306 128x64 initialization sequence.
// @group oled_display.c | I2C Init
// @example oled_display_init(&disp) => initialized=true, framebuffer zeroed
// @edge Null pointer passed => returns false safely
bool oled_display_init(OledDisplay *disp) {
    if (!disp) return false;
    memset(disp, 0, sizeof(*disp));
#ifdef ESP_PLATFORM
    i2c_config_t conf = {
        .mode = I2C_MODE_MASTER,
        .sda_io_num = 21,
        .scl_io_num = 22,
        .sda_pullup_en = GPIO_PULLUP_ENABLE,
        .scl_pullup_en = GPIO_PULLUP_ENABLE,
        .master.clk_speed = 400000,
    };
    i2c_param_config(I2C_NUM_0, &conf);
    i2c_driver_install(I2C_NUM_0, conf.mode, 0, 0, 0);

    const uint8_t cmds[] = {
        0xAE, 0xD5, 0x80, 0xA8, 0x3F, 0xD3, 0x00, 0x40,
        0x8D, 0x14, 0x20, 0x00, 0xA1, 0xC8, 0xDA, 0x12,
        0x81, 0xCF, 0xD9, 0xF1, 0xDB, 0x40, 0xA4, 0xA6, 0xAF
    };
    uint8_t pkt[sizeof(cmds) + 1];
    pkt[0] = 0x00;
    memcpy(&pkt[1], cmds, sizeof(cmds));
    i2c_master_write_to_device(I2C_NUM_0, OLED_I2C_ADDR, pkt, sizeof(pkt), 50);
#endif
    disp->initialized = true;
    return true;
}

// @desc Zeroes all 1024 bytes of the monochrome page framebuffer.
// @group oled_display.c | Primitives
// @example oled_display_clear(&disp) => all pixels off
void oled_display_clear(OledDisplay *disp) {
    if (!disp) return;
    memset(disp->fb, 0, sizeof(disp->fb));
}

// @desc Bounds-checked 1-bit pixel plotter into SSD1306 page-oriented framebuffer.
// @group oled_display.c | Primitives
// @example oled_display_set_pixel(&disp, 10, 9) => sets bit 1 of fb[138]
// @edge Coordinates outside [0..127]x[0..63] => clipped silently
void oled_display_set_pixel(OledDisplay *disp, int x, int y) {
    if (!disp || x < 0 || x >= OLED_WIDTH || y < 0 || y >= OLED_HEIGHT) return;
    disp->fb[(y / 8) * OLED_WIDTH + x] |= (uint8_t)(1u << (y & 7));
}

// @desc Rasterizes each snake segment (4x4 px) and food (2x2 px) into disp->fb, then flushes 1024 bytes to SSD1306 over I2C.
// @out fb_bytes: uint16_t - 1024 bytes flushed to SSD1306 GDDRAM over I2C
// @group oled_display.c | Renderer
// @color green
// @example oled_display_render_game(&disp, &s) => 1024
// @example oled_display_render_game(&uninit_disp, &s) => 0
// @note Safely returns 0 without I2C write if display is uninitialized.
uint16_t oled_display_render_game(OledDisplay *disp, const SnakeState *s) {
    if (!disp || !s || !disp->initialized) return 0;
    oled_display_clear(disp);

    for (uint16_t i = 0; i < s->length; i++) {
        int px = s->body[i].x * CELL_SIZE;
        int py = s->body[i].y * CELL_SIZE;
        for (int dy = 0; dy < CELL_SIZE; dy++) {
            for (int dx = 0; dx < CELL_SIZE; dx++) {
                oled_display_set_pixel(disp, px + dx, py + dy);
            }
        }
    }

    if (!s->won) {
        int fx = s->food.x * CELL_SIZE + 1;
        int fy = s->food.y * CELL_SIZE + 1;
        for (int dy = 0; dy < 2; dy++) {
            for (int dx = 0; dx < 2; dx++) {
                oled_display_set_pixel(disp, fx + dx, fy + dy);
            }
        }
    }

#ifdef ESP_PLATFORM
    uint8_t pkt[OLED_FB_SIZE + 1];
    pkt[0] = 0x40;
    memcpy(&pkt[1], disp->fb, OLED_FB_SIZE);
    i2c_master_write_to_device(I2C_NUM_0, OLED_I2C_ADDR, pkt, sizeof(pkt), 50);
#endif
    disp->flush_count++;
    uint16_t fb_bytes = OLED_FB_SIZE;
    return fb_bytes;
}
