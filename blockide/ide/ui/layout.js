// BlockIDE UI — Topological Layout, Multi-Block Auto-Reflow, Pin Collision Avoidance & Minimap

// @desc Assigns each node in a dataflow graph to its longest-path topological column (left-to-right).
// @in nodes: Array<Object> - Graph nodes
// @in forwardEdges: Array<Object> - Non-feedback, non-store directed edges
// @out layoutCols: Array<Array<Object>> - Nodes bucketed by column index
// @group Layout | Topology
// @color blue
// @example computeTopologicalCols([{id:"a"},{id:"b"}], [{from:"a",to:"b"}]) => [[{id:"a"}],[{id:"b"}]]
function computeTopologicalCols(nodes, forwardEdges) {
  const colOf = {};
  nodes.forEach((n) => { colOf[n.id] = 0; });
  for (let iter = 0; iter < nodes.length + 2; iter++) {
    let changed = false;
    forwardEdges.forEach((e) => {
      if (colOf[e.to] <= colOf[e.from]) {
        colOf[e.to] = colOf[e.from] + 1;
        changed = true;
      }
    });
    if (!changed) break;
  }
  const layoutCols = [];
  nodes.forEach((n) => {
    const c = colOf[n.id];
    if (!layoutCols[c]) layoutCols[c] = [];
    layoutCols[c].push(n);
  });
  // Keep nodes sharing the same @group contiguous, and spread tall columns horizontally across the canvas
  const MAX_PER_COL = 3;
  const spreadCols = [];
  layoutCols.forEach((colNodes) => {
    if (!colNodes || !colNodes.length) return;
    if (colNodes.length >= 2) {
      const groupOrder = new Map();
      colNodes.forEach((n, idx) => {
        const key = n.group || `__ungrouped_${idx}`;
        if (!groupOrder.has(key)) groupOrder.set(key, groupOrder.size);
      });
      colNodes.sort((a, b) => {
        const ga = a.group ? groupOrder.get(a.group) : groupOrder.get(`__ungrouped_${colNodes.indexOf(a)}`);
        const gb = b.group ? groupOrder.get(b.group) : groupOrder.get(`__ungrouped_${colNodes.indexOf(b)}`);
        return ga - gb;
      });
    }
    if (colNodes.length <= MAX_PER_COL) {
      spreadCols.push(colNodes);
      return;
    }
    // Bucket contiguous @group runs so we spread horizontally without tearing a @group apart unnecessarily
    const chunks = [];
    colNodes.forEach((n) => {
      const last = chunks[chunks.length - 1];
      if (last && n.group && last[0].group === n.group && last.length < MAX_PER_COL + 1) {
        last.push(n);
      } else {
        chunks.push([n]);
      }
    });
    let curBucket = [];
    chunks.forEach((chunk) => {
      if (curBucket.length > 0 && curBucket.length + chunk.length > MAX_PER_COL) {
        spreadCols.push(curBucket);
        curBucket = [];
      }
      curBucket.push(...chunk);
    });
    if (curBucket.length) spreadCols.push(curBucket);
  });
  return spreadCols;
}

// @desc Splits a "src -> dst" signal string into separate output-pin and input-pin names.
// @in rawSig: string - Raw wire label
// @out pinPair: Object - { outName, inName, full }
// @group Layout | Pins
// @example splitPinPair("game_dict → state") => { outName: "game_dict", inName: "state", full: "game_dict → state" }
// @example splitPinPair("logits") => { outName: "logits", inName: "logits", full: "logits" }
function splitPinPair(rawSig) {
  const suffixMatch = rawSig.match(/\s*(\([^)]+\))\s*$/);
  const clean = suffixMatch ? rawSig.slice(0, suffixMatch.index).trim() : rawSig.trim();
  if (clean.includes("→")) {
    const [outName, inName] = clean.split("→").map((s) => s.trim());
    const pinPair = { outName, inName, full: rawSig };
    return pinPair;
  }
  const pinPair = { outName: clean, inName: clean, full: rawSig };
  return pinPair;
}

