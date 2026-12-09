#ifndef OLED_DISPLAY_H
#define OLED_DISPLAY_H

#include "snake_types.h"

typedef struct {
    uint8_t fb[OLED_FB_SIZE];
    uint32_t flush_count;
    bool initialized;
} OledDisplay;

bool oled_display_init(OledDisplay *disp);
void oled_display_clear(OledDisplay *disp);
void oled_display_set_pixel(OledDisplay *disp, int x, int y);
uint16_t oled_display_render_game(OledDisplay *disp, const SnakeState *s);

#endif /* OLED_DISPLAY_H */
