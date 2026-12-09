#ifndef SNAKE_TYPES_H
#define SNAKE_TYPES_H

#include <stdint.h>
#include <stdbool.h>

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

typedef enum {
    DIR_NONE  = -1,
    DIR_UP    = 0,
    DIR_DOWN  = 1,
    DIR_LEFT  = 2,
    DIR_RIGHT = 3
} Direction;

typedef struct {
    int8_t x;
    int8_t y;
} Point;

typedef struct {
    Point body[MAX_SNAKE_LEN];
    uint16_t length;
    Direction dir;
    Point food;
    uint16_t score;
    bool alive;
    bool won;
    uint32_t rng_state;
} SnakeState;

#endif /* SNAKE_TYPES_H */
