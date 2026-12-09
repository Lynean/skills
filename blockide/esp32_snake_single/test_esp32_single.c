#include <assert.h>
#include <stdio.h>
#include "snake_esp32_single.c"

static int count_lit_pixels(void) {
    int count = 0;
    for (int i = 0; i < OLED_FB_SIZE; i++) {
        uint8_t b = g_oled_fb[i];
        while (b) { count += (b & 1); b >>= 1; }
    }
    return count;
}

int main(void) {
    assert(esp_single_hw_init() == true);

    SnakeGame g;
    esp_single_init_game(&g, 42);
    assert(g.length == 3);
    assert(g.body[0].x == 16 && g.body[0].y == 8);
    assert(g.dir == DIR_RIGHT && g.alive == true);

    /* Render check: 3 segments * 16 px + 1 food * 4 px = 52 lit pixels */
    assert(esp_single_render_oled(&g) == 1024);
    assert(count_lit_pixels() == 52);

    /* 180-deg reversal rejected */
    assert(esp_single_step(&g, DIR_LEFT) == true);
    assert(g.dir == DIR_RIGHT && g.body[0].x == 17);

    /* Valid turn UP */
    assert(esp_single_step(&g, DIR_UP) == true);
    assert(g.dir == DIR_UP && g.body[0].y == 7);

    /* Eating food grows snake and increments score */
    g.food = (Point){ g.body[0].x, (int8_t)(g.body[0].y - 1) };
    assert(esp_single_step(&g, -1) == true);
    assert(g.length == 4 && g.score == 1);

    /* Wall collision */
    g.body[0] = (Point){ 31, 8 };
    g.body[1] = (Point){ 30, 8 };
    g.dir = DIR_RIGHT;
    assert(esp_single_step(&g, -1) == false);
    assert(g.alive == false);

    printf("ALL ESP32 SINGLE-FILE SANDBOX TESTS PASSED! (flushes=%u)\n", g_i2c_flush_count);
    return 0;
}