// @desc Finds a collision-free vertical Y coordinate for a pin group so it never overlaps previously placed pins or block boxes.
// @in x: number - Anchor X coordinate
// @in y: number - Desired anchor Y coordinate
// @in estW: number - Estimated pixel width of the pin group
// @in alignCls: string - Alignment class ("pin-out"|"pin-in"|"pin-top"|"pin-bot")
// @in placedPins: Array<Object> - Already-placed pin bounding boxes (mutated with chosen box)
// @in blockBounds: Array<Object> - Block bounding boxes to avoid
// @out safeY: number - Collision-free Y coordinate
// @group Layout | Pins
function findFreePinY(x, y, estW, alignCls, placedPins, blockBounds) {
  const h = 18;
  const overlap = (a, b) => !(a.x2 <= b.x1 || a.x1 >= b.x2 || a.y2 <= b.y1 || a.y1 >= b.y2);
  const makeRect = (cx, cy) => {
    let x1 = cx - estW / 2;
    let y1 = cy - h / 2;
    if (alignCls === "pin-out") { x1 = cx; y1 = cy - h - 2; }
    else if (alignCls === "pin-in") { x1 = cx - estW; y1 = cy - h - 2; }
    else if (alignCls === "pin-top") { x1 = cx - estW / 2; y1 = cy - h - 3; }
    else if (alignCls === "pin-bot") { x1 = cx - estW / 2; y1 = cy + 3; }
    return { x1: x1 - 3, y1: y1 - 1, x2: x1 + estW + 3, y2: y1 + h + 1 };
  };

  const offsets = [];
  if (alignCls === "pin-top") {
    for (let k = 0; k < 24; k++) offsets.push(-k * 24);
  } else if (alignCls === "pin-bot") {
    for (let k = 0; k < 12; k++) offsets.push(k * 24);
  } else {
    // Keep horizontal wire labels tightly anchored to their own wire (above first, then just below)
    offsets.push(0, 20, -22, 42, -44);
  }
  for (const dy of offsets) {
    const cy = Math.max(22, y + dy);
    const cand = makeRect(x, cy);
    if (!placedPins.some((r) => overlap(cand, r)) && !blockBounds.some((r) => overlap(cand, r))) {
      placedPins.push(cand);
      const safeY = cy;
      return safeY;
    }
  }
  for (const dy of offsets) {
    const cy = Math.max(22, y + dy);
    const cand = makeRect(x, cy);
    if (!placedPins.some((r) => overlap(cand, r))) {
      placedPins.push(cand);
      const safeY = cy;
      return safeY;
    }
  }
  placedPins.push(makeRect(x, y));
  const safeY = y;
  return safeY;
}

// @desc Measures actual expanded/compact block dimensions, dynamically spaces columns and rows so expanding multiple blocks pushes neighbors apart cleanly, and positions the bottom Global State bus row.
// @in uiState: Object - Shared IDE state
// @out boxes: Object - Map of nodeId -> { x, y, w, h, col, isStore }
// @writes uiState: update nodePositions
// @reads uiState: read layoutCols, nodeElements, currentGraph
// @group Layout | Reflow
// @color blue
function reflowBlockPositions(uiState) {
  const graph = uiState.currentGraph;
  const layoutCols = uiState.layoutCols;
  if (!graph || !layoutCols.length) return {};

  const ROW_GAP = 104;
  const TOP_PAD = 120;
  const col0Ids = new Set((layoutCols[0] || []).map((n) => n.id));
  let maxEnvChars = 14;
  (graph.envInputs || []).forEach((ev) => {
    if (col0Ids.has(ev.to)) maxEnvChars = Math.max(maxEnvChars, (ev.label || "").length);
  });
  const LEFT_PAD = Math.max(240, Math.min(340, maxEnvChars * 7.5 + 90));

  const colOfNode = {};
  layoutCols.forEach((arr, cIdx) => (arr || []).forEach((n) => { colOfNode[n.id] = cIdx; }));
  const colGaps = layoutCols.map(() => 210);
  (graph.edges || []).forEach((e) => {
    if (e.feedback || e.storeRole) return;
    const c = colOfNode[e.from];
    if (c !== undefined) {
      const estW = (e.label || "").length * 7.2 + 110;
      colGaps[c] = Math.max(colGaps[c], Math.min(320, estW));
    }
  });

  const colWidths = layoutCols.map((colNodes) => {
    if (!colNodes || !colNodes.length) return 174;
    return Math.max(...colNodes.map((n) => (uiState.nodeElements[n.id] ? uiState.nodeElements[n.id].offsetWidth : 174)));
  });
  const colHeights = layoutCols.map((colNodes) => {
    if (!colNodes || !colNodes.length) return 0;
    let total = 0;
    colNodes.forEach((n, idx) => {
      total += uiState.nodeElements[n.id] ? uiState.nodeElements[n.id].offsetHeight : 76;
      if (idx < colNodes.length - 1) {
        const nextN = colNodes[idx + 1];
        const diffGroup = (n.group || "") !== (nextN.group || "");
        total += diffGroup ? ROW_GAP + 20 : ROW_GAP;
      }
    });
    return total;
  });
  const maxColH = Math.max(260, ...colHeights);

  let curX = LEFT_PAD;
  layoutCols.forEach((colNodes, cIdx) => {
    if (!colNodes) return;
    let curY = TOP_PAD + Math.max(0, (maxColH - colHeights[cIdx]) / 2);
    colNodes.forEach((n, idx) => {
      const el = uiState.nodeElements[n.id];
      const p = uiState.nodePositions[n.id];
      const h = el ? el.offsetHeight : 76;
      p.x = curX + (p.dx || 0);
      p.y = curY + (p.dy || 0);
      if (el) {
        el.style.left = `${p.x}px`;
        el.style.top = `${p.y}px`;
      }
      const nextN = colNodes[idx + 1];
      const diffGroup = nextN && (n.group || "") !== (nextN.group || "");
      curY += h + (diffGroup ? ROW_GAP + 20 : ROW_GAP);
    });
    curX += colWidths[cIdx] + (colGaps[cIdx] || 210);
  });

  const stores = graph.stores || [];
  if (stores.length) {
    const mainBottom = Math.max(
      260,
      ...graph.nodes.map((n) => uiState.nodePositions[n.id].y + (uiState.nodeElements[n.id] ? uiState.nodeElements[n.id].offsetHeight : 76))
    );
    const storeEdgeCounts = {};
    (graph.edges || []).forEach((e) => {
      if (!e.storeRole) return;
      const sid = e.storeRole === "write" ? e.to : e.from;
      storeEdgeCounts[sid] = (storeEdgeCounts[sid] || 0) + 1;
    });
    const storeY = mainBottom + 135;
    let sx = LEFT_PAD;
    stores.forEach((st) => {
      const el = uiState.nodeElements[st.id];
      const p = uiState.nodePositions[st.id];
      if (el && !el.classList.contains("expanded")) {
        el.style.minWidth = "205px";
      }
      const w = el ? el.offsetWidth : 205;
      p.x = sx + (p.dx || 0);
      p.y = storeY + (p.dy || 0);
      if (el) {
        el.style.left = `${p.x}px`;
        el.style.top = `${p.y}px`;
      }
      sx += w + 140;
    });
  }

  const boxes = {};
  const allIds = [...graph.nodes.map((n) => n.id), ...stores.map((s) => s.id)];
  allIds.forEach((id) => {
    const el = uiState.nodeElements[id];
    const p = uiState.nodePositions[id];
    boxes[id] = {
      x: p.x,
      y: p.y,
      w: el ? el.offsetWidth : 174,
      h: el ? el.offsetHeight : 76,
      col: p.col,
      isStore: Boolean(p.isStore),
    };
  });
  return boxes;
}

