// Web Snake Game Engine — Dataflow-structured for Hybrid AST Auto-Wiring

const WEB_DIRS = {
  UP: { x: 0, y: -1 },
  DOWN: { x: 0, y: 1 },
  LEFT: { x: -1, y: 0 },
  RIGHT: { x: 1, y: 0 },
};

const WEB_OPPOSITE = {
  UP: "DOWN",
  DOWN: "UP",
  LEFT: "RIGHT",
  RIGHT: "LEFT",
};

// @desc Creates the initial Snake board state with a 3-segment snake centered horizontally, an empty input queue, and initial food.
// @out initState
// @group Setup | Init
// @example createWebSnake(10, 10) => snake=[{5,5},{4,5},{3,5}], dir="RIGHT", score=0, alive=true
// @example createWebSnake(5, 5) => snake=[{2,2},{1,2},{0,2}], dir="RIGHT", alive=true
// @note Minimum board 5x5 keeps the 3-segment snake inside [0..4] with food outside the snake.
function createWebSnake(cols = 18, rows = 14, randFn = Math.random) {
  const cx = Math.floor(cols / 2);
  const cy = Math.floor(rows / 2);
  const snake = [
    { x: cx, y: cy },
    { x: cx - 1, y: cy },
    { x: cx - 2, y: cy },
  ];
  const food = spawnWebFood(cols, rows, snake, randFn);
  return {
    cols,
    rows,
    snake,
    direction: "RIGHT",
    inputQueue: [],
    food,
    score: 0,
    highScore: 0,
    speedMs: 140,
    alive: true,
    won: false,
    tickCount: 0,
  };
}

// @desc Buffers up to 2 valid direction changes so rapid sequential turns execute cleanly across consecutive ticks without 180-deg suicide.
// @in dir: string - Requested direction ("UP"|"DOWN"|"LEFT"|"RIGHT")
// @out accepted: boolean - True if direction was queued
// @trigger on keydown (WASD / Arrows)
// @group Input | Keyboard Buffer
// @color blue
// @example queueDirection(state, "UP") => true (inputQueue=["UP"])
// @example queueDirection(state, "LEFT") => false (180-deg reversal rejected)
// @note Caps inputQueue at length 2 to prevent sluggish input lag.
function queueDirection(state, dir) {
  let accepted = false;
  if (!WEB_DIRS[dir] || state.inputQueue.length >= 2) return accepted;
  const lastDir =
    state.inputQueue.length > 0
      ? state.inputQueue[state.inputQueue.length - 1]
      : state.direction;
  if (dir === lastDir || WEB_OPPOSITE[lastDir] === dir) return accepted;
  state.inputQueue.push(dir);
  accepted = true;
  return accepted;
}

// @desc Collects all unoccupied grid cells and selects one uniformly using randFn. Returns null if the board is full.
// @example 4x4 grid with 3 snake cells => returns one of 13 free cells
// @edge Full 2x2 grid (4 occupied cells) => returns null
function spawnWebFood(cols, rows, snake, randFn = Math.random) {
  const occupied = new Set(snake.map((p) => `${p.x},${p.y}`));
  const free = [];
  for (let y = 0; y < rows; y++) {
    for (let x = 0; x < cols; x++) {
      if (!occupied.has(`${x},${y}`)) free.push({ x, y });
    }
  }
  if (free.length === 0) return null;
  const idx = Math.floor(randFn() * free.length) % free.length;
  return free[idx];
}

// @desc Pops the oldest buffered direction from inputQueue if available, otherwise keeps the current heading.
// @out activeDir: string - Active heading ("UP"|"DOWN"|"LEFT"|"RIGHT")
// @group Tick Pipeline | Control
// @example dequeueDirection(["UP","LEFT"], "RIGHT") => "UP"
// @example dequeueDirection([], "RIGHT") => "RIGHT"
// @note Mutates inputQueue via shift() when non-empty.
function dequeueDirection(inputQueue, direction) {
  const activeDir = inputQueue.length > 0 ? inputQueue.shift() : direction;
  return activeDir;
}

