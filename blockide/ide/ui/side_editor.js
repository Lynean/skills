// BlockIDE UI — Resizable Multi-Tab Right-Side Code Editor Pane

// @desc Syncs the right-side editor line-number gutter and live syntax-highlighted overlay with the active textarea.
// @in editorTextarea: HTMLTextAreaElement - Code textarea
// @in editorGutter: HTMLElement - Line-number gutter element
// @in fileName: string - Active file name for language token selection
// @in langPacksByExt: Object - Loaded declarative language packs
// @out lineCount: number - Total line count rendered
// @group Side Editor | View
function syncEditorGutter(editorTextarea, editorGutter, fileName = "", langPacksByExt = {}) {
  const lines = editorTextarea.value.split("\n");
  const lineCount = lines.length;
  const nums = [];
  for (let i = 1; i <= lineCount; i++) nums.push(i);
  editorGutter.textContent = nums.join("\n");
  editorGutter.scrollTop = editorTextarea.scrollTop;
  const pre = typeof document !== "undefined" ? document.getElementById("editorHighlightPre") : null;
  if (pre && typeof highlightCodeLine === "function") {
    pre.innerHTML = lines.map((l) => highlightCodeLine(l, fileName, langPacksByExt)).join("\n") + "\n";
    pre.scrollTop = editorTextarea.scrollTop;
    pre.scrollLeft = editorTextarea.scrollLeft;
  }
  return lineCount;
}

// @desc Scrolls the side editor to the target block's line range and selects those exact lines.
// @in editorTextarea: HTMLTextAreaElement - Code textarea
// @in editorGutter: HTMLElement - Line-number gutter
// @in startLine: number - 1-based start line of block comments/code
// @in endLine: number - 1-based end line of block
// @out startOffset: number - Character offset selected
// @group Side Editor | Navigation
function scrollSideEditorToBlock(editorTextarea, editorGutter, startLine, endLine) {
  const text = editorTextarea.value;
  const lines = text.split("\n");
  let startOffset = 0;
  for (let i = 0; i < Math.min(startLine - 1, lines.length); i++) startOffset += lines[i].length + 1;
  let endOffset = startOffset;
  for (let i = startLine - 1; i < Math.min(endLine || startLine, lines.length); i++) endOffset += lines[i].length + 1;
  const targetScroll = Math.max(0, (startLine - 4) * 20);
  editorTextarea.focus({ preventScroll: true });
  editorTextarea.setSelectionRange(startOffset, Math.min(text.length, endOffset), "backward");
  editorTextarea.scrollTop = targetScroll;
  editorGutter.scrollTop = targetScroll;
  const pre = typeof document !== "undefined" ? document.getElementById("editorHighlightPre") : null;
  if (pre) { pre.scrollTop = targetScroll; pre.scrollLeft = editorTextarea.scrollLeft; }
  if (typeof requestAnimationFrame === "function") {
    requestAnimationFrame(() => {
      editorTextarea.scrollTop = targetScroll;
      editorGutter.scrollTop = targetScroll;
      if (pre) { pre.scrollTop = targetScroll; pre.scrollLeft = editorTextarea.scrollLeft; }
    });
  }
  return startOffset;
}

// @desc Renders the multi-file tab strip inside the right-side editor pane with dirty indicators (*) and close buttons.
// @in uiState: Object - Shared IDE state
// @out tabCount: number - Number of open editor tabs
// @reads uiState: read openEditorTabs and activeEditorPath
// @group Side Editor | Tabs
function renderSideEditorTabs(uiState) {
  const tabsEl = document.getElementById("editorTabs");
  tabsEl.innerHTML = uiState.openEditorTabs.map((t) =>
    `<div class="ed-tab ${t.path === uiState.activeEditorPath ? "active" : ""}" data-path="${escHtml(t.path)}">
      <span>${escHtml(t.name)}${t.dirty ? " *" : ""}</span>
      <span class="ed-tab-close" data-close="${escHtml(t.path)}">x</span>
    </div>`
  ).join("");

  tabsEl.querySelectorAll(".ed-tab").forEach((el) => {
    el.addEventListener("click", (e) => {
      const closePath = e.target.getAttribute("data-close");
      if (closePath) {
        e.stopPropagation();
        closeSideEditorTab(uiState, closePath);
        return;
      }
      switchSideEditorTab(uiState, el.dataset.path);
    });
  });
  const tabCount = uiState.openEditorTabs.length;
  return tabCount;
}

