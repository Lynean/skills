import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { createUiState, escHtml } = require("./state.js");
const { resolveBlockColor, highlightCodeLine, lookupSignalSchema, splitCodeIntoCells } = require("./syntax.js");
const { computeTopologicalCols, splitPinPair, findFreePinY } = require("./layout.js");

// 1. state.js
const ui = createUiState();
assert.equal(ui.zoomLevel, 1.0);
assert.equal(escHtml("a < b & c"), "a &lt; b &amp; c");

// 2. syntax.js
const blue = resolveBlockColor("blue", false);
assert.equal(blue.border, "#2563eb");
const hl = highlightCodeLine("return 42", "app.py", {});
assert.ok(hl.includes("tok-ctrl") && hl.includes("tok-num"));
const constSchema = lookupSignalSchema({ currentAnalysis: { schemas: {} } }, "12 → width", null);
assert.equal(constSchema.type, "Constant -> Parameter");
assert.equal(constSchema.fields[0].name, "width");
const cells = splitCodeIntoCells("function run() {\n  // @cell Creating a game instance\n  const g = 1;\n  // @cell Returning result\n  return g;\n}", 10);
assert.equal(cells.length, 3);
assert.equal(cells[0].isPreamble, true);
assert.equal(cells[1].desc, "Creating a game instance");
assert.equal(cells[1].lines[0].ln, 12);
assert.equal(cells[2].desc, "Returning result");
assert.equal(splitCodeIntoCells("function plain() { return 1; }", 1).length, 0);

// 3. layout.js
const cols = computeTopologicalCols([{ id: "a" }, { id: "b" }, { id: "c" }], [{ from: "a", to: "b" }, { from: "b", to: "c" }]);
assert.equal(cols.length, 3);
assert.deepEqual(splitPinPair("game_dict → state"), { outName: "game_dict", inName: "state", full: "game_dict → state" });
const placed = [];
const y1 = findFreePinY(100, 100, 60, "pin-out", placed, []);
const y2 = findFreePinY(100, 100, 60, "pin-out", placed, []);
assert.notEqual(y1, y2, "Second overlapping pin must be nudged to a collision-free Y");

console.log("ALL 7 BLOCK-IDE UI MODULE SANDBOX TESTS PASSED!");
