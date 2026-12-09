#ifndef SNAKE_LOGIC_H
#define SNAKE_LOGIC_H

#include "snake_types.h"

void snake_logic_init(SnakeState *s, uint32_t seed);
bool snake_logic_spawn_food(SnakeState *s);
bool snake_logic_step(SnakeState *s, Direction req_dir);

#endif /* SNAKE_LOGIC_H */
