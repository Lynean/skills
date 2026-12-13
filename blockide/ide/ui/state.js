// BlockIDE UI — Shared State Store & Theme/Persistence Helpers

// @desc Creates the shared UI state object holding active project, AST analysis, navigation breadcrumbs, block positions, zoom level, verification badges, and open side-editor tabs.
// @out uiState: Object - Centralized mutable IDE UI state
// @writes uiState: initialize UI state
// @group State | Store
// @color purple
// @example createUiState() => { zoomLevel: 1, activeTabIdx: 0, navStack: [], openEditorTabs: [] }
function createUiState() {
  const uiState = {
    projects: {},
    currentProjectId: null,
    currentAnalysis: null,
    currentGraph: null,
    currentLocalPaths: null,
    currentWorkspaceTabs: [],
    activeTabIdx: 0,
    navStack: [],
    layoutCols: [],
    nodePositions: {},
    nodeElements: {},
    openSignalKey: null,
    hoveredNodeId: null,
    lastTracedFns: [],
    blockVerifyResults: {},
    zoomLevel: 1.0,
    panX: 0,
    panY: 0,
    viewMode: "dataflow",
    expandedGroups: {},
    selectedBlockContext: null,
    openEditorTabs: [],
    activeEditorPath: null,
    langPacksByExt: {},
    browseCurDir: "",
    browseParentDir: "",
  };
  return uiState;
}

// @desc Escapes HTML special characters (&, <, >) for safe DOM/SVG rendering.
// @in raw: string - Unescaped text
// @out safeHtml: string - HTML-escaped string
// @group State | Utils
// @example escHtml("a < b & c") => "a &lt; b &amp; c"
// @example escHtml("plain") => "plain"
function escHtml(raw) {
  const safeHtml = String(raw).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  return safeHtml;
}

// @desc Creates an SVG element with attributes and optional text content.
// @in tag: string - SVG tag name (path, rect, text, marker, defs)
// @in attrs: Object - Key/value SVG attributes
// @in text: string|null - Optional textContent
// @out el: SVGElement - Constructed SVG DOM node
// @group State | Utils
function makeSvgEl(tag, attrs = {}, text = null) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
  if (text !== null) el.textContent = text;
  return el;
}

// @desc Returns true when dark theme is currently active on document.body.
// @out isDark: boolean - True if body has class theme-dark
// @group State | Theme
function isDarkTheme() {
  const isDark = typeof document !== "undefined" && document.body.classList.contains("theme-dark");
  return isDark;
}

// @desc Applies light or dark theme, persists preference to localStorage, and updates the theme toggle button label.
// @in uiState: Object - Shared IDE state
// @in theme: string - "light" or "dark"
// @out appliedTheme: string - Active theme name
// @reads uiState: check active graph for redraw
// @group State | Theme
// @color purple
// @example applyUiTheme(uiState, "dark") => "dark"
function applyUiTheme(uiState, theme) {
  const dark = theme === "dark";
  const appliedTheme = dark ? "dark" : "light";
  if (typeof document !== "undefined") {
    document.body.classList.toggle("theme-dark", dark);
    const btn = document.getElementById("btnTheme");
    if (btn) btn.textContent = dark ? "Theme: Dark" : "Theme: Light";
  }
  try { localStorage.setItem("blockide_theme", appliedTheme); } catch {}
  if (uiState && uiState.currentGraph && typeof renderGraphPipeline === "function") {
    renderGraphPipeline(uiState, uiState.currentGraph.id);
  }
  return appliedTheme;
}

// @desc Loads saved dragged block offsets from localStorage for the active project and graph scope.
// @in uiState: Object - Shared IDE state
// @in graphId: string - Active subsystem/function scope ID
// @out savedOffsets: Object - Map of nodeId -> { dx, dy }
// @reads uiState: read currentProjectId
// @group State | Persistence
function loadSavedOffsets(uiState, graphId) {
  let savedOffsets = {};
  try {
    const key = `blockide_layout_${uiState.currentProjectId}_${graphId}`;
    savedOffsets = JSON.parse(localStorage.getItem(key) || "{}");
  } catch {
    savedOffsets = {};
  }
  return savedOffsets;
}

// @desc Persists manual dragged block offsets (dx, dy) to localStorage for the current graph scope.
// @in uiState: Object - Shared IDE state
// @out savedCount: number - Number of customized node offsets saved
// @reads uiState: read nodePositions
// @group State | Persistence
function saveNodeOffsets(uiState) {
  if (!uiState.currentGraph) return 0;
  const out = {};
  let savedCount = 0;
  Object.entries(uiState.nodePositions).forEach(([nid, p]) => {
    if (p.dx || p.dy) {
      out[nid] = { dx: p.dx, dy: p.dy };
      savedCount += 1;
    }
  });
  try {
    const key = `blockide_layout_${uiState.currentProjectId}_${uiState.currentGraph.id}`;
    localStorage.setItem(key, JSON.stringify(out));
  } catch {}
  return savedCount;
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { createUiState, escHtml, isDarkTheme, applyUiTheme, loadSavedOffsets, saveNodeOffsets };
}
