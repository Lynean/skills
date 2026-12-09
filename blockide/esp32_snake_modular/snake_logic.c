// Library: snake_logic.c — Dataflow-structured embedded Snake engine

#include "snake_logic.h"
#include <string.h>

static uint32_t logic_xorshift32(uint32_t *st) {
    uint32_t x = *st ? *st : 0x5A5A3C3Cu;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    *st = x;
    return x;
}

static bool cell_occupied(const SnakeState *s, Point p, uint16_t count) {
    for (uint16_t i = 0; i < count; i++) {
        if (s->body[i].x == p.x && s->body[i].y == p.y) return true;
    }
    return false;
}

// @desc Places a 3-segment snake at grid center facing RIGHT and spawns initial food with the given PRNG seed.
// @group snake_logic.c | Setup
// @example snake_logic_init(&s, 99) => head=(16,8), length=3, alive=true
// @edge seed=0 => automatically substituted with non-zero fallback seed
void snake_logic_init(SnakeState *s, uint32_t seed) {
    memset(s, 0, sizeof(*s));
    s->rng_state = seed ? seed : 0xCAFEBABEu;
    s->length = 3;
    s->body[0] = (Point){ GRID_W / 2,     GRID_H / 2 };
    s->body[1] = (Point){ GRID_W / 2 - 1, GRID_H / 2 };
    s->body[2] = (Point){ GRID_W / 2 - 2, GRID_H / 2 };
    s->dir = DIR_RIGHT;
    s->alive = true;
    s->won = false;
    snake_logic_spawn_food(s);
}

// @desc Scans all unoccupied cells and selects one uniformly using xorshift32. Sets won=true if board is full.
// @group snake_logic.c | Food
// @example length=3 => picks 1 of 509 free cells
// @edge length == MAX_SNAKE_LEN (512) => sets s->won=true, returns false
bool snake_logic_spawn_food(SnakeState *s) {
    if (s->length >= MAX_SNAKE_LEN) {
        s->won = true;
        return false;
    }
    uint16_t free_n = (uint16_t)(MAX_SNAKE_LEN - s->length);
    uint16_t pick = (uint16_t)(logic_xorshift32(&s->rng_state) % free_n);
    uint16_t idx = 0;
    for (int8_t y = 0; y < GRID_H; y++) {
        for (int8_t x = 0; x < GRID_W; x++) {
            Point p = { x, y };
            if (!cell_occupied(s, p, s->length)) {
                if (idx == pick) {
                    s->food = p;
                    return true;
                }
                idx++;
            }
        }
    }
    return false;
}

// @desc Applies req_dir unless it is DIR_NONE or the exact 180-degree opposite of current_dir.
// @out safe_dir
// @group snake_logic.c | Control
// @example guard_direction(DIR_RIGHT, DIR_UP) => DIR_UP
// @example guard_direction(DIR_UP, DIR_DOWN) => DIR_UP
static Direction guard_direction(Direction current_dir, Direction req_dir) {
    Direction safe_dir = current_dir;
    if (req_dir >= DIR_UP && req_dir <= DIR_RIGHT) {
        bool rev = (current_dir == DIR_UP && req_dir == DIR_DOWN) ||
                   (current_dir == DIR_DOWN && req_dir == DIR_UP) ||
                   (current_dir == DIR_LEFT && req_dir == DIR_RIGHT) ||
                   (current_dir == DIR_RIGHT && req_dir == DIR_LEFT);
        if (!rev) safe_dir = req_dir;
    }
    return safe_dir;
}

// @desc Translates head coordinate by safe_dir to compute candidate next head cell.
// @out next_pt
// @group snake_logic.c | Kinematics
// @example translate_head({16,8}, DIR_RIGHT) => {17,8}
// @example translate_head({0,0}, DIR_UP) => {0,-1}
static Point translate_head(Point head, Direction safe_dir) {
    Point next_pt = head;
    if (safe_dir == DIR_UP) next_pt.y--;
    else if (safe_dir == DIR_DOWN) next_pt.y++;
    else if (safe_dir == DIR_LEFT) next_pt.x--;
    else if (safe_dir == DIR_RIGHT) next_pt.x++;
    return next_pt;
}

// @desc Probes wall bounds and snake body for collision (ignoring vacating tail when not eating).
// @out collided
// @group snake_logic.c | Physics
// @color red
// @example probe_collision(&s, {17,8}, false) => false
// @example probe_collision(&s, {0,-1}, false) => true
static bool probe_collision(const SnakeState *s, Point next, bool will_eat) {
    bool wall = (next.x < 0 || next.x >= GRID_W || next.y < 0 || next.y >= GRID_H);
    uint16_t chk = will_eat ? s->length : (uint16_t)(s->length - 1);
    bool collided = wall || cell_occupied(s, next, chk);
    return collided;
}

// @desc Shifts static body array, grows snake and spawns food if eating, or sets alive=false on collision.
// @out alive
// @group snake_logic.c | State Update
// @color teal
// @example commit_snake_step(&s, DIR_RIGHT, {17,8}, true, false) => true (length++, score++)
// @example commit_snake_step(&s, DIR_RIGHT, {32,8}, false, true) => false (alive=false)
static bool commit_snake_step(SnakeState *s, Direction safe_dir, Point next, bool will_eat, bool collided) {
    s->dir = safe_dir;
    if (collided) {
        s->alive = false;
        return false;
    }
    if (will_eat && s->length < MAX_SNAKE_LEN) {
        s->length++;
        s->score++;
    }
    for (int i = (int)s->length - 1; i > 0; i--) {
        s->body[i] = s->body[i - 1];
    }
    s->body[0] = next;
    if (will_eat) snake_logic_spawn_food(s);
    return true;
}

// @desc Advances SnakeState by one tick via 4 wired stages: guard_direction -> translate_head -> probe_collision -> commit_snake_step.
// @out alive
// @out snake_state
// @group snake_logic.c | Core Engine
// @color orange
// @example snake_logic_step(&s, DIR_DOWN) => true (turns DOWN, advances 1 cell)
// @example snake_logic_step(&s, DIR_LEFT) => true (180-deg reversal ignored)
bool snake_logic_step(SnakeState *s, Direction req_dir) {
    if (!s->alive || s->won) return s->alive;
    Direction safe_dir = guard_direction(s->dir, req_dir);
    Point next = translate_head(s->body[0], safe_dir);
    bool will_eat = (next.x == s->food.x && next.y == s->food.y);
    bool collided = probe_collision(s, next, will_eat);
    bool alive = commit_snake_step(s, safe_dir, next, will_eat, collided);
    return alive;
}
