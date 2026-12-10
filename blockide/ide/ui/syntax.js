// BlockIDE UI — VS Code Syntax Highlighter, Dynamic Language Packs & Signal Schema Lookup

const COLOR_PRESETS_LIGHT = {
  blue:   { border: "#2563eb", bg: "#eff6ff", strip: "#dbeafe", text: "#1d4ed8" },
  green:  { border: "#059669", bg: "#ecfdf5", strip: "#d1fae5", text: "#047857" },
  orange: { border: "#ea580c", bg: "#fff7ed", strip: "#ffedd5", text: "#c2410c" },
  purple: { border: "#7c3aed", bg: "#f5f3ff", strip: "#ede9fe", text: "#6d28d9" },
  red:    { border: "#dc2626", bg: "#fef2f2", strip: "#fee2e2", text: "#b91c1c" },
  teal:   { border: "#0d9488", bg: "#f0fdfa", strip: "#ccfbf1", text: "#0f766e" },
  amber:  { border: "#d97706", bg: "#fffbeb", strip: "#fef3c7", text: "#b45309" },
  slate:  { border: "#334155", bg: "#f8fafc", strip: "#e2e8f0", text: "#334155" },
};

const COLOR_PRESETS_DARK = {
  blue:   { border: "#3b82f6", bg: "#0f1c2e", strip: "#172554", text: "#93c5fd" },
  green:  { border: "#10b981", bg: "#0b221a", strip: "#064e3b", text: "#6ee7b7" },
  orange: { border: "#f97316", bg: "#21140d", strip: "#431407", text: "#fdba74" },
  purple: { border: "#a78bfa", bg: "#1c132b", strip: "#2e1065", text: "#ddd6fe" },
  red:    { border: "#ef4444", bg: "#261214", strip: "#450a0a", text: "#fca5a5" },
  teal:   { border: "#14b8a6", bg: "#0c2222", strip: "#134e4a", text: "#5eead4" },
  amber:  { border: "#f59e0b", bg: "#231a0c", strip: "#451a03", text: "#fcd34d" },
  slate:  { border: "#64748b", bg: "#111827", strip: "#1e293b", text: "#cbd5e1" },
};

const DEFAULT_CTRL_WORDS = new Set([
  "if", "elif", "else", "for", "while", "return", "break", "continue", "try", "except",
  "finally", "catch", "throw", "raise", "with", "as", "import", "from", "switch", "case", "await",
]);
const DEFAULT_DECL_WORDS = new Set([
  "def", "class", "function", "const", "let", "var", "async", "static", "typedef", "struct",
  "enum", "void", "bool", "int", "float", "double", "char", "unsigned", "signed", "sizeof",
  "True", "False", "None", "true", "false", "null", "NULL", "self", "this", "in", "not", "and", "or", "is",
]);
const DEFAULT_TYPE_WORDS = new Set([
  "uint8_t", "uint16_t", "uint32_t", "uint64_t", "int8_t", "int16_t", "int32_t",
  "size_t", "str", "dict", "list", "tuple", "set", "Tensor", "Module", "nn", "torch", "Math", "Set", "Object", "Array",
]);

// @desc Resolves a block's @color preset or custom CSS hex color for the current light/dark theme.
// @in rawColor: string|null - Color preset name or CSS hex
// @in dark: boolean - Whether dark theme is active
// @out palette: Object|null - { border, bg, strip, text }
// @group Syntax | Theme
// @example resolveBlockColor("blue", false) => { border: "#2563eb", bg: "#eff6ff", strip: "#dbeafe", text: "#1d4ed8" }
// @example resolveBlockColor(null, false) => null
function resolveBlockColor(rawColor, dark = false) {
  if (!rawColor) return null;
  const key = rawColor.trim().toLowerCase();
  const map = dark ? COLOR_PRESETS_DARK : COLOR_PRESETS_LIGHT;
  if (map[key]) {
    const palette = map[key];
    return palette;
  }
  const base = dark ? "#0f172a" : "white";
  const palette = {
    border: rawColor.trim(),
    bg: `color-mix(in srgb, ${rawColor.trim()} 12%, ${base})`,
    strip: `color-mix(in srgb, ${rawColor.trim()} 22%, ${base})`,
    text: rawColor.trim(),
  };
  return palette;
}

