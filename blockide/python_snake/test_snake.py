#!/usr/bin/env python3
"""Sandbox verification suite for python_snake/snake_game.py.
Verifies every @example and @edge case defined in the block metadata comments.
"""
import random
from snake_game import create_game, spawn_food, step_game, render_ascii


def run_all_tests():
    # 1. py_init_state example & edge
    s = create_game(10, 10, seed=42)
    assert s["snake"] == [(5, 5), (4, 5), (3, 5)], f"Unexpected initial snake: {s['snake']}"
    assert s["direction"] == "RIGHT"
    assert s["score"] == 0 and s["alive"] is True
    assert s["food"] not in s["snake"]

    s_min = create_game(5, 5, seed=1)
    assert all(0 <= x < 5 and 0 <= y < 5 for x, y in s_min["snake"])
    assert s_min["food"] not in s_min["snake"]

    # 2. py_spawn_food example & edge
    f = spawn_food(4, 4, [(0, 0), (1, 0)], random.Random(0))
    assert f is not None and f not in [(0, 0), (1, 0)]
    full_board = [(x, y) for y in range(2) for x in range(2)]
    assert spawn_food(2, 2, full_board, random.Random(0)) is None

    # 3. py_validate_dir: normal turn, 180-deg rejection, unknown key
    s2 = step_game(s, "UP", rng=random.Random(1))
    assert s2["direction"] == "UP" and s2["snake"][0] == (5, 4)

    s_rev = step_game(s, "LEFT", rng=random.Random(1))
    assert s_rev["direction"] == "RIGHT" and s_rev["snake"][0] == (6, 5)

    s_unk = step_game(s2, "DIAGONAL", rng=random.Random(1))
    assert s_unk["direction"] == "UP"

    # 4. py_compute_head & py_commit_state: eating food grows snake & increases score
    eat_state = {
        "width": 10, "height": 10,
        "snake": [(5, 5), (4, 5), (3, 5)],
        "direction": "RIGHT",
        "food": (6, 5),
        "score": 0, "alive": True, "won": False,
    }
    after_eat = step_game(eat_state, "RIGHT", rng=random.Random(99))
    assert after_eat["snake"][0] == (6, 5)
    assert len(after_eat["snake"]) == 4
    assert after_eat["score"] == 1
    assert after_eat["food"] != (6, 5)

    # 5. py_check_collision: wall collision
    wall_state = {
        "width": 10, "height": 10,
        "snake": [(9, 5), (8, 5), (7, 5)],
        "direction": "RIGHT",
        "food": (0, 0),
        "score": 0, "alive": True, "won": False,
    }
    dead = step_game(wall_state, "RIGHT")
    assert dead["alive"] is False
    # Dead state stays unchanged on next tick
    assert step_game(dead, "UP") == dead

    # 6. Edge case: moving into vacating tail cell (not eating) is SAFE
    tail_chase = {
        "width": 6, "height": 6,
        "snake": [(2, 2), (3, 2), (3, 3), (2, 3)],
        "direction": "UP",
        "food": (0, 0),
        "score": 1, "alive": True, "won": False,
    }
    # Head (2,2) moving DOWN -> (2,3) which is tail! Wait: UP->DOWN is opposite, so set direction LEFT
    tail_chase["direction"] = "LEFT"
    chased = step_game(tail_chase, "DOWN")
    assert chased["alive"] is True and chased["snake"][0] == (2, 3)

    # 7. Edge case: winning by eating the last free cell on a 2x2 board
    win_state = {
        "width": 2, "height": 2,
        "snake": [(0, 0), (0, 1), (1, 1)],
        "direction": "UP",
        "food": (1, 0),
        "score": 0, "alive": True, "won": False,
    }
    won = step_game(win_state, "RIGHT")
    assert won["won"] is True and won["food"] is None and won["score"] == 1

    # 8. py_render_ascii example & game over banner
    frame = render_ascii(dead)
    assert "GAME OVER" in frame and "@" in frame

    print("ALL 8 PYTHON SNAKE SANDBOX TESTS PASSED!")


if __name__ == "__main__":
    run_all_tests()
