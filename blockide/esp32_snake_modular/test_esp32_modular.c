#include <assert.h>
#include <stdio.h>
#include "main.c"

int main(void) {
    SnakeApp app;
    assert(snake_app_boot(&app, 12345) == true);
    assert(app.oled.initialized == true);
    assert(app.oled.flush_count == 1);
    assert(app.game.length == 3 && app.game.dir == DIR_RIGHT);

    /* Edge case: mechanical bounce (<25ms) ignored */
    assert(input_buttons_poll(&app.buttons, 0x01, 10) == DIR_NONE);
    assert(input_buttons_poll(&app.buttons, 0x00, 20) == DIR_NONE);

    /* Stable UP press held >= 25ms triggers UP turn through full pipeline */
    input_buttons_poll(&app.buttons, 0x01, 100);
    assert(snake_app_tick(&app, 0x01, 130) == true);
    assert(app.game.dir == DIR_UP);
    assert(app.game.body[0].y == (GRID_H / 2) - 1);
    assert(app.oled.flush_count == 2);

    /* Eating food via integrated tick */
    app.game.food = (Point){ app.game.body[0].x, (int8_t)(app.game.body[0].y - 1) };
    assert(snake_app_tick(&app, 0x00, 200) == true);
    assert(app.game.score == 1 && app.game.length == 4);

    /* Uninitialized OLED edge case */
    OledDisplay raw_oled = {0};
    assert(oled_display_render_game(&raw_oled, &app.game) == 0);

    printf("ALL ESP32 MODULAR C LIBRARIES & INTEGRATION TESTS PASSED! (flushes=%u)\n",
           app.oled.flush_count);
    return 0;
}