// @desc Fetches declarative language packs from /api/languages and registers their syntax tokens and custom-code dropdown entries into uiState.
// @in uiState: Object - Shared IDE state
// @out packCount: number - Number of loaded language packs
// @writes uiState: register langPacksByExt
// @group Syntax | Language Packs
// @color purple
// @note Restores saved light/dark theme preference from localStorage on startup.
async function initThemeAndPacks(uiState) {
  try {
    const savedTheme = localStorage.getItem("blockide_theme");
    if (savedTheme === "dark" && typeof document !== "undefined") {
      document.body.classList.add("theme-dark");
      const btn = document.getElementById("btnTheme");
      if (btn) btn.textContent = "Theme: Dark";
    }
  } catch {}

  let packCount = 0;
  try {
    const res = await fetch("/api/languages");
    const data = await res.json();
    if (data.ok && data.languages) {
      const customSel = typeof document !== "undefined" ? document.getElementById("customLang") : null;
      Object.values(data.languages).forEach((pack) => {
        const h = pack.highlight || {};
        const entry = {
          commentPrefix: pack.commentPrefix || "//",
          ctrl: new Set(h.ctrl || []),
          decl: new Set(h.decl || []),
          types: new Set(h.types || []),
        };
        (pack.extensions || []).forEach((ext) => {
          uiState.langPacksByExt[ext.toLowerCase()] = entry;
        });
        if (customSel && !Array.from(customSel.options).some((o) => o.value === pack.id)) {
          const opt = document.createElement("option");
          opt.value = pack.id;
          opt.textContent = pack.name || pack.id;
          customSel.appendChild(opt);
        }
        packCount += 1;
      });
    }
  } catch {}
  return packCount;
}

