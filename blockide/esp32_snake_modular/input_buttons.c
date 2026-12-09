// Library: input_buttons.c — GPIO Button Reader & Software Debouncer

#include "input_buttons.h"
#include <string.h>

#ifdef ESP_PLATFORM
#include "driver/gpio.h"
#endif

// @desc Resets ButtonState and configures the 4 ESP32 button GPIOs as inputs with internal pull-ups enabled.
// @group input_buttons.c | GPIO Init
// @example input_buttons_init(&btn, 25) => debounce_ms=25, stable_mask=0
// @edge debounce_ms=0 => immediate sampling without debounce delay
void input_buttons_init(ButtonState *btn, uint32_t debounce_ms) {
    memset(btn, 0, sizeof(*btn));
    btn->debounce_ms = debounce_ms;
#ifdef ESP_PLATFORM
    const uint64_t mask = (1ULL << PIN_BTN_UP) | (1ULL << PIN_BTN_DOWN) |
                          (1ULL << PIN_BTN_LEFT) | (1ULL << PIN_BTN_RIGHT);
    gpio_config_t io = {
        .pin_bit_mask = mask,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
    };
    gpio_config(&io);
#endif
}

// @desc Filters mechanical switch chatter using a debounce timer and decodes the stable bitmask into a Direction enum.
// @in active_mask: uint8_t - 4-bit active-HIGH button mask (bit0=UP..bit3=RIGHT)
// @in now_ms: uint32_t - Monotonic uptime in milliseconds
// @out debounced_dir: Direction - Debounced cardinal direction or DIR_NONE
// @trigger GPIO ISR / 25ms debounce
// @group input_buttons.c | Debouncer
// @color blue
// @example input_buttons_poll(&btn, 0x08, 30) => DIR_RIGHT
// @example input_buttons_poll(&btn, 0x01, 10) => DIR_NONE
// @note Contact bounce (<25ms) is ignored; simultaneous presses use priority UP > DOWN > LEFT > RIGHT.
Direction input_buttons_poll(ButtonState *btn, uint8_t active_mask, uint32_t now_ms) {
    if (active_mask != btn->raw_mask) {
        btn->raw_mask = active_mask;
        btn->last_change_ms = now_ms;
    }
    if ((now_ms - btn->last_change_ms) >= btn->debounce_ms) {
        btn->stable_mask = btn->raw_mask;
    }
    Direction debounced_dir = DIR_NONE;
    if (btn->stable_mask & 0x01u) debounced_dir = DIR_UP;
    else if (btn->stable_mask & 0x02u) debounced_dir = DIR_DOWN;
    else if (btn->stable_mask & 0x04u) debounced_dir = DIR_LEFT;
    else if (btn->stable_mask & 0x08u) debounced_dir = DIR_RIGHT;
    return debounced_dir;
}

// @desc Samples the 4 active-LOW button pins and packs them into a 4-bit active-HIGH mask.
// @group input_buttons.c | GPIO Driver
// @example PIN_BTN_UP LOW => returns 0x01
// @edge Host test build => returns 0x00
uint8_t input_buttons_read_gpio_mask(void) {
    uint8_t mask = 0;
#ifdef ESP_PLATFORM
    if (gpio_get_level(PIN_BTN_UP) == 0)    mask |= 0x01u;
    if (gpio_get_level(PIN_BTN_DOWN) == 0)  mask |= 0x02u;
    if (gpio_get_level(PIN_BTN_LEFT) == 0)  mask |= 0x04u;
    if (gpio_get_level(PIN_BTN_RIGHT) == 0) mask |= 0x08u;
#endif
    return mask;
}
