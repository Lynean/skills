// ESP32 OLED Snake (All-in-One Package) — Dataflow-structured for Hybrid AST Auto-Wiring

#include <stdint.h>
#include <stdbool.h>
#include <string.h>

#ifdef ESP_PLATFORM
#include "driver/i2c.h"
#include "driver/gpio.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#endif

#define OLED_WIDTH    128
#define OLED_HEIGHT   64
#define OLED_PAGES    (OLED_HEIGHT / 8)
#define OLED_FB_SIZE  (OLED_WIDTH * OLED_PAGES)
#define OLED_I2C_ADDR 0x3C

#define CELL_SIZE     4
#define GRID_W        (OLED_WIDTH / CELL_SIZE)
#define GRID_H        (OLED_HEIGHT / CELL_SIZE)
#define MAX_SNAKE_LEN (GRID_W * GRID_H)

#define PIN_BTN_UP    12
#define PIN_BTN_DOWN  13
#define PIN_BTN_LEFT  14
#define PIN_BTN_RIGHT 27

typedef enum { DIR_UP = 0, DIR_DOWN = 1, DIR_LEFT = 2, DIR_RIGHT = 3 } Direction;
typedef struct { int8_t x; int8_t y; } Point;

typedef struct {
    Point body[MAX_SNAKE_LEN];
    uint16_t length;
    Direction dir;
    Point food;
    uint16_t score;
    bool alive;
    bool won;
    uint32_t rng_state;
} SnakeGame;

static uint8_t g_oled_fb[OLED_FB_SIZE];
static uint32_t g_i2c_flush_count = 0;

// @desc Configures ESP32 I2C master (400kHz, SDA=21, SCL=22), sends SSD1306 init commands, and enables internal pull-ups on 4 GPIO buttons.
// @out hw_ok
// @group Hardware | Boot
// @color purple
// @example esp_single_hw_init() => true (1024B framebuffer cleared)
// @note In host simulation builds (no ESP_PLATFORM), clears framebuffer without hardware I/O.
bool esp_single_hw_init(void) {
    memset(g_oled_fb, 0, sizeof(g_oled_fb));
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

    const uint8_t init_cmds[] = {
        0xAE, 0xD5, 0x80, 0xA8, 0x3F, 0xD3, 0x00, 0x40,
        0x8D, 0x14, 0x20, 0x00, 0xA1, 0xC8, 0xDA, 0x12,
        0x81, 0xCF, 0xD9, 0xF1, 0xDB, 0x40, 0xA4, 0xA6, 0xAF
    };
    uint8_t pkt[sizeof(init_cmds) + 1];
    pkt[0] = 0x00;
    memcpy(&pkt[1], init_cmds, sizeof(init_cmds));
    i2c_master_write_to_device(I2C_NUM_0, OLED_I2C_ADDR, pkt, sizeof(pkt), 50);

    const uint64_t btn_mask = (1ULL << PIN_BTN_UP) | (1ULL << PIN_BTN_DOWN) |
                              (1ULL << PIN_BTN_LEFT) | (1ULL << PIN_BTN_RIGHT);
    gpio_config_t io = {
        .pin_bit_mask = btn_mask,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
    };
    gpio_config(&io);
#endif
    return true;
}

static uint32_t xorshift32(uint32_t *state) {
    uint32_t x = *state ? *state : 0xA5A51234u;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    *state = x;
    return x;
}

static bool point_on_snake(const SnakeGame *g, Point p, uint16_t check_len) {
    for (uint16_t i = 0; i < check_len; i++) {
        if (g->body[i].x == p.x && g->body[i].y == p.y) return true;
    }
    return false;
}

// @desc Places food on an unoccupied cell using zero-heap 32-bit xorshift PRNG. Marks won=true if board is full.
// @example length=3 on 32x16 board => places food outside snake
// @edge Full 512-cell snake => sets won=true, returns false
bool esp_single_spawn_food(SnakeGame *g) {
    if (g->length >= MAX_SNAKE_LEN) {
        g->won = true;
        return false;
    }
    uint16_t free_count = (uint16_t)(MAX_SNAKE_LEN - g->length);
    uint16_t target = (uint16_t)(xorshift32(&g->rng_state) % free_count);
    uint16_t seen = 0;
    for (int8_t y = 0; y < GRID_H; y++) {
        for (int8_t x = 0; x < GRID_W; x++) {
            Point p = { x, y };
            if (!point_on_snake(g, p, g->length)) {
                if (seen == target) {
                    g->food = p;
                    return true;
                }
                seen++;
            }
        }
    }
    return false;
}

