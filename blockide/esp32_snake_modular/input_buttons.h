#ifndef INPUT_BUTTONS_H
#define INPUT_BUTTONS_H

#include "snake_types.h"

typedef struct {
    uint8_t raw_mask;        /* bit0=UP, bit1=DOWN, bit2=LEFT, bit3=RIGHT */
    uint8_t stable_mask;
    uint32_t last_change_ms;
    uint32_t debounce_ms;
} ButtonState;

void input_buttons_init(ButtonState *btn, uint32_t debounce_ms);
Direction input_buttons_poll(ButtonState *btn, uint8_t active_mask, uint32_t now_ms);
uint8_t input_buttons_read_gpio_mask(void);

#endif /* INPUT_BUTTONS_H */
