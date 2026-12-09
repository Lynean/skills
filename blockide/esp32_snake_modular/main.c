// Main App: main.c — Modular ESP32 Orchestrator wiring 3 C libraries

#include "snake_types.h"
#include "input_buttons.h"
#include "snake_logic.h"
#include "oled_display.h"

#ifdef ESP_PLATFORM
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#endif

typedef struct {
    ButtonState buttons;
    SnakeState game;
    OledDisplay oled;
} SnakeApp;

// @desc Initializes OLED driver, GPIO debouncer (25ms), and initial Snake game state in deterministic order.
// @group main.c | Boot
// @example snake_app_boot(&app, 0xBEEF) => OLED ready, buttons armed, 3-segment snake spawned
// @edge Null app pointer => returns false safely
bool snake_app_boot(SnakeApp *app, uint32_t seed) {
    if (!app) return false;
    bool oled_ok = oled_display_init(&app->oled);
    if (!oled_ok) return false;
    input_buttons_init(&app->buttons, 25);
    snake_logic_init(&app->game, seed);
    uint16_t init_bytes = oled_display_render_game(&app->oled, &app->game);
    (void)init_bytes;
    return true;
}

// @desc Executes the 3-library embedded pipeline: input_buttons_poll -> snake_logic_step -> oled_display_render_game.
// @entry
// @group main.c | 8.3 Hz Control Loop
// @example raw_btn_mask=0x01 at t=30ms => turns UP, moves 1 cell, flushes 1024B to OLED
// @edge Collision on this frame => renders final frame, returns false so caller can pause & restart
bool snake_app_tick(SnakeApp *app, uint8_t raw_btn_mask, uint32_t now_ms) {
    Direction req_dir = input_buttons_poll(&app->buttons, raw_btn_mask, now_ms);
    bool alive = snake_logic_step(&app->game, req_dir);
    uint16_t fb_bytes = oled_display_render_game(&app->oled, &app->game);
    (void)fb_bytes;
    return alive;
}
