#!/usr/bin/env python3
"""Python Snake Game — Dataflow-structured for Hybrid AST Auto-Wiring."""
import random
import sys

DIRECTIONS = {
    "UP": (0, -1),
    "DOWN": (0, 1),
    "LEFT": (-1, 0),
    "RIGHT": (1, 0),
}

OPPOSITE = {
    "UP": "DOWN",
    "DOWN": "UP",
    "LEFT": "RIGHT",
    "RIGHT": "LEFT",
}


# @desc Creates a fresh game state with a 3-segment snake centered on the grid moving RIGHT and an initial food cell.
# @out game_dict
# @group Setup | Init
# @color purple
# @example create_game(10, 10, seed=42) => {"width":10, "height":10, "snake":[(5,5),(4,5),(3,5)], "direction":"RIGHT", "score":0, "alive":True, "won":False}
# @example create_game(5, 5, seed=1) => {"width":5, "height":5, "snake":[(2,2),(1,2),(0,2)], "direction":"RIGHT", "score":0, "alive":True, "won":False}
# @note Minimum valid board is 5x5 so the 3-segment snake fits inside bounds and food spawns off the snake.
def create_game(width=16, height=12, seed=None):
    rng = random.Random(seed)
    cx, cy = width // 2, height // 2
    snake = [(cx, cy), (cx - 1, cy), (cx - 2, cy)]
    food = spawn_food(width, height, snake, rng)
    game_dict = {
        "width": width,
        "height": height,
        "snake": snake,
        "direction": "RIGHT",
        "food": food,
        "score": 0,
        "alive": True,
        "won": False,
    }
    return game_dict


# @desc Picks a random unoccupied cell on the grid for the next food item. Returns None if the board is full.
# @example spawn_food(4, 4, [(0,0),(1,0)], rng) => (x, y) not in snake
# @example spawn_food(2, 2, [(0,0),(1,0),(0,1),(1,1)], rng) => None
# @note Returns None when every cell is occupied (win condition).
def spawn_food(width, height, snake, rng=None):
    rng = rng or random.Random()
    occupied = set(snake)
    free_cells = [
        (x, y)
        for y in range(height)
        for x in range(width)
        if (x, y) not in occupied
    ]
    if not free_cells:
        return None
    return rng.choice(free_cells)


# @desc Updates direction if next_dir is a valid cardinal direction and not the 180-degree opposite of current_dir.
# @out safe_dir: str - Validated heading ("UP"|"DOWN"|"LEFT"|"RIGHT")
# @group Tick Pipeline | Logic
# @example validate_direction("RIGHT", "UP") => "UP"
# @example validate_direction("RIGHT", "LEFT") => "RIGHT"
# @example validate_direction("UP", "DIAGONAL") => "UP"
# @note Rejects 180-degree reversals and unrecognized inputs.
def validate_direction(current_dir, next_dir):
    if next_dir in DIRECTIONS and OPPOSITE[current_dir] != next_dir:
        safe_dir = next_dir
    else:
        safe_dir = current_dir
    return safe_dir


# @desc Translates the current head coordinate by resolved_dir and checks whether the target cell holds food.
# @out next_head: tuple[int, int] - Candidate next head coordinate (x, y)
# @out will_eat: bool - True if next_head matches food coordinate
# @group Tick Pipeline | Logic
# @example compute_next_head([(5,5),(4,5)], "RIGHT", (6,5)) => ((6,5), True)
# @example compute_next_head([(0,0),(1,0)], "LEFT", (3,3)) => ((-1,0), False)
def compute_next_head(snake, resolved_dir, food):
    dx, dy = DIRECTIONS[resolved_dir]
    hx, hy = snake[0]
    next_head = (hx + dx, hy + dy)
    will_eat = (next_head == food)
    return next_head, will_eat


# @desc Detects wall collisions and self-collisions. Excludes the vacating tail tip when will_eat is False.
# @out collided: bool - True if snake hits wall or itself
# @group Tick Pipeline | Logic
# @example detect_collision((6,5), [(5,5),(4,5)], False, 10, 10) => False
# @example detect_collision((-1,5), [(0,5),(1,5)], False, 10, 10) => True
# @note Moving into the vacating tail tip is safe when will_eat is False.
def detect_collision(next_head, snake, will_eat, width, height):
    nx, ny = next_head
    hit_wall = nx < 0 or nx >= width or ny < 0 or ny >= height
    body_to_check = snake if will_eat else snake[:-1]
    collided = hit_wall or (next_head in body_to_check)
    return collided