// @desc Draws the live bottom-right minimap showing scaled block rectangles and the current viewport frame.
// @in uiState: Object - Shared IDE state
// @out drawn: boolean - True when minimap canvas was updated
// @reads uiState: read nodePositions, nodeElements, zoomLevel
// @group Layout | Minimap
// @color teal
function renderMinimap(uiState) {
  if (typeof document === "undefined") return false;
  const mc = document.getElementById("minimapCanvas");
  if (!mc || !uiState.currentGraph) return false;
  const mctx = mc.getContext("2d");
  const scroll = document.getElementById("canvasScroll");
  const dark = typeof isDarkTheme === "function" && isDarkTheme();

  const z = uiState.zoomLevel || 1;
  const panX = uiState.panX || 0;
  const panY = uiState.panY || 0;
  const vx = -panX / z;
  const vy = -panY / z;
  const vw = (scroll ? scroll.clientWidth : 900) / z;
  const vh = (scroll ? scroll.clientHeight : 600) / z;

  let minX = vx, minY = vy, maxX = vx + vw, maxY = vy + vh;
  Object.entries(uiState.nodePositions).forEach(([id, p]) => {
    const el = uiState.nodeElements[id];
    if (!el) return;
    minX = Math.min(minX, p.x - 40);
    minY = Math.min(minY, p.y - 40);
    maxX = Math.max(maxX, p.x + el.offsetWidth + 40);
    maxY = Math.max(maxY, p.y + el.offsetHeight + 40);
  });
  const worldW = Math.max(400, maxX - minX);
  const worldH = Math.max(300, maxY - minY);
  const scale = Math.min((mc.width - 10) / worldW, (mc.height - 10) / worldH);
  const ox = 5 - minX * scale;
  const oy = 5 - minY * scale;

  mctx.clearRect(0, 0, mc.width, mc.height);
  mctx.fillStyle = dark ? "#0b1120" : "#f1f5f9";
  mctx.fillRect(0, 0, mc.width, mc.height);

  Object.entries(uiState.nodePositions).forEach(([id, p]) => {
    const el = uiState.nodeElements[id];
    if (!el) return;
    const w = Math.max(4, el.offsetWidth * scale);
    const h = Math.max(3, el.offsetHeight * scale);
    mctx.fillStyle = p.isStore ? "#0284c7" : el.classList.contains("subsystem") ? "#ea580c" : el.classList.contains("library") ? "#64748b" : "#0ea5e9";
    mctx.fillRect(ox + p.x * scale, oy + p.y * scale, w, h);
  });

  mctx.strokeStyle = dark ? "#f8fafc" : "#0f172a";
  mctx.lineWidth = 1.2;
  mctx.strokeRect(ox + vx * scale, oy + vy * scale, vw * scale, vh * scale);
  const drawn = true;
  return drawn;
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { computeTopologicalCols, splitPinPair, findFreePinY, reflowBlockPositions, renderMinimap };
}