// @desc Adds the active direction vector to the snake head and tests whether it lands on the current food cell.
// @out nextHead: {x: number, y: number} - Candidate head coordinate
// @out willEat: boolean - True if nextHead lands on food
// @group Tick Pipeline | Kinematics
// @example predictNextHead([{x:5,y:5}], "RIGHT", {x:6,y:5}) => { nextHead:{x:6,y:5}, willEat:true }
// @example predictNextHead([{x:5,y:5}], "RIGHT", null) => { nextHead:{x:6,y:5}, willEat:false }
function predictNextHead(snake, activeDir, food) {
  const delta = WEB_DIRS[activeDir];
  const head = snake[0];
  const nextHead = { x: head.x + delta.x, y: head.y + delta.y };
  const willEat = Boolean(food && nextHead.x === food.x && nextHead.y === food.y);
  return { nextHead, willEat };
}

// @desc Checks if nextHead leaves grid bounds or overlaps any body segment (ignoring the vacating tail when not eating).
// @out collided: boolean - True if out of bounds or hits snake body
// @group Tick Pipeline | Physics
// @color red
// @example detectWebCollision({x:18,y:5}, snake, false, 18, 14) => true
// @example detectWebCollision({x:6,y:5}, snake, false, 18, 14) => false
// @note Moving into the vacating tail cell is safe when willEat is false.
function detectWebCollision(nextHead, snake, willEat, cols, rows) {
  const outOfBounds =
    nextHead.x < 0 || nextHead.x >= cols || nextHead.y < 0 || nextHead.y >= rows;
  const checkLen = willEat ? snake.length : snake.length - 1;
  let collided = outOfBounds;
  for (let i = 0; i < checkLen; i++) {
    if (snake[i].x === nextHead.x && snake[i].y === nextHead.y) {
      collided = true;
      break;
    }
  }
  return collided;
}

// @desc Finalizes tick: ends game on collision, or advances snake, updates score/highScore, speeds up per apple, and respawns food.
// @out nextState
// @group Tick Pipeline | State Update
// @example applyWebUpdate(state, "RIGHT", {x:6,y:5}, true, false, Math.random) => state (score+1, speedMs=136)
// @example applyWebUpdate(state, "RIGHT", {x:18,y:5}, false, true, Math.random) => state (alive=false)
// @note Speed cap is clamped at 65ms minimum.
function applyWebUpdate(state, activeDir, nextHead, willEat, collided, randFn) {
  state.direction = activeDir;
  state.tickCount += 1;
  if (collided) {
    state.alive = false;
    return state;
  }
  state.snake.unshift(nextHead);
  if (willEat) {
    state.score += 1;
    if (state.score > state.highScore) state.highScore = state.score;
    state.speedMs = Math.max(65, 140 - state.score * 4);
    state.food = spawnWebFood(state.cols, state.rows, state.snake, randFn);
    if (!state.food) state.won = true;
  } else {
    state.snake.pop();
  }
  const nextState = state;
  return nextState;
}

// @desc Advances the Web Snake simulation by one tick through 4 wired sub-blocks: dequeueDirection -> predictNextHead -> detectWebCollision -> applyWebUpdate.
// @out nextState
// @group Game Loop | 7-15 Hz
// @color orange
// @example stepWebSnake(state, Math.random) => updated state (tickCount+1)
// @note Returns state unchanged immediately when alive=false or won=true.
function stepWebSnake(state, randFn = Math.random, onTrace = null) {
  const trace = (id) => { if (typeof onTrace === "function") onTrace(id); };
  if (!state.alive || state.won) return state;
  trace("stepWebSnake");

  trace("dequeueDirection");
  const activeDir = dequeueDirection(state.inputQueue, state.direction);

  trace("predictNextHead");
  const { nextHead, willEat } = predictNextHead(state.snake, activeDir, state.food);

  trace("detectWebCollision");
  const collided = detectWebCollision(nextHead, state.snake, willEat, state.cols, state.rows);

  trace("applyWebUpdate");
  const nextState = applyWebUpdate(state, activeDir, nextHead, willEat, collided, randFn);
  return nextState;
}