// @desc Activates an already-open file tab in the right-side editor and refreshes its textarea and line gutter.
// @in uiState: Object - Shared IDE state
// @in filePath: string - Absolute file path of tab to activate
// @writes uiState: set activeEditorPath
// @group Side Editor | Tabs
function switchSideEditorTab(uiState, filePath) {
  const tab = uiState.openEditorTabs.find((t) => t.path === filePath);
  if (!tab) return;
  uiState.activeEditorPath = tab.path;
  document.getElementById("editorPathLabel").textContent = tab.path;
  const ta = document.getElementById("editorTextarea");
  ta.value = tab.content;
  syncEditorGutter(ta, document.getElementById("editorGutter"), tab.name, uiState.langPacksByExt);
  renderSideEditorTabs(uiState);
}

// @desc Closes one file tab in the right-side editor, hiding the pane completely if it was the last open tab.
// @in uiState: Object - Shared IDE state
// @in filePath: string - File path to close
// @writes uiState: remove tab from openEditorTabs
// @group Side Editor | Tabs
function closeSideEditorTab(uiState, filePath) {
  const idx = uiState.openEditorTabs.findIndex((t) => t.path === filePath);
  if (idx === -1) return;
  uiState.openEditorTabs.splice(idx, 1);
  if (uiState.openEditorTabs.length === 0) {
    uiState.activeEditorPath = null;
    document.getElementById("codePane").classList.remove("visible");
    document.getElementById("editorResizer").classList.remove("visible");
    setTimeout(() => renderMinimap(uiState), 50);
    return;
  }
  if (uiState.activeEditorPath === filePath) {
    switchSideEditorTab(uiState, uiState.openEditorTabs[Math.max(0, idx - 1)].path);
  } else {
    renderSideEditorTabs(uiState);
  }
}

// @desc Opens a file in the right-side editor (reusing its tab if already open) and scrolls straight to the target block's lines.
// @in uiState: Object - Shared IDE state
// @in filePath: string - Absolute local file path
// @in fileName: string - Display basename
// @in startLine: number - Block start line
// @in endLine: number - Block end line
// @out openedPath: string - Active file path in side editor
// @writes uiState: push tab into openEditorTabs
// @group Side Editor | IO
// @color teal
async function openFileInSideEditor(uiState, filePath, fileName, startLine = 1, endLine = 1) {
  document.getElementById("codePane").classList.add("visible");
  document.getElementById("editorResizer").classList.add("visible");
  let tab = uiState.openEditorTabs.find((t) => t.path === filePath);
  if (!tab) {
    const res = await fetch(`/api/read-file?path=${encodeURIComponent(filePath)}`);
    const data = await res.json();
    if (!data.ok) { alert("Could not read file: " + data.error); return ""; }
    tab = { path: data.path, name: data.name || fileName, content: data.content, dirty: false };
    uiState.openEditorTabs.push(tab);
  }
  switchSideEditorTab(uiState, tab.path);
  setTimeout(() => {
    scrollSideEditorToBlock(document.getElementById("editorTextarea"), document.getElementById("editorGutter"), startLine, endLine);
    renderMinimap(uiState);
  }, 20);
  const openedPath = tab.path;
  return openedPath;
}

// @desc Saves the active side-editor file to local disk via /api/write-file and triggers an immediate diagram refresh.
// @in uiState: Object - Shared IDE state
// @out saved: boolean - True on successful disk write
// @reads uiState: read activeEditorPath and openEditorTabs
// @group Side Editor | IO
// @color green
async function saveSideEditorFile(uiState) {
  const tab = uiState.openEditorTabs.find((t) => t.path === uiState.activeEditorPath);
  if (!tab) return false;
  const btn = document.getElementById("btnEditorSave");
  btn.textContent = "Saving...";
  const res = await fetch("/api/write-file", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ filePath: tab.path, content: tab.content }),
  });
  const data = await res.json();
  btn.textContent = "Save File (Ctrl+S)";
  if (!data.ok) { alert("Save failed: " + data.error); return false; }
  tab.dirty = false;
  renderSideEditorTabs(uiState);
  await refreshActiveGraphFromDisk(uiState, `Saved ${tab.name} and refreshed diagram.`);
  const saved = true;
  return saved;
}