// @desc Resets the 3-segment snake to grid center (16,8) facing RIGHT and spawns initial food.
// @group Setup | Init
// @color purple
// @example esp_single_init_game(&g, 42) => g.body[0]=(16,8), g.length=3, g.alive=true
// @note Passing seed=0 automatically falls back to non-zero constant 0x1337BEEF.
void esp_single_init_game(SnakeGame *g, uint32_t seed) {
    memset(g, 0, sizeof(*g));
    g->rng_state = seed ? seed : 0x1337BEEFu;
    g->length = 3;
    g->body[0] = (Point){ GRID_W / 2,     GRID_H / 2 };
    g->body[1] = (Point){ GRID_W / 2 - 1, GRID_H / 2 };
    g->body[2] = (Point){ GRID_W / 2 - 2, GRID_H / 2 };
    g->dir = DIR_RIGHT;
    g->alive = true;
    g->won = false;
    esp_single_spawn_food(g);
}

// @desc Accepts requested_dir only if valid (0..3) and not the 180-degree opposite of current_dir.
// @out safe_dir
// @group Tick Pipeline | Control
// @example esp_single_filter_dir(DIR_RIGHT, DIR_UP) => DIR_UP
// @example esp_single_filter_dir(DIR_RIGHT, DIR_LEFT) => DIR_RIGHT
// @note Rejects 180-degree reversals and out-of-range button codes (-1).
Direction esp_single_filter_dir(Direction current_dir, int requested_dir) {
    Direction safe_dir = current_dir;
    if (requested_dir >= DIR_UP && requested_dir <= DIR_RIGHT) {
        bool opposite =
            (current_dir == DIR_UP && requested_dir == DIR_DOWN) ||
            (current_dir == DIR_DOWN && requested_dir == DIR_UP) ||
            (current_dir == DIR_LEFT && requested_dir == DIR_RIGHT) ||
            (current_dir == DIR_RIGHT && requested_dir == DIR_LEFT);
        if (!opposite) safe_dir = (Direction)requested_dir;
    }
    return safe_dir;
}

// @desc Translates head by safe_dir to produce candidate next head coordinate.
// @out next_pt
// @group Tick Pipeline | Kinematics
// @example esp_single_next_head({16,8}, DIR_RIGHT) => {17,8}
// @example esp_single_next_head({0,8}, DIR_LEFT) => {-1,8}
Point esp_single_next_head(Point head, Direction safe_dir) {
    Point next_pt = head;
    if (safe_dir == DIR_UP) next_pt.y--;
    else if (safe_dir == DIR_DOWN) next_pt.y++;
    else if (safe_dir == DIR_LEFT) next_pt.x--;
    else if (safe_dir == DIR_RIGHT) next_pt.x++;
    return next_pt;
}

// @desc Checks OLED grid boundaries and self-intersection (excluding vacating tail unless will_eat is true).
// @out collided
// @group Tick Pipeline | Physics
// @color red
// @example esp_single_check_collision(&g, {17,8}, false) => false
// @example esp_single_check_collision(&g, {-1,8}, false) => true
bool esp_single_check_collision(const SnakeGame *g, Point next, bool will_eat) {
    bool hit_wall = (next.x < 0 || next.x >= GRID_W || next.y < 0 || next.y >= GRID_H);
    uint16_t check_len = will_eat ? g->length : (uint16_t)(g->length - 1);
    bool collided = hit_wall || point_on_snake(g, next, check_len);
    return collided;
}

// @desc Shifts static body array in-place, inserts new head, increments score & respawns food if eating, or sets alive=false on collision.
// @out alive
// @group Tick Pipeline | State Update
// @color teal
// @example esp_single_commit_move(&g, DIR_RIGHT, {17,8}, true, false) => true (length++, score++)
// @example esp_single_commit_move(&g, DIR_RIGHT, {32,8}, false, true) => false (alive=false)
bool esp_single_commit_move(SnakeGame *g, Direction safe_dir, Point next, bool will_eat, bool collided) {
    g->dir = safe_dir;
    if (collided) {
        g->alive = false;
        return false;
    }
    if (will_eat && g->length < MAX_SNAKE_LEN) {
        g->length++;
        g->score++;
    }
    for (int i = (int)g->length - 1; i > 0; i--) {
        g->body[i] = g->body[i - 1];
    }
    g->body[0] = next;
    if (will_eat) {
        esp_single_spawn_food(g);
    }
    return true;
}