# @desc Applies the tick result: marks game over on collision, or advances snake, increments score, and respawns food if eaten.
# @out updated_state
# @group Tick Pipeline | State Update
# @color teal
# @example commit_state(state, "RIGHT", (6,5), True, False, rng) => {"snake":[(6,5),...], "score":1, "alive":True}
# @example commit_state(state, "RIGHT", (10,5), False, True, rng) => {**state, "alive":False}
# @note Eating the final free cell sets won=True and food=None.
def commit_state(state, resolved_dir, next_head, will_eat, collided, rng=None):
    if collided:
        updated_state = {**state, "direction": resolved_dir, "alive": False}
        return updated_state

    new_snake = [next_head] + (state["snake"] if will_eat else state["snake"][:-1])
    new_score = state["score"] + (1 if will_eat else 0)
    new_food = spawn_food(state["width"], state["height"], new_snake, rng) if will_eat else state["food"]
    won = will_eat and (new_food is None)
    updated_state = {
        **state,
        "snake": new_snake,
        "direction": resolved_dir,
        "food": new_food,
        "score": new_score,
        "alive": True,
        "won": won,
    }
    return updated_state


# @desc Advances the Snake game by one logical tick. Subsystem composing validate_direction, compute_next_head, detect_collision, and commit_state.
# @out next_state
# @group Game Loop | 10 Hz
# @color orange
# @example step_game(state, "RIGHT", rng) => {"snake":[(6,5),...], "score":1, "alive":True}
# @note If state["alive"] is False or state["won"] is True, returns state unchanged.
def step_game(state, next_dir=None, rng=None):
    if not state["alive"] or state["won"]:
        return state
    resolved_dir = validate_direction(state["direction"], next_dir)
    next_head, will_eat = compute_next_head(state["snake"], resolved_dir, state["food"])
    collided = detect_collision(next_head, state["snake"], will_eat, state["width"], state["height"])
    next_state = commit_state(state, resolved_dir, next_head, will_eat, collided, rng)
    return next_state


# @desc Converts the current game state into a bordered ASCII string for terminal output.
# @out ascii_frame: str - Multi-line bordered ASCII frame with score header
# @group Output | Display
# @color green
# @example render_ascii(state) => "Score: 0 | Dir: RIGHT\n+----+\n|...@|\n..."
# @note Appends "GAME OVER" when alive is False, or "YOU WIN!" when won is True.
def render_ascii(state):
    w, h = state["width"], state["height"]
    grid = [["." for _ in range(w)] for _ in range(h)]
    if state["food"] is not None:
        fx, fy = state["food"]
        grid[fy][fx] = "*"
    for idx, (sx, sy) in enumerate(state["snake"]):
        grid[sy][sx] = "@" if idx == 0 else "o"

    border = "+" + "-" * w + "+"
    lines = [f"Score: {state['score']} | Dir: {state['direction']}", border]
    for row in grid:
        lines.append("|" + "".join(row) + "|")
    lines.append(border)
    if state["won"]:
        lines.append("YOU WIN!")
    elif not state["alive"]:
        lines.append("GAME OVER")
    ascii_frame = "\n".join(lines)
    return ascii_frame


# @desc Reads a keyboard command ('w','a','s','d','q') and maps it to a cardinal direction string or None.
# @in raw_key: str - Keyboard key ('w'|'a'|'s'|'d'|'q')
# @out dir_cmd: str | None - Mapped cardinal direction or None
# @group Input | Terminal
# @color blue
# @example read_player_input("w") => "UP"
# @example read_player_input("x") => None
# @note Unknown keys return None so the snake keeps its current direction.
def read_player_input(raw_key):
    key_map = {"w": "UP", "s": "DOWN", "a": "LEFT", "d": "RIGHT"}
    dir_cmd = key_map.get(raw_key.strip().lower())
    return dir_cmd


# @desc Top-level Python Snake game loop: initializes state, then repeatedly reads input, steps the game (with state feedback loop), and renders ASCII frames.
# @entry
# @example python snake_game.py --demo => runs deterministic demo ticks and prints ASCII frames
# @edge User enters 'q' => exits loop cleanly with code 0
def main(argv=None):
    argv = argv or sys.argv[1:]
    state = create_game(12, 8, seed=7)
    rng = random.Random(7)
    demo_keys = ["d", "d", "s", "s", "a", "a", "w", "d"] if "--demo" in argv else None
    step_idx = 0

    while state["alive"] and not state["won"]:
        raw_key = demo_keys[step_idx] if demo_keys is not None else input("Move (w/a/s/d/q): ")
        if raw_key.strip().lower() == "q":
            break
        next_dir = read_player_input(raw_key)
        state = step_game(state, next_dir, rng)
        frame = render_ascii(state)
        print(frame)
        step_idx += 1
        if demo_keys is not None and step_idx >= len(demo_keys):
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
