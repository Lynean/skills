import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const {
  createWebSnake,
  queueDirection,
  spawnWebFood,
  stepWebSnake,
  renderWebSnake,
} = require("./snake_web.js");

// 1. web_init_game
const s = createWebSnake(10, 10, () => 0.1);
assert.deepEqual(s.snake, [{ x: 5, y: 5 }, { x: 4, y: 5 }, { x: 3, y: 5 }]);
assert.equal(s.direction, "RIGHT");
assert.equal(s.alive, true);

// 2. web_input_buffer: rapid double turn UP -> LEFT while moving RIGHT
assert.equal(queueDirection(s, "LEFT"), false); // 180-deg blocked
assert.equal(queueDirection(s, "UP"), true);
assert.equal(queueDirection(s, "LEFT"), true);
assert.equal(queueDirection(s, "DOWN"), false); // queue max 2

// Execute two ticks: should go UP then LEFT cleanly
const traces = [];
stepWebSnake(s, () => 0.2, (id) => traces.push(id));
assert.equal(s.direction, "UP");
assert.deepEqual(s.snake[0], { x: 5, y: 4 });
assert.ok(traces.includes("dequeueDirection") && traces.includes("applyWebUpdate"));

stepWebSnake(s, () => 0.2);
assert.equal(s.direction, "LEFT");
assert.deepEqual(s.snake[0], { x: 4, y: 4 });

// 3. Eating food grows snake & increases speed
const eatState = createWebSnake(10, 10, () => 0.0);
eatState.food = { x: 6, y: 5 };
stepWebSnake(eatState, () => 0.5);
assert.equal(eatState.score, 1);
assert.equal(eatState.snake.length, 4);
assert.equal(eatState.speedMs, 136);

// 4. Wall collision
const wallState = createWebSnake(5, 5, () => 0.0);
wallState.snake = [{ x: 4, y: 2 }, { x: 3, y: 2 }, { x: 2, y: 2 }];
wallState.food = { x: 0, y: 0 };
stepWebSnake(wallState);
assert.equal(wallState.alive, false);

// 5. Full board food spawn returns null
const full = [{ x: 0, y: 0 }, { x: 1, y: 0 }, { x: 0, y: 1 }, { x: 1, y: 1 }];
assert.equal(spawnWebFood(2, 2, full), null);

// 6. Null canvas context edge case
assert.equal(renderWebSnake(null, s, 20), false);

console.log("ALL 6 WEB SNAKE SANDBOX TESTS PASSED!");