// @desc Tokenizes a single line of source code into VS Code Dark+ highlighted HTML spans using built-in or dynamic language pack rules.
// @in line: string - Single line of code
// @in fileName: string - File name for extension/language lookup
// @in langPacksByExt: Object - Loaded language packs keyed by extension
// @out highlightedHtml: string - HTML with .tok-* spans
// @group Syntax | Highlighter
// @color teal
// @example highlightCodeLine("return 42", "app.py", {}) => "<span class=\"tok-ctrl\">return</span> <span class=\"tok-num\">42</span>"
function highlightCodeLine(line, fileName = "", langPacksByExt = {}) {
  const _esc = typeof escHtml === "function" ? escHtml : (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const extMatch = fileName.match(/(\.[A-Za-z0-9_]+)$/);
  const pack = extMatch ? langPacksByExt[extMatch[1].toLowerCase()] : null;
  const isPy = /\.py$/i.test(fileName) || (pack && pack.commentPrefix === "#");
  const ctrlSet = pack ? pack.ctrl : DEFAULT_CTRL_WORDS;
  const declSet = pack ? pack.decl : DEFAULT_DECL_WORDS;
  const typeSet = pack ? pack.types : DEFAULT_TYPE_WORDS;
  const tokens = [];
  let i = 0;
  const n = line.length;

  while (i < n) {
    const ch = line[i];
    if (isPy && ch === "#") {
      tokens.push(`<span class="tok-cmt">${_esc(line.slice(i))}</span>`);
      break;
    }
    if (!isPy && ch === "/" && line[i + 1] === "/") {
      tokens.push(`<span class="tok-cmt">${_esc(line.slice(i))}</span>`);
      break;
    }
    if (!isPy && ch === "/" && line[i + 1] === "*") {
      const end = line.indexOf("*/", i + 2);
      const seg = end === -1 ? line.slice(i) : line.slice(i, end + 2);
      tokens.push(`<span class="tok-cmt">${_esc(seg)}</span>`);
      i += seg.length;
      continue;
    }
    if (!isPy && ch === "#" && /^\s*$/.test(line.slice(0, i))) {
      const m = line.slice(i).match(/^#[A-Za-z_]\w*/);
      if (m) {
        tokens.push(`<span class="tok-prep">${_esc(m[0])}</span>`);
        i += m[0].length;
        continue;
      }
    }
    if (ch === '"' || ch === "'" || (!isPy && ch === "`")) {
      const quote = ch;
      let j = i + 1;
      while (j < n && line[j] !== quote) {
        if (line[j] === "\\") j += 2;
        else j++;
      }
      const seg = line.slice(i, Math.min(n, j + 1));
      tokens.push(`<span class="tok-str">${_esc(seg)}</span>`);
      i += seg.length;
      continue;
    }
    if (/[0-9]/.test(ch) && (i === 0 || !/[A-Za-z0-9_]/.test(line[i - 1]))) {
      const m = line.slice(i).match(/^(?:0x[0-9a-fA-F]+[uUlL]*|\d+(?:\.\d+)?[fFuUlL]*)/);
      if (m) {
        tokens.push(`<span class="tok-num">${_esc(m[0])}</span>`);
        i += m[0].length;
        continue;
      }
    }
    if (/[A-Za-z_]/.test(ch)) {
      const m = line.slice(i).match(/^[A-Za-z_]\w*/);
      const word = m[0];
      const nextCh = line[i + word.length];
      if (ctrlSet.has(word)) {
        tokens.push(`<span class="tok-ctrl">${_esc(word)}</span>`);
      } else if (declSet.has(word)) {
        tokens.push(`<span class="tok-kw">${_esc(word)}</span>`);
      } else if (typeSet.has(word) || /^[A-Z][A-Za-z0-9_]*$/.test(word)) {
        tokens.push(`<span class="tok-type">${_esc(word)}</span>`);
      } else if (nextCh === "(") {
        tokens.push(`<span class="tok-fn">${_esc(word)}</span>`);
      } else {
        tokens.push(_esc(word));
      }
      i += word.length;
      continue;
    }
    tokens.push(_esc(ch));
    i++;
  }
  const highlightedHtml = tokens.join("");
  return highlightedHtml;
}

// @desc Looks up the data type, struct/dict fields, or live Web Snake runtime values for any clicked signal pin.
// @in uiState: Object - Shared IDE state
// @in rawLabel: string - Signal label or "src -> dst" mapping
// @in liveSnakeState: Object|null - Optional live Web Snake runtime state
// @out schema: Object - { type: string, fields: Array<{name?, value}> }
// @reads uiState: read currentAnalysis.schemas
// @group Syntax | Schemas
// @example lookupSignalSchema({ currentAnalysis: { schemas: {} } }, "12 → width", null) => { type: "Constant -> Parameter", fields: [{ name: "width", value: "12" }] }
function lookupSignalSchema(uiState, rawLabel, liveSnakeState = null) {
  const schemas = (uiState.currentAnalysis && uiState.currentAnalysis.schemas) || {};
  const clean = String(rawLabel).replace(/\s*\(.*?\)\s*$/, "").trim();

  const buildLiveSnake = () => ({
    type: "Live Runtime Object (WebSnakeState)",
    fields: [
      { name: "cols x rows", value: `${liveSnakeState.cols} x ${liveSnakeState.rows}` },
      { name: "snake[0] (head)", value: JSON.stringify(liveSnakeState.snake[0]) },
      { name: "snake.length", value: String(liveSnakeState.snake.length) },
      { name: "direction", value: `"${liveSnakeState.direction}"` },
      { name: "inputQueue", value: JSON.stringify(liveSnakeState.inputQueue) },
      { name: "food", value: JSON.stringify(liveSnakeState.food) },
      { name: "score / high", value: `${liveSnakeState.score} / ${liveSnakeState.highScore}` },
      { name: "speedMs", value: `${liveSnakeState.speedMs} ms` },
      { name: "alive / won", value: `${liveSnakeState.alive} / ${liveSnakeState.won}` },
      { name: "tickCount", value: String(liveSnakeState.tickCount) },
    ],
  });

  if (clean.includes("→")) {
    const [lhs, rhs] = clean.split("→").map((s) => s.trim());
    if (/^(?:0x[0-9a-fA-F]+u?|\d+|true|false|".*"|'.*')$/.test(lhs)) {
      const schema = { type: "Constant -> Parameter", fields: [{ name: rhs, value: lhs }] };
      return schema;
    }
    const candidates = [rhs, rhs.split(".")[0], lhs, lhs.split(".")[0]];
    if (uiState.currentProjectId === "web_snake" && liveSnakeState && candidates.some((c) => c === "state" || c === "nextState")) {
      const schema = buildLiveSnake();
      return schema;
    }
    for (const key of candidates) {
      if (schemas[key]) {
        const schema = schemas[key];
        return schema;
      }
    }
    const schema = {
      type: "Value",
      fields: [{ value: `Signal "${rhs || lhs}" — add @out ${lhs}: <type> - <desc> in comments to document its type.` }],
    };
    return schema;
  }

  const base = clean.split(".")[0];
  if (uiState.currentProjectId === "web_snake" && liveSnakeState && (base === "state" || base === "nextState")) {
    const schema = buildLiveSnake();
    return schema;
  }
  if (schemas[clean]) {
    const schema = schemas[clean];
    return schema;
  }
  if (schemas[base]) {
    const schema = schemas[base];
    return schema;
  }
  const schema = {
    type: "Inferred Parameter / Value",
    fields: [{ value: `Add @out ${base}: <type> - <desc> or @in ${base}: <type> - <desc> in comments to specify its type.` }],
  };
  return schema;
}

// @desc Splits a block's source code into logical notebook-like cells wherever an inline `@cell <description>` comment appears.
// @in code: string - Raw function source code
// @in startLine: number - 1-based starting line number in the file
// @out cells: Array<Object> - Ordered list of cells (empty array if no @cell markers are present)
// @group Syntax | Cells
// @example splitCodeIntoCells("def f():\n  # @cell Init\n  x = 1", 10) => [{ isPreamble: true, ... }, { index: 1, desc: "Init", startLine: 11, endLine: 12, lines: [{ ln: 12, text: "  x = 1" }] }]
function splitCodeIntoCells(code, startLine = 1) {
  const rawLines = String(code || "").split("\n");
  const cellPat = /^\s*(?:\/\/|#|\/\*|--)\s*@cell\b[:\s-]*(.*)$/i;
  const hasCell = rawLines.some((l) => cellPat.test(l));
  if (!hasCell) {
    const cells = [];
    return cells;
  }

  const cells = [];
  let current = null;
  let cellIdx = 0;
  const preambleLines = [];

  rawLines.forEach((text, i) => {
    const ln = startLine + i;
    const m = text.match(cellPat);
    if (m) {
      if (!current && preambleLines.some((p) => p.text.trim().length > 0)) {
        cells.push({
          index: 0,
          isPreamble: true,
          desc: "Signature",
          startLine: preambleLines[0].ln,
          endLine: preambleLines[preambleLines.length - 1].ln,
          lines: preambleLines.slice(),
        });
      }
      cellIdx++;
      const desc = (m[1] || "").replace(/\*\/\s*$/, "").trim() || `Step ${cellIdx}`;
      current = {
        index: cellIdx,
        isPreamble: false,
        desc,
        startLine: ln,
        endLine: ln,
        lines: [],
      };
      cells.push(current);
    } else if (current) {
      current.lines.push({ ln, text });
      current.endLine = ln;
    } else {
      preambleLines.push({ ln, text });
    }
  });

  // Trim trailing blank lines inside each cell for clean visual cards
  cells.forEach((c) => {
    while (c.lines.length > 1 && c.lines[c.lines.length - 1].text.trim() === "") {
      c.lines.pop();
    }
    if (c.lines.length) c.endLine = c.lines[c.lines.length - 1].ln;
  });

  return cells;
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { resolveBlockColor, initThemeAndPacks, highlightCodeLine, lookupSignalSchema, splitCodeIntoCells };
}