// @desc Draws the dark grid background, food orb, snake segments, and Game Over / Victory overlay to HTML5 Canvas.
// @in ctx: CanvasRenderingContext2D - 360x280 HTML5 2D canvas context
// @out rendered: boolean - True if frame was drawn
// @group Output | Canvas 2D
// @color green
// @example renderWebSnake(ctx, state, 20) => true (draws 360x280 frame)
// @example renderWebSnake(null, state, 20) => false
// @note Safely returns false in headless Node tests when ctx is null.
function renderWebSnake(ctx, state, cellSize = 20) {
  if (!ctx) return false;
  const w = state.cols * cellSize;
  const h = state.rows * cellSize;

  ctx.fillStyle = "#0f172a";
  ctx.fillRect(0, 0, w, h);

  ctx.strokeStyle = "rgba(148, 163, 184, 0.08)";
  ctx.lineWidth = 1;
  for (let x = 0; x <= state.cols; x++) {
    ctx.beginPath();
    ctx.moveTo(x * cellSize, 0);
    ctx.lineTo(x * cellSize, h);
    ctx.stroke();
  }
  for (let y = 0; y <= state.rows; y++) {
    ctx.beginPath();
    ctx.moveTo(0, y * cellSize);
    ctx.lineTo(w, y * cellSize);
    ctx.stroke();
  }

  if (state.food) {
    const fx = state.food.x * cellSize + cellSize / 2;
    const fy = state.food.y * cellSize + cellSize / 2;
    ctx.fillStyle = "#f43f5e";
    ctx.beginPath();
    ctx.arc(fx, fy, cellSize * 0.36, 0, Math.PI * 2);
    ctx.fill();
  }

  state.snake.forEach((seg, idx) => {
    const pad = idx === 0 ? 1 : 2;
    ctx.fillStyle = idx === 0 ? "#34d399" : idx % 2 === 0 ? "#10b981" : "#059669";
    ctx.fillRect(
      seg.x * cellSize + pad,
      seg.y * cellSize + pad,
      cellSize - pad * 2,
      cellSize - pad * 2
    );
  });

  if (!state.alive || state.won) {
    ctx.fillStyle = "rgba(15, 23, 42, 0.72)";
    ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = state.won ? "#34d399" : "#fb7185";
    ctx.font = "bold 20px system-ui, sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(state.won ? "YOU WIN!" : "GAME OVER", w / 2, h / 2 - 4);
    ctx.fillStyle = "#cbd5e1";
    ctx.font = "13px system-ui, sans-serif";
    ctx.fillText(`Score: ${state.score} — Press Restart`, w / 2, h / 2 + 18);
  }
  const rendered = true;
  return rendered;
}

// @desc Top-level Web Snake application flow: initializes state, buffers keyboard input, steps simulation (state feedback loop), and renders to Canvas.
// @entry
// @example runWebFrame(state, keyDir, ctx) => queues input -> steps tick -> renders canvas
// @edge No keyboard input (keyDir=null) => skips queue, continues current heading
function runWebFrame(state, keyDir, ctx, randFn = Math.random, onTrace = null) {
  const accepted = queueDirection(state, keyDir);
  const nextState = stepWebSnake(state, randFn, onTrace);
  const rendered = renderWebSnake(ctx, nextState, 20);
  return { nextState, accepted, rendered };
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    createWebSnake,
    queueDirection,
    spawnWebFood,
    dequeueDirection,
    predictNextHead,
    detectWebCollision,
    applyWebUpdate,
    stepWebSnake,
    renderWebSnake,
    runWebFrame,
  };
}
if (typeof window !== "undefined") {
  window.WebSnake = {
    createWebSnake,
    queueDirection,
    spawnWebFood,
    dequeueDirection,
    predictNextHead,
    detectWebCollision,
    applyWebUpdate,
    stepWebSnake,
    renderWebSnake,
    runWebFrame,
  };
}