// @desc Wires the resizable vertical splitter, Ctrl+S save shortcut, and textarea input/scroll listeners for the side editor pane.
// @in uiState: Object - Shared IDE state
// @out editorReady: boolean - True once side editor listeners are bound
// @writes uiState: bind editor tab mutations
// @trigger Ctrl+S / drag splitter
// @group Side Editor | Setup
// @color teal
function initSideEditor(uiState) {
  const ta = document.getElementById("editorTextarea");
  const gutter = document.getElementById("editorGutter");
  const resizer = document.getElementById("editorResizer");
  const pane = document.getElementById("codePane");

  ta.addEventListener("input", () => {
    const tab = uiState.openEditorTabs.find((t) => t.path === uiState.activeEditorPath);
    if (tab) { tab.content = ta.value; tab.dirty = true; renderSideEditorTabs(uiState); }
    syncEditorGutter(ta, gutter, tab ? tab.name : "", uiState.langPacksByExt);
  });
  ta.addEventListener("scroll", () => {
    gutter.scrollTop = ta.scrollTop;
    const pre = document.getElementById("editorHighlightPre");
    if (pre) { pre.scrollTop = ta.scrollTop; pre.scrollLeft = ta.scrollLeft; }
  });
  ta.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      saveSideEditorFile(uiState);
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f") {
      e.preventDefault();
      openFindBar();
    }
  });

  // In-file Find bar (Ctrl+F / Next / Prev / Esc)
  const findBar = document.getElementById("editorFindBar");
  const findInput = document.getElementById("editorFindInput");
  const findCount = document.getElementById("editorFindCount");
  let findMatches = [];
  let findIdx = -1;

  const computeMatches = () => {
    const q = (findInput ? findInput.value : "").toLowerCase();
    findMatches = [];
    if (q) {
      const hay = ta.value.toLowerCase();
      let pos = 0;
      while ((pos = hay.indexOf(q, pos)) !== -1) {
        findMatches.push({ start: pos, end: pos + q.length });
        pos += Math.max(1, q.length);
      }
    }
    if (findCount) findCount.textContent = findMatches.length ? `${Math.max(1, findIdx + 1)} / ${findMatches.length}` : "0 / 0";
  };

  const jumpToMatch = (dir = 1) => {
    computeMatches();
    if (!findMatches.length) return;
    findIdx = (findIdx + dir + findMatches.length) % findMatches.length;
    const m = findMatches[findIdx];
    const lineNum = ta.value.slice(0, m.start).split("\n").length;
    const targetScroll = Math.max(0, (lineNum - 5) * 20);
    ta.focus({ preventScroll: true });
    ta.setSelectionRange(m.start, m.end);
    ta.scrollTop = targetScroll;
    gutter.scrollTop = targetScroll;
    const pre = document.getElementById("editorHighlightPre");
    if (pre) { pre.scrollTop = targetScroll; pre.scrollLeft = ta.scrollLeft; }
    if (findCount) findCount.textContent = `${findIdx + 1} / ${findMatches.length}`;
  };

  const openFindBar = () => {
    if (!findBar || !findInput) return;
    findBar.classList.add("open");
    const sel = ta.value.slice(ta.selectionStart, ta.selectionEnd);
    if (sel && !sel.includes("\n") && sel.length <= 60) findInput.value = sel;
    findIdx = -1;
    computeMatches();
    findInput.focus();
    findInput.select();
  };

  const btnFind = document.getElementById("btnEditorFind");
  if (btnFind) btnFind.addEventListener("click", openFindBar);
  if (findInput) {
    findInput.addEventListener("input", () => { findIdx = -1; computeMatches(); });
    findInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); jumpToMatch(e.shiftKey ? -1 : 1); }
      else if (e.key === "Escape") { findBar.classList.remove("open"); ta.focus(); }
    });
  }
  const btnPrev = document.getElementById("btnEditorFindPrev");
  const btnNext = document.getElementById("btnEditorFindNext");
  const btnFindClose = document.getElementById("btnEditorFindClose");
  if (btnPrev) btnPrev.addEventListener("click", () => jumpToMatch(-1));
  if (btnNext) btnNext.addEventListener("click", () => jumpToMatch(1));
  if (btnFindClose) btnFindClose.addEventListener("click", () => { findBar.classList.remove("open"); ta.focus(); });
  document.getElementById("btnEditorSave").addEventListener("click", () => saveSideEditorFile(uiState));
  document.getElementById("btnEditorClose").addEventListener("click", () => {
    pane.classList.remove("visible");
    resizer.classList.remove("visible");
    setTimeout(() => renderMinimap(uiState), 50);
  });

  let resizing = false;
  resizer.addEventListener("pointerdown", (e) => { e.preventDefault(); resizing = true; resizer.classList.add("active"); });
  window.addEventListener("pointermove", (e) => {
    if (!resizing) return;
    pane.style.width = `${Math.max(280, Math.min(window.innerWidth * 0.75, window.innerWidth - e.clientX))}px`;
  });
  window.addEventListener("pointerup", () => {
    if (resizing) { resizing = false; resizer.classList.remove("active"); renderMinimap(uiState); }
  });
  const editorReady = true;
  return editorReady;
}