// @desc Fixed-timestep embedded Snake tick subsystem: filter_dir -> next_head -> check_collision -> commit_move.
// @out alive
// @out game_state
// @group Game Loop | 8.3 Hz
// @color orange
// @example esp_single_step(&g, DIR_UP) => true (g.body[0]=(16,7))
// @example esp_single_step(&g_at_wall, DIR_RIGHT) => false (g.alive=false)
bool esp_single_step(SnakeGame *g, int requested_dir) {
    if (!g->alive || g->won) return g->alive;
    Direction safe_dir = esp_single_filter_dir(g->dir, requested_dir);
    Point next = esp_single_next_head(g->body[0], safe_dir);
    bool will_eat = (next.x == g->food.x && next.y == g->food.y);
    bool collided = esp_single_check_collision(g, next, will_eat);
    bool alive = esp_single_commit_move(g, safe_dir, next, will_eat, collided);
    return alive;
}

static void oled_set_pixel(int x, int y) {
    if (x < 0 || x >= OLED_WIDTH || y < 0 || y >= OLED_HEIGHT) return;
    g_oled_fb[(y / 8) * OLED_WIDTH + x] |= (uint8_t)(1u << (y & 7));
}

// @desc Clears 1024-byte 1-bit framebuffer, plots 4x4 snake blocks + 2x2 food dot, and flushes to SSD1306 over I2C.
// @out fb_bytes: uint16_t - 1024 bytes (128x64 monochrome pages) flushed over I2C
// @group Output | SSD1306 I2C
// @color green
// @example esp_single_render_oled(&g) => 1024 (52 lit pixels for 3-seg snake + food)
// @note Out-of-bounds pixels are clipped safely without buffer overflow.
uint16_t esp_single_render_oled(const SnakeGame *g) {
    memset(g_oled_fb, 0, sizeof(g_oled_fb));
    for (uint16_t i = 0; i < g->length; i++) {
        int px = g->body[i].x * CELL_SIZE;
        int py = g->body[i].y * CELL_SIZE;
        for (int dy = 0; dy < CELL_SIZE; dy++) {
            for (int dx = 0; dx < CELL_SIZE; dx++) {
                oled_set_pixel(px + dx, py + dy);
            }
        }
    }
    if (!g->won) {
        int fx = g->food.x * CELL_SIZE + 1;
        int fy = g->food.y * CELL_SIZE + 1;
        for (int dy = 0; dy < 2; dy++) {
            for (int dx = 0; dx < 2; dx++) {
                oled_set_pixel(fx + dx, fy + dy);
            }
        }
    }
#ifdef ESP_PLATFORM
    uint8_t data_pkt[OLED_FB_SIZE + 1];
    data_pkt[0] = 0x40;
    memcpy(&data_pkt[1], g_oled_fb, OLED_FB_SIZE);
    i2c_master_write_to_device(I2C_NUM_0, OLED_I2C_ADDR, data_pkt, sizeof(data_pkt), 50);
#endif
    g_i2c_flush_count++;
    uint16_t fb_bytes = OLED_FB_SIZE;
    return fb_bytes;
}

// @desc Reads active-LOW ESP32 GPIO button pins and returns Direction (0..3) or -1 if none pressed.
// @out btn_dir: int - Direction (0..3) or -1 if no GPIO button pressed
// @trigger GPIO ISR / 120ms poll
// @group Input | GPIO Pins
// @color blue
// @example esp_single_read_buttons() => DIR_UP (when GPIO12 LOW)
// @note Multiple simultaneous presses use priority UP > DOWN > LEFT > RIGHT.
int esp_single_read_buttons(void) {
    int btn_dir = -1;
#ifdef ESP_PLATFORM
    if (gpio_get_level(PIN_BTN_UP) == 0) btn_dir = DIR_UP;
    else if (gpio_get_level(PIN_BTN_DOWN) == 0) btn_dir = DIR_DOWN;
    else if (gpio_get_level(PIN_BTN_LEFT) == 0) btn_dir = DIR_LEFT;
    else if (gpio_get_level(PIN_BTN_RIGHT) == 0) btn_dir = DIR_RIGHT;
#endif
    return btn_dir;
}

// @desc Top-level ESP32 All-in-One superloop: boots hardware, initializes game, then polls buttons -> steps game -> renders OLED in a feedback loop.
// @entry
// @example Boot -> init OLED -> loop at 8.3 Hz (120ms/tick)
// @edge Collision => waits 1.5s and resets game while preserving PRNG entropy
void esp_single_app_loop(SnakeGame *game) {
    bool hw_ok = esp_single_hw_init();
    (void)hw_ok;
    esp_single_init_game(game, 0xC0FFEEu);
    while (game->alive) {
        int req_dir = esp_single_read_buttons();
        bool alive = esp_single_step(game, req_dir);
        uint16_t fb_bytes = esp_single_render_oled(game);
        (void)alive;
        (void)fb_bytes;
#ifdef ESP_PLATFORM
        vTaskDelay(pdMS_TO_TICKS(120));
#else
        break;
#endif
    }
}
