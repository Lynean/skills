// BlockIDE UI — Workspace Tabs, Local Disk Browser, Breadcrumbs, Ctrl+K Search, Zoom/Pan, Verify & Live Web Snake

// @desc Renders the clickable subsystem breadcrumb trail (e.g. Main > Step Game) above the canvas.
// @in uiState: Object - Shared IDE state
// @out depth: number - Current navigation stack depth
// @reads uiState: read navStack and currentAnalysis
// @group Workspace | Navigation
function renderBreadcrumbs(uiState) {
  const bc = document.getElementById("breadcrumbs");
  bc.innerHTML = "";
  uiState.navStack.forEach((gid, idx) => {
    if (idx > 0) {
      const sep = document.createElement("span");
      sep.textContent = ">";
      sep.style.color = "var(--chrome-muted)";
      bc.appendChild(sep);
    }
    const fn = uiState.currentAnalysis && uiState.currentAnalysis.functions[gid];
    const span = document.createElement("span");
    span.className = `crumb ${idx === uiState.navStack.length - 1 ? "current" : ""}`;
    span.textContent = fn ? `${fn.title} (${gid})` : gid;
    if (idx < uiState.navStack.length - 1) {
      span.addEventListener("click", () => {
        uiState.navStack = uiState.navStack.slice(0, idx + 1);
        renderBreadcrumbs(uiState);
        renderGraphPipeline(uiState, gid);
      });
    }
    bc.appendChild(span);
  });
  const ioBar = document.getElementById("scopeIoBar");
  const inspectBtn = document.getElementById("btnInspectScope");
  if (ioBar) {
    ioBar.innerHTML = "";
    const activeGid = uiState.navStack[uiState.navStack.length - 1];
    const activeFn = activeGid && uiState.currentAnalysis && uiState.currentAnalysis.functions[activeGid];
    if (activeFn) {
      const params = activeFn.params || [];
      const outs = activeFn.outs || [];
      const ioDocs = activeFn.ioDocs || {};
      const parts = [];
      if (params.length) {
        parts.push(`<span class="scope-tag">IN</span>`);
        params.forEach((p) => {
          const clean = String(p).split("=")[0].split(":")[0].trim();
          const doc = ioDocs[clean];
          const tip = doc ? `${doc.type}${doc.desc ? " - " + doc.desc : ""}` : p;
          parts.push(`<span class="scope-pill in" title="${escHtml(tip)}">${escHtml(p)}</span>`);
        });
      }
      if (outs.length) {
        parts.push(`<span class="scope-tag" style="margin-left:4px;">OUT</span>`);
        outs.forEach((o) => {
          const doc = ioDocs[o];
          const tip = doc ? `${doc.type}${doc.desc ? " - " + doc.desc : ""}` : o;
          parts.push(`<span class="scope-pill out" title="${escHtml(tip)}">${escHtml(o)}</span>`);
        });
      }
      ioBar.innerHTML = parts.join("");
      if (inspectBtn) {
        if (activeFn.filePath) {
          inspectBtn.style.display = "inline-block";
          inspectBtn.onclick = () => openFileInSideEditor(uiState, activeFn.filePath, activeFn.file, activeFn.metaStartLine || activeFn.startLine, activeFn.endLine);
        } else {
          inspectBtn.style.display = "none";
        }
      }
    } else if (inspectBtn) {
      inspectBtn.style.display = "none";
    }
  }
  const depth = uiState.navStack.length;
  return depth;
}

// @desc Renders multi-project workspace tabs when opening a folder with .blockide.json, multiple subfolders, or multiple @entry pipelines.
// @in uiState: Object - Shared IDE state
// @out tabCount: number - Visible workspace tab count
// @reads uiState: read currentWorkspaceTabs and activeTabIdx
// @group Workspace | Tabs
function renderWorkspaceTabs(uiState) {
  const bar = document.getElementById("projectTabs");
  if (!uiState.currentWorkspaceTabs || uiState.currentWorkspaceTabs.length <= 1) {
    bar.classList.remove("visible");
    bar.innerHTML = "";
    return 0;
  }
  bar.classList.add("visible");
  bar.innerHTML = uiState.currentWorkspaceTabs.map((t, idx) => {
    const meta = t.fileCount ? `${t.lang || "code"} · ${t.fileCount}f` : (t.lang || "");
    const metaHtml = meta ? ` <span style="opacity:0.65;font-size:10px;">(${escHtml(meta)})</span>` : "";
    return `<div class="ptab ${idx === uiState.activeTabIdx ? "active" : ""}" data-tidx="${idx}">${escHtml(t.name)}${metaHtml}</div>`;
  }).join("");
  bar.querySelectorAll(".ptab").forEach((el) => {
    el.addEventListener("click", () => activateWorkspaceTab(uiState, Number(el.dataset.tidx)));
  });
  const tabCount = uiState.currentWorkspaceTabs.length;
  return tabCount;
}

// @desc Activates a specific workspace tab (loading lazy monorepo subfolders on demand) and renders its entry dataflow graph on the single canvas.
// @in uiState: Object - Shared IDE state
// @in idx: number - Zero-based tab index
// @writes uiState: set activeTabIdx, currentAnalysis, navStack
// @group Workspace | Tabs
async function activateWorkspaceTab(uiState, idx, opts = {}) {
  const tab = uiState.currentWorkspaceTabs[idx];
  if (!tab) return;
  const preserveView = !!opts.preserveView;
  uiState.activeTabIdx = idx;
  uiState.currentProjectId = `local_${tab.id}`;
  renderWorkspaceTabs(uiState);

  if (tab.lazy && !tab.analysis) {
    const banner = document.getElementById("testBanner");
    if (banner) {
      banner.className = "test-banner";
      banner.textContent = `Analyzing ${tab.name}${tab.fileCount ? ` (${tab.fileCount} files)` : ""}...`;
    }
    const nl = document.getElementById("nodeLayer");
    const ll = document.getElementById("labelLayer");
    const svg = document.getElementById("wireSvg");
    if (nl) nl.innerHTML = `<div style="padding:36px;color:var(--chrome-muted);font-size:13px;">Analyzing <strong>${escHtml(tab.name)}</strong>${tab.fileCount ? ` (${tab.fileCount} files)` : ""}...</div>`;
    if (ll) ll.innerHTML = "";
    if (svg) svg.innerHTML = "";

    try {
      let data = null;
      if (tab.dirHandle) {
        const supportedExt = /\.(py|js|mjs|cjs|jsx|ts|tsx|c|h|cpp|cc|cxx|hpp|ino|rs|go|java)$/i;
        const ignoreDirSet = new Set(["node_modules", ".git", "__pycache__", "venv", ".venv", "dist", "build", ".idea", ".vscode"]);
        const filesPayload = [];
        const walkHandle = async (handle, prefix, topOnly) => {
          for await (const [name, entry] of handle.entries()) {
            if (filesPayload.length >= 250) return;
            if (entry.kind === "directory") {
              if (!topOnly && !ignoreDirSet.has(name) && !name.startsWith(".")) {
                await walkHandle(entry, prefix ? `${prefix}/${name}` : name, false);
              }
            } else if (entry.kind === "file" && supportedExt.test(name)) {
              const file = await entry.getFile();
              filesPayload.push({ name, path: prefix ? `${prefix}/${name}` : name, content: await file.text() });
            }
          }
        };
        await walkHandle(tab.dirHandle, "", !!tab.topLevelOnly);
        const res = await fetch("/api/analyze-files", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ files: filesPayload }),
        });
        data = await res.json();
      } else {
        const res = await fetch("/api/open-tab", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path: tab.path, topLevelOnly: !!tab.topLevelOnly, lang: tab.lang || "" }),
        });
        data = await res.json();
      }
      if (uiState.activeTabIdx !== idx) return; // User switched to another tab while loading
      if (!data || !data.ok) {
        if (banner) { banner.className = "test-banner fail"; banner.textContent = `Could not analyze ${tab.name}: ${(data && data.error) || "Unknown error"}`; }
        if (nl) nl.innerHTML = `<div style="padding:36px;color:#f87171;font-size:13px;">Could not analyze <strong>${escHtml(tab.name)}</strong>: ${escHtml((data && data.error) || "Unknown error")}</div>`;
        return;
      }
      tab.analysis = data.analysis;
      tab.entry = data.entry || (data.analysis && data.analysis.entry) || "";
      tab.lang = data.lang || tab.lang;
      tab.fileCount = data.fileCount || tab.fileCount;
      tab.lazy = false;
      if (banner) {
        banner.className = "test-banner pass";
        banner.textContent = `Loaded ${tab.name} (${tab.lang}, ${tab.fileCount} files) — ${uiState.currentWorkspaceTabs.length} module tabs available.`;
      }
    } catch (err) {
      if (uiState.activeTabIdx !== idx) return;
      if (banner) { banner.className = "test-banner fail"; banner.textContent = `Error loading ${tab.name}: ${err.message}`; }
      return;
    }
  }

  uiState.currentAnalysis = tab.analysis;
  uiState.viewMode = "dataflow";
  if (!preserveView) {
    uiState.navStack = [tab.entry || (tab.analysis && tab.analysis.entry)];
  }
  uiState.lastTracedFns = [];
  uiState.blockVerifyResults = {};
  const pCfg = (tab.analysis && tab.analysis.presetConfig) || null;
  const pBadge = document.getElementById("presetBadge");
  if (pBadge) {
    if (pCfg && pCfg.label) { pBadge.textContent = `Preset: ${pCfg.label}`; pBadge.style.display = "inline-block"; }
    else { pBadge.style.display = "none"; }
  }
  renderWorkspaceTabs(uiState);
  if (!preserveView) {
    document.getElementById("canvasScroll").scrollTo({ left: 0, top: 0 });
    renderBreadcrumbs(uiState);
    renderGraphPipeline(uiState, uiState.navStack[0]);
  }
}

// @desc Re-reads the active local folder/file or built-in project from disk while preserving active tab, breadcrumb scope, pan/zoom, and expanded blocks.
// @in uiState: Object - Shared IDE state
// @in statusMsg: string - Banner confirmation message
// @writes uiState: refresh currentAnalysis and currentWorkspaceTabs
// @group Workspace | Disk IO
async function refreshActiveGraphFromDisk(uiState, statusMsg) {
  const savedNav = [...(uiState.navStack || [])];
  const curScope = savedNav[savedNav.length - 1] || "";
  const curTab = uiState.activeTabIdx;
  const savedPanX = uiState.panX;
  const savedPanY = uiState.panY;
  const savedZoom = uiState.zoomLevel;
  const scrollEl = document.getElementById("canvasScroll");
  const savedScrollLeft = scrollEl ? scrollEl.scrollLeft : 0;
  const savedScrollTop = scrollEl ? scrollEl.scrollTop : 0;
  const expandedFns = new Set();
  Object.values(uiState.nodeElements || {}).forEach((card) => {
    if (card && card.classList.contains("expanded")) {
      if (card.dataset.fn) expandedFns.add(card.dataset.fn);
      if (card.dataset.nid) expandedFns.add(card.dataset.nid);
    }
  });

  const activeTabObj = uiState.currentWorkspaceTabs && uiState.currentWorkspaceTabs[curTab];
  if (activeTabObj && activeTabObj.path) {
    activeTabObj.analysis = null;
    activeTabObj.lazy = true;
    await activateWorkspaceTab(uiState, curTab, { preserveView: true });
  } else if (uiState.currentLocalPaths && uiState.currentLocalPaths.length) {
    const r2 = await fetch("/api/open-path", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ paths: uiState.currentLocalPaths }),
    });
    const d2 = await r2.json();
    if (d2.ok) {
      uiState.currentWorkspaceTabs = d2.tabs || [];
      await activateWorkspaceTab(uiState, Math.min(curTab, Math.max(0, uiState.currentWorkspaceTabs.length - 1)), { preserveView: true });
    }
  } else if (uiState.projects[uiState.currentProjectId]) {
    const r2 = await fetch("/api/projects");
    uiState.projects = await r2.json();
    uiState.currentAnalysis = uiState.projects[uiState.currentProjectId].analysis;
  }

  if (uiState.currentAnalysis) {
    const graphs = uiState.currentAnalysis.graphs || {};
    const validNav = savedNav.filter((gid) => graphs[gid]);
    const targetScope = graphs[curScope] ? curScope : (validNav[validNav.length - 1] || uiState.currentAnalysis.entry);
    uiState.navStack = validNav.length ? validNav : [targetScope];
    if (uiState.navStack[uiState.navStack.length - 1] !== targetScope) uiState.navStack.push(targetScope);
    renderBreadcrumbs(uiState);
    renderGraphPipeline(uiState, targetScope);

    // Re-expand any blocks that were open before reload
    if (expandedFns.size > 0) {
      let reopened = false;
      Object.values(uiState.nodeElements || {}).forEach((card) => {
        if (card && (expandedFns.has(card.dataset.fn) || expandedFns.has(card.dataset.nid))) {
          card.classList.add("expanded");
          const ch = card.querySelector(".exp-chevron");
          if (ch) ch.textContent = card.classList.contains("store") ? "hide" : "collapse";
          reopened = true;
        }
      });
      if (reopened) {
        const boxes = reflowBlockPositions(uiState);
        drawSignalWires(uiState, boxes);
      }
    }
    // Restore exact camera pan/zoom & scroll position
    uiState.panX = savedPanX;
    uiState.panY = savedPanY;
    uiState.zoomLevel = savedZoom;
    const stageWrap = document.getElementById("stageWrap");
    if (stageWrap) stageWrap.style.transform = `translate(${uiState.panX || 0}px, ${uiState.panY || 0}px) scale(${uiState.zoomLevel || 1})`;
    if (scrollEl) scrollEl.scrollTo({ left: savedScrollLeft, top: savedScrollTop });
  }

  const banner = document.getElementById("testBanner");
  banner.className = "test-banner pass";
  banner.textContent = statusMsg;
}

const RECENT_PROJECTS_KEY = "blockide_recent_projects_v1";

function loadRecentProjects() {
  try {
    const raw = localStorage.getItem(RECENT_PROJECTS_KEY);
    const arr = raw ? JSON.parse(raw) : [];
    return Array.isArray(arr) ? arr.filter((x) => x && x.path).slice(0, 5) : [];
  } catch {
    return [];
  }
}

function renderRecentProjectOptions(activePath = "") {
  const sel = document.getElementById("projectSelect");
  if (!sel) return;
  const old = sel.querySelector("#recentProjectsGroup");
  if (old) old.remove();
  const recents = loadRecentProjects();
  if (!recents.length) return;
  const grp = document.createElement("optgroup");
  grp.id = "recentProjectsGroup";
  grp.label = "Recent Projects";
  recents.forEach((r) => {
    const opt = document.createElement("option");
    opt.value = `__recent__::${r.path}`;
    opt.textContent = `${r.label} (Local)`;
    opt.title = r.path;
    grp.appendChild(opt);
  });
  const browseOpt = sel.querySelector('option[value="__browse_local__"]');
  if (browseOpt) sel.insertBefore(grp, browseOpt);
  else sel.appendChild(grp);
  if (activePath) sel.value = `__recent__::${activePath}`;
}

function saveRecentProject(pathStr, label) {
  if (!pathStr) return;
  const norm = pathStr.trim().toLowerCase().replace(/[\\/]+$/, "");
  const prev = loadRecentProjects().filter((x) => x.path.trim().toLowerCase().replace(/[\\/]+$/, "") !== norm);
  const next = [{ path: pathStr.trim(), label: label || pathStr.trim().split(/[\\/]/).pop() || "Local Folder" }, ...prev].slice(0, 5);
  try { localStorage.setItem(RECENT_PROJECTS_KEY, JSON.stringify(next)); } catch {}
  renderRecentProjectOptions(pathStr.trim());
}

// @desc Opens a local folder or file path directly from disk via /api/open-path and renders its workspace tabs & graph.
// @in uiState: Object - Shared IDE state
// @in pathStr: string - Local filesystem folder or file path
// @out opened: boolean - True if path analyzed and loaded
// @writes uiState: set currentLocalPaths and currentWorkspaceTabs
// @group Workspace | Disk IO
// @color blue
async function openLocalDiskPath(uiState, pathStr) {
  if (!pathStr || !pathStr.trim()) return false;
  const res = await fetch("/api/open-path", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path: pathStr.trim() }),
  });
  const data = await res.json();
  if (!data.ok) { alert("Could not open path: " + data.error); return false; }

  uiState.currentLocalPaths = data.paths;
  uiState.currentWorkspaceTabs = data.tabs || [{ id: data.label, name: data.label, lang: data.lang, fileCount: data.fileCount, entry: data.analysis.entry, analysis: data.analysis }];
  uiState.activeTabIdx = 0;
  const selEl = document.getElementById("projectSelect");
  const oldActive = selEl.querySelector('option[value="__active_local__"]');
  if (oldActive) oldActive.remove();
  saveRecentProject((data.paths && data.paths[0]) || pathStr.trim(), data.label || "Local Folder");
  document.getElementById("playPane").classList.remove("visible");
  document.getElementById("btnTogglePlay").style.display = "none";
  document.getElementById("btnReloadDisk").style.display = "inline-block";
  const banner = document.getElementById("testBanner");
  banner.className = "test-banner pass";
  const tabNote = uiState.currentWorkspaceTabs.length > 1 ? ` - ${uiState.currentWorkspaceTabs.length} project tabs (${data.source})` : "";
  banner.textContent = `Local Disk: ${data.paths.join(", ")}${tabNote} - read directly from disk.`;
  const defaultIdx = typeof data.defaultTabIdx === "number" ? data.defaultTabIdx : 0;
  await activateWorkspaceTab(uiState, defaultIdx);
  const opened = true;
  return opened;
}

// @desc Selects one of the built-in example projects from the Choose Project overlay or top-bar dropdown.
// @in uiState: Object - Shared IDE state
// @in pid: string - Built-in project ID
// @writes uiState: set currentProjectId, currentAnalysis, navStack
// @group Workspace | Projects
function selectBuiltInProject(uiState, pid) {
  const proj = uiState.projects[pid];
  if (!proj) return;
  uiState.currentProjectId = pid;
  uiState.currentLocalPaths = null;
  uiState.currentWorkspaceTabs = [];
  renderWorkspaceTabs(uiState);
  uiState.currentAnalysis = proj.analysis;
  uiState.navStack = [proj.analysis.entry];
  uiState.lastTracedFns = [];
  uiState.blockVerifyResults = {};
  const pCfg = (proj.analysis && proj.analysis.presetConfig) || null;
  uiState.viewMode = "dataflow";
  const pBadge = document.getElementById("presetBadge");
  if (pBadge) {
    if (pCfg && pCfg.label) { pBadge.textContent = `Preset: ${pCfg.label}`; pBadge.style.display = "inline-block"; }
    else { pBadge.style.display = "none"; }
  }
  document.getElementById("projectSelect").value = pid;
  document.getElementById("testBanner").className = "test-banner";
  document.getElementById("playPane").classList.remove("visible");
  document.getElementById("btnReloadDisk").style.display = "none";
  document.getElementById("btnTogglePlay").style.display = proj.playable ? "inline-block" : "none";
  document.getElementById("canvasScroll").scrollTo({ left: 0, top: 0 });
  renderBreadcrumbs(uiState);
  renderGraphPipeline(uiState, proj.analysis.entry);
}

// @desc Updates the Agent Chat context bar with the currently selected block or group.
// @in uiState: Object - Shared IDE state
// @group Workspace | Agent
function updateAgentContextChip(uiState) {
  const lbl = document.getElementById("agentCtxLabel");
  const clr = document.getElementById("btnAgentClearCtx");
  if (!lbl) return;
  const c = uiState.selectedBlockContext;
  if (c && c.blockTitle) {
    const loc = c.filePath && c.startLine ? ` (${c.filePath.split(/[\\/]/).pop()}:L${c.startLine}-L${c.endLine})` : "";
    lbl.textContent = `Target: ${c.blockTitle}${loc}`;
    if (clr) clr.style.display = "inline-block";
  } else {
    const sc = uiState.currentGraph ? uiState.currentGraph.id : "Whole project";
    lbl.textContent = `Scope: ${sc} (click any block to target)`;
    if (clr) clr.style.display = "none";
  }
}

// @desc Wires all top-bar controls, Local Disk Browser modal, Zoom/Pan, Ctrl+K Search, Custom Code Analyzer, Run & Verify, and Live Web Snake Sandbox.
// @in uiState: Object - Shared IDE state
// @out workspaceReady: boolean - True once workspace listeners and initial projects are wired
// @writes uiState: update zoomLevel, projects, blockVerifyResults
// @trigger DOMContentLoaded / Ctrl+K / wheel
// @group Workspace | Controls
// @color blue
async function initWorkspaceControls(uiState) {
  const canvasScrollEl = document.getElementById("canvasScroll");
  const stageWrapEl = document.getElementById("stageWrap");
  const applyViewportTransform = () => {
    const z = uiState.zoomLevel || 1;
    const px = uiState.panX || 0;
    const py = uiState.panY || 0;
    stageWrapEl.style.transform = `translate(${px}px, ${py}px) scale(${z})`;
    const gridStep = Math.max(8, 20 * z);
    canvasScrollEl.style.backgroundSize = `${gridStep}px ${gridStep}px`;
    canvasScrollEl.style.backgroundPosition = `${px}px ${py}px`;
    document.getElementById("btnZoomReset").textContent = `${Math.round(z * 100)}%`;
    renderMinimap(uiState);
  };
  const applyZoom = (z, pivotClientX = null, pivotClientY = null) => {
    const oldZ = uiState.zoomLevel || 1;
    const newZ = Math.max(0.2, Math.min(2.5, Math.round(z * 100) / 100));
    const rect = canvasScrollEl.getBoundingClientRect();
    const cx = pivotClientX !== null ? pivotClientX - rect.left : rect.width / 2;
    const cy = pivotClientY !== null ? pivotClientY - rect.top : rect.height / 2;
    const worldX = (cx - (uiState.panX || 0)) / oldZ;
    const worldY = (cy - (uiState.panY || 0)) / oldZ;
    uiState.zoomLevel = newZ;
    uiState.panX = cx - worldX * newZ;
    uiState.panY = cy - worldY * newZ;
    applyViewportTransform();
  };
  const resetViewport = () => {
    uiState.zoomLevel = 1.0;
    uiState.panX = 0;
    uiState.panY = 0;
    applyViewportTransform();
  };

  // Agent Chat Drawer wiring (batch prompt queue + direct local CLI runner with automatic diagram reload)
  let agentSessionId = "";
  const agentBatch = [];
  const agentPane = document.getElementById("agentPane");
  const agentLog = document.getElementById("agentLog");
  const agentQueueEl = document.getElementById("agentQueue");
  const agentInput = document.getElementById("agentInput");
  const agentCliSelect = document.getElementById("agentCliSelect");
  const agentSessionSelect = document.getElementById("agentSessionSelect");
  const agentSessionBadge = document.getElementById("agentSessionBadge");
  const btnAgentRefreshSess = document.getElementById("btnAgentRefreshSess");
  const btnAgentQueue = document.getElementById("btnAgentQueue");
  const btnAgentSend = document.getElementById("btnAgentSend");
  if (!uiState.canvasNotes) uiState.canvasNotes = {};

  const getActiveWorkDir = () => {
    const tab = (uiState.currentWorkspaceTabs || [])[uiState.activeTabIdx];
    if (tab && tab.path) return tab.path;
    if (uiState.currentLocalPaths && uiState.currentLocalPaths[0]) return uiState.currentLocalPaths[0];
    return "";
  };
  const updateSessionBadge = () => {
    if (!agentSessionBadge) return;
    if (agentSessionId) {
      agentSessionBadge.textContent = agentSessionId.slice(0, 8);
      agentSessionBadge.classList.add("active");
      agentSessionBadge.title = `Active CLI session: ${agentSessionId}`;
    } else {
      agentSessionBadge.textContent = "NEW";
      agentSessionBadge.classList.remove("active");
      agentSessionBadge.title = "Will start a new CLI session on next send";
    }
  };
  const refreshAgentSessions = async () => {
    if (!agentSessionSelect) return;
    const cli = agentCliSelect ? agentCliSelect.value : "claude";
    const cwd = getActiveWorkDir();
    try {
      const res = await fetch(`/api/agent/sessions?cli=${encodeURIComponent(cli)}&cwd=${encodeURIComponent(cwd)}`);
      const data = await res.json();
      const sessions = (data && data.ok && data.sessions) || [];
      agentSessionSelect.innerHTML = `<option value="">+ New ${escHtml(cli)} session</option>` + sessions.map((s) =>
        `<option value="${escHtml(s.id)}">${escHtml(s.updatedAt)} · ${escHtml(s.title)}</option>`
      ).join("");
      if (agentSessionId && sessions.some((s) => s.id === agentSessionId)) {
        agentSessionSelect.value = agentSessionId;
      } else if (agentSessionId) {
        const opt = document.createElement("option");
        opt.value = agentSessionId;
        opt.textContent = `Current · ${agentSessionId.slice(0, 8)}`;
        agentSessionSelect.insertBefore(opt, agentSessionSelect.children[1] || null);
        agentSessionSelect.value = agentSessionId;
      }
      updateSessionBadge();
    } catch {}
  };
  const pinNoteToCanvas = (targetNodeId, title, markdown) => {
    if (!uiState.currentGraph) return;
    const gid = uiState.currentGraph.id;
    if (!uiState.canvasNotes[gid]) uiState.canvasNotes[gid] = [];
    const existing = uiState.canvasNotes[gid].find((n) => targetNodeId && n.targetNodeId === targetNodeId && n.title === title);
    if (existing) {
      existing.markdown = markdown;
      existing.collapsed = false;
    } else {
      uiState.canvasNotes[gid].push({
        id: `note_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        targetNodeId: targetNodeId || "",
        title: title || "Agent Note",
        markdown,
        collapsed: false,
      });
    }
    const boxes = reflowBlockPositions(uiState);
    if (boxes) drawSignalWires(uiState, boxes);
  };

  const getActiveTabName = () => {
    const tab = (uiState.currentWorkspaceTabs || [])[uiState.activeTabIdx];
    if (tab && tab.name) return tab.name;
    const proj = uiState.projects && uiState.projects[uiState.currentProjectId];
    return (proj && proj.name) || "";
  };
  const buildCurrentContextItem = (promptText) => {
    const c = uiState.selectedBlockContext || {};
    return {
      prompt: promptText,
      tabName: getActiveTabName(),
      scopeId: c.scopeId || (uiState.currentGraph ? uiState.currentGraph.id : ""),
      nodeId: c.nodeId || "",
      blockKind: c.blockKind || "",
      blockTitle: c.blockTitle || "",
      blockFn: c.blockFn || "",
      filePath: c.filePath || "",
      startLine: c.startLine || "",
      endLine: c.endLine || "",
      group: c.group || "",
    };
  };
  const renderAgentQueue = () => {
    if (!agentQueueEl || !btnAgentSend) return;
    if (agentBatch.length === 0) {
      agentQueueEl.classList.remove("has-items");
      agentQueueEl.innerHTML = "";
      btnAgentSend.textContent = "Send";
      return;
    }
    agentQueueEl.classList.add("has-items");
    btnAgentSend.textContent = `Send Batch (${agentBatch.length})`;
    agentQueueEl.innerHTML = agentBatch.map((it, idx) => {
      const loc = it.filePath && it.startLine ? `${it.filePath.split(/[\\/]/).pop()}:L${it.startLine}-L${it.endLine}` : "";
      const metaParts = [it.tabName, it.scopeId, it.blockTitle || it.group || "Whole scope", loc].filter(Boolean);
      return `<div class="agent-q-item">
        <div style="min-width:0;flex:1;">
          <div class="agent-q-meta">#${idx + 1} · ${escHtml(metaParts.join(" · "))}</div>
          <div>${escHtml(it.prompt)}</div>
        </div>
        <button data-qrm="${idx}" style="font-size:10px;padding:1px 5px;flex-shrink:0;" title="Remove from batch">x</button>
      </div>`;
    }).join("");
    agentQueueEl.querySelectorAll("button[data-qrm]").forEach((b) => {
      b.addEventListener("click", () => {
        agentBatch.splice(Number(b.dataset.qrm), 1);
        renderAgentQueue();
      });
    });
  };
  const queueAgentPrompt = (overrideText = "") => {
    const txt = (overrideText || (agentInput ? agentInput.value : "")).trim();
    if (!txt) return;
    if (!overrideText && agentInput) agentInput.value = "";
    agentBatch.push(buildCurrentContextItem(txt));
    renderAgentQueue();
  };
  const setAssistantMsgContent = (div, text, isErr = false, pinMeta = null) => {
    div.classList.toggle("err", !!isErr);
    div.innerHTML = `<div class="agent-md">${typeof renderAgentMarkdown === "function" ? renderAgentMarkdown(text) : escHtml(text)}</div>`;
    if (!isErr && text && pinMeta) {
      const bar = document.createElement("div");
      bar.className = "agent-msg-actions";
      const btn = document.createElement("button");
      btn.className = "agent-pin-btn";
      btn.textContent = "Pin to Canvas";
      btn.addEventListener("click", () => {
        pinNoteToCanvas(pinMeta.nodeId, pinMeta.title, text);
        btn.textContent = "Pinned on Canvas";
      });
      bar.appendChild(btn);
      div.appendChild(bar);
    }
    if (agentLog) agentLog.scrollTop = agentLog.scrollHeight;
  };
  const appendAgentMsg = (text, cls, pinMeta = null) => {
    if (!agentLog) return;
    const div = document.createElement("div");
    div.className = `agent-msg ${cls}`;
    if (cls === "assistant" && typeof renderAgentMarkdown === "function") {
      setAssistantMsgContent(div, text, false, pinMeta);
    } else {
      div.textContent = text;
    }
    agentLog.appendChild(div);
    agentLog.scrollTop = agentLog.scrollHeight;
    return div;
  };
  const sendAgentBatchOrPrompt = async () => {
    if (!btnAgentSend) return;
    const typed = (agentInput ? agentInput.value : "").trim();
    if (typed) {
      agentBatch.push(buildCurrentContextItem(typed));
      if (agentInput) agentInput.value = "";
    }
    if (agentBatch.length === 0) return;
    const payloadBatch = agentBatch.splice(0, agentBatch.length);
    renderAgentQueue();

    const summaryText = payloadBatch.map((it, i) => {
      const tgt = it.blockTitle || it.group || it.scopeId || "scope";
      return `${i + 1}. [${tgt}] ${it.prompt}`;
    }).join("\n");
    appendAgentMsg(summaryText, "user");
    const pendingEl = appendAgentMsg(`Streaming from ${agentCliSelect ? agentCliSelect.value : "claude"}...`, "assistant");
    btnAgentSend.disabled = true;
    try {
      const cwd = getActiveWorkDir();
      const allowEditsEl = document.getElementById("agentAllowEdits");
      const resp = await fetch("/api/agent/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          batch: payloadBatch,
          cli: agentCliSelect ? agentCliSelect.value : "claude",
          cwd,
          sessionId: agentSessionId,
          allowEdits: allowEditsEl ? allowEditsEl.checked : true,
        }),
      });
      if (!resp.ok || !resp.body) {
        const errJson = await resp.json().catch(() => ({}));
        throw new Error(errJson.error || `HTTP ${resp.status}`);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buf = "";
      let streamText = "";
      let streamStatus = "";
      let doneData = null;

      const renderStreamProgress = () => {
        if (!pendingEl) return;
        const mdHtml = streamText
          ? `<div class="agent-md">${typeof renderAgentMarkdown === "function" ? renderAgentMarkdown(streamText) : escHtml(streamText)}</div>`
          : `<div class="agent-md" style="opacity:0.7;">Thinking...</div>`;
        const stHtml = streamStatus ? `<div class="agent-stream-status">${escHtml(streamStatus)}</div>` : "";
        pendingEl.innerHTML = mdHtml + stHtml;
        if (agentLog) agentLog.scrollTop = agentLog.scrollHeight;
      };

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let sepIdx;
        while ((sepIdx = buf.indexOf("\n\n")) !== -1) {
          const frame = buf.slice(0, sepIdx);
          buf = buf.slice(sepIdx + 2);
          const dataLine = frame.split("\n").find((l) => l.startsWith("data: "));
          if (!dataLine) continue;
          let ev;
          try { ev = JSON.parse(dataLine.slice(6)); } catch { continue; }
          if (ev.type === "session" && ev.sessionId) {
            agentSessionId = ev.sessionId;
            updateSessionBadge();
          } else if (ev.type === "delta" && ev.text) {
            streamText += ev.text;
            streamStatus = "";
            renderStreamProgress();
          } else if (ev.type === "status" && ev.text) {
            streamStatus = ev.text;
            renderStreamProgress();
          } else if (ev.type === "done") {
            doneData = ev;
          }
        }
      }

      const data = doneData || { ok: true, reply: streamText || "(done)", sessionId: agentSessionId, shouldReload: true };
      if (data.sessionId) {
        agentSessionId = data.sessionId;
        updateSessionBadge();
        refreshAgentSessions();
      }
      const primaryItem = payloadBatch[0] || {};
      const pinMeta = {
        nodeId: primaryItem.nodeId || "",
        title: primaryItem.blockTitle || primaryItem.group || primaryItem.scopeId || "Explanation",
      };
      const replyStr = data.ok ? (data.reply || streamText || "(done)") : (data.error || data.reply || "Agent failed");
      if (pendingEl) {
        setAssistantMsgContent(pendingEl, replyStr, !data.ok, data.ok ? pinMeta : null);
      }
      const isExplainOnly = payloadBatch.every((it) => /\b(explain|what does|how does|summarize|describe|why)\b/i.test(it.prompt || ""));
      if (data.ok && isExplainOnly) {
        pinNoteToCanvas(pinMeta.nodeId, pinMeta.title, replyStr);
      } else if (data.ok && data.shouldReload) {
        await refreshActiveGraphFromDisk(uiState, "Reloaded diagram after agent edit.");
      }
    } catch (err) {
      if (pendingEl) setAssistantMsgContent(pendingEl, "Error: " + err.message, true);
    } finally {
      btnAgentSend.disabled = false;
    }
  };

  const agentResizer = document.getElementById("agentResizer");
  const btnAgentExpand = document.getElementById("btnAgentExpand");
  const syncAgentResizerVis = () => {
    if (agentResizer && agentPane) agentResizer.classList.toggle("visible", agentPane.classList.contains("visible"));
  };
  const openAgentDrawer = async () => {
    if (!agentPane) return;
    const wasOpen = agentPane.classList.contains("visible");
    agentPane.classList.add("visible");
    syncAgentResizerVis();
    updateAgentContextChip(uiState);
    if (!wasOpen) {
      try {
        const st = await (await fetch("/api/agent/status")).json();
        if (st.ok && st.default && agentCliSelect && !agentSessionId) agentCliSelect.value = st.default;
      } catch {}
      await refreshAgentSessions();
    }
  };
  window.__queueBlockPreset = async (ctxObj, promptText) => {
    uiState.selectedBlockContext = ctxObj;
    await openAgentDrawer();
    queueAgentPrompt(promptText);
  };

  if (agentResizer && agentPane) {
    let rDragging = false, rStartX = 0, rStartW = 380;
    agentResizer.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      rDragging = true;
      rStartX = e.clientX;
      rStartW = agentPane.getBoundingClientRect().width;
      agentResizer.setPointerCapture(e.pointerId);
    });
    agentResizer.addEventListener("pointermove", (e) => {
      if (!rDragging) return;
      const newW = Math.max(280, Math.min(window.innerWidth * 0.78, rStartW + (rStartX - e.clientX)));
      agentPane.style.width = `${Math.round(newW)}px`;
    });
    agentResizer.addEventListener("pointerup", () => { rDragging = false; });
  }
  if (btnAgentExpand && agentPane) {
    btnAgentExpand.addEventListener("click", () => {
      const expanded = agentPane.dataset.expanded === "1";
      if (expanded) {
        agentPane.dataset.expanded = "0";
        agentPane.style.width = "380px";
        btnAgentExpand.textContent = "Expand";
      } else {
        agentPane.dataset.expanded = "1";
        agentPane.style.width = `${Math.round(window.innerWidth * 0.52)}px`;
        btnAgentExpand.textContent = "Compact";
      }
    });
  }

  const btnAgent = document.getElementById("btnAgent");
  if (btnAgent && agentPane) {
    btnAgent.addEventListener("click", async () => {
      if (agentPane.classList.contains("visible")) {
        agentPane.classList.remove("visible");
        syncAgentResizerVis();
      } else {
        await openAgentDrawer();
      }
    });
  }
  if (agentCliSelect) {
    agentCliSelect.addEventListener("change", () => {
      agentSessionId = "";
      updateSessionBadge();
      refreshAgentSessions();
    });
  }
  if (btnAgentRefreshSess) {
    btnAgentRefreshSess.addEventListener("click", () => refreshAgentSessions());
  }
  if (agentSessionSelect) {
    agentSessionSelect.addEventListener("change", async () => {
      agentSessionId = agentSessionSelect.value || "";
      updateSessionBadge();
      if (!agentLog) return;
      if (!agentSessionId) {
        agentLog.innerHTML = `<div class="agent-msg assistant">Ready to start a new session on next send.</div>`;
        return;
      }
      agentLog.innerHTML = `<div class="agent-msg assistant">Resumed session <code>${escHtml(agentSessionId.slice(0, 8))}</code>. Loading recent messages...</div>`;
      try {
        const cli = agentCliSelect ? agentCliSelect.value : "claude";
        const cwd = getActiveWorkDir();
        const res = await fetch(`/api/agent/session-preview?cli=${encodeURIComponent(cli)}&id=${encodeURIComponent(agentSessionId)}&cwd=${encodeURIComponent(cwd)}`);
        const data = await res.json();
        agentLog.innerHTML = "";
        const msgs = (data && data.ok && data.messages) || [];
        if (!msgs.length) {
          appendAgentMsg(`Resumed session \`${agentSessionId.slice(0, 8)}\` (no message preview available).`, "assistant");
        } else {
          msgs.forEach((m) => appendAgentMsg(m.text, m.role === "user" ? "user" : "assistant"));
        }
      } catch {
        agentLog.innerHTML = `<div class="agent-msg assistant">Resumed session <code>${escHtml(agentSessionId.slice(0, 8))}</code>.</div>`;
      }
    });
  }
  const btnAgentClose = document.getElementById("btnAgentClose");
  if (btnAgentClose && agentPane) btnAgentClose.addEventListener("click", () => { agentPane.classList.remove("visible"); syncAgentResizerVis(); });
  const btnAgentReset = document.getElementById("btnAgentReset");
  if (btnAgentReset) {
    btnAgentReset.addEventListener("click", () => {
      agentSessionId = "";
      agentBatch.length = 0;
      renderAgentQueue();
      if (agentSessionSelect) agentSessionSelect.value = "";
      updateSessionBadge();
      if (agentLog) agentLog.innerHTML = `<div class="agent-msg assistant">Started a fresh agent session.</div>`;
    });
  }
  const btnAgentClearCtx = document.getElementById("btnAgentClearCtx");
  if (btnAgentClearCtx) {
    btnAgentClearCtx.addEventListener("click", () => {
      uiState.selectedBlockContext = null;
      updateAgentContextChip(uiState);
    });
  }
  if (btnAgentQueue) btnAgentQueue.addEventListener("click", () => queueAgentPrompt());
  if (btnAgentSend) btnAgentSend.addEventListener("click", () => sendAgentBatchOrPrompt());
  if (agentInput) {
    agentInput.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); queueAgentPrompt(); }
    });
  }

  document.getElementById("btnTheme").addEventListener("click", () => applyUiTheme(uiState, isDarkTheme() ? "light" : "dark"));
  document.getElementById("btnZoomIn").addEventListener("click", () => applyZoom(uiState.zoomLevel + 0.14));
  document.getElementById("btnZoomOut").addEventListener("click", () => applyZoom(uiState.zoomLevel - 0.14));
  document.getElementById("btnZoomReset").addEventListener("click", resetViewport);
  document.getElementById("btnCollapseAll").addEventListener("click", () => {
    Object.values(uiState.nodeElements).forEach((card) => {
      card.classList.remove("expanded");
      const ch = card.querySelector(".exp-chevron");
      if (ch) ch.textContent = card.classList.contains("store") ? "inspect" : "expand";
    });
    uiState.openSignalKey = null;
    const boxes = reflowBlockPositions(uiState);
    drawSignalWires(uiState, boxes);
  });

  // Infinite canvas: Ctrl+Wheel zooms; plain wheel scrolls code/editors only (canvas pans only via mouse drag)
  canvasScrollEl.addEventListener("wheel", (e) => {
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      applyZoom(uiState.zoomLevel * (e.deltaY < 0 ? 1.1 : 0.91), e.clientX, e.clientY);
    }
  }, { passive: false });
  canvasScrollEl.addEventListener("click", () => {
    // @if signal popover is open
    if (uiState.openSignalKey !== null) {
      uiState.openSignalKey = null;
      const boxes = reflowBlockPositions(uiState);
      drawSignalWires(uiState, boxes);
    }
  });
  let panning = false, panStartX = 0, panStartY = 0, panOriginX = 0, panOriginY = 0;
  canvasScrollEl.addEventListener("pointerdown", (e) => {
    if (e.target.closest(".block-card") || e.target.closest(".signal-chip")) return;
    panning = true;
    panStartX = e.clientX;
    panStartY = e.clientY;
    panOriginX = uiState.panX || 0;
    panOriginY = uiState.panY || 0;
    canvasScrollEl.classList.add("panning");
  });
  window.addEventListener("pointermove", (e) => {
    if (!panning) return;
    uiState.panX = panOriginX + (e.clientX - panStartX);
    uiState.panY = panOriginY + (e.clientY - panStartY);
    applyViewportTransform();
  });
  window.addEventListener("pointerup", () => { if (panning) { panning = false; canvasScrollEl.classList.remove("panning"); } });

  // Local Disk Browser modal
  const browseModal = document.getElementById("browseModal");
  const browseDirInput = document.getElementById("browseDirInput");
  const browseList = document.getElementById("browseList");
  const loadBrowseDir = async (dirPath = "") => {
    const res = await fetch(`/api/browse?dir=${encodeURIComponent(dirPath)}`);
    const data = await res.json();
    if (!data.ok) return;
    uiState.browseCurDir = data.dir;
    uiState.browseParentDir = data.parent || "";
    browseDirInput.value = data.dir;
    browseList.innerHTML = data.entries.map((e, idx) =>
      `<div class="search-item" data-idx="${idx}">
        <span><span class="badge" style="margin-right:6px;">${e.kind === "dir" ? "DIR" : "FILE"}</span><strong>${escHtml(e.name)}</strong></span>
        <span style="color:var(--chrome-muted);font-size:11px;">${e.kind === "dir" ? "Open folder" : "Render file"}</span>
      </div>`
    ).join("") || `<div style="color:var(--chrome-muted);font-size:12px;padding:10px;">No folders or supported source files here.</div>`;
    browseList.querySelectorAll(".search-item").forEach((el) => {
      el.addEventListener("click", () => {
        const entry = data.entries[Number(el.dataset.idx)];
        if (entry.kind === "dir") loadBrowseDir(entry.path);
        else { browseModal.classList.remove("open"); openLocalDiskPath(uiState, entry.path); }
      });
    });
  };
  const openLocalBrowser = (title) => {
    document.getElementById("browseTitle").textContent = title;
    browseModal.classList.add("open");
    loadBrowseDir(uiState.browseCurDir);
  };
  document.getElementById("btnCloseBrowse").addEventListener("click", () => browseModal.classList.remove("open"));
  browseModal.addEventListener("click", (e) => { if (e.target === browseModal) browseModal.classList.remove("open"); });
  document.getElementById("btnBrowseUp").addEventListener("click", () => { if (uiState.browseParentDir) loadBrowseDir(uiState.browseParentDir); });
  document.getElementById("btnBrowseGo").addEventListener("click", () => loadBrowseDir(browseDirInput.value));
  browseDirInput.addEventListener("keydown", (e) => { if (e.key === "Enter") loadBrowseDir(browseDirInput.value); });
  const btnBrowseNewFolder = document.getElementById("btnBrowseNewFolder");
  if (btnBrowseNewFolder) {
    btnBrowseNewFolder.addEventListener("click", async () => {
      const name = (window.prompt("New folder name:") || "").trim();
      if (!name) return;
      const res = await fetch("/api/mkdir", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ dir: uiState.browseCurDir || browseDirInput.value, name }),
      });
      const data = await res.json();
      if (!data.ok) { alert("Could not create folder: " + (data.error || "Unknown error")); return; }
      await loadBrowseDir(data.path);
    });
  }
  document.getElementById("btnBrowseOpenFolder").addEventListener("click", () => { browseModal.classList.remove("open"); openLocalDiskPath(uiState, uiState.browseCurDir); });
  const nativeFolderInput = document.getElementById("nativeFolderInput");
  const supportedExt = /\.(py|js|mjs|cjs|ts|c|h|cpp|hpp|ino|rs|go|java)$/i;
  const ignoreDirSet = new Set(["node_modules", ".git", "__pycache__", "venv", ".venv", "dist", "build", ".idea", ".vscode"]);

  const renderPickedFiles = async (rootFolder, filesPayload) => {
    if (!filesPayload.length) {
      alert("No supported source files (.py, .js, .ts, .c, .h, .rs, .go) found in that folder.");
      return;
    }
    const res = await fetch("/api/analyze-files", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ files: filesPayload }),
    });
    const data = await res.json();
    if (!data.ok) { alert("Could not analyze folder: " + (data.error || "Unknown error")); return; }
    uiState.currentLocalPaths = [];
    uiState.currentWorkspaceTabs = [{
      id: rootFolder,
      name: rootFolder,
      lang: data.lang,
      fileCount: data.fileCount,
      entry: data.analysis.entry,
      analysis: data.analysis,
    }];
    document.getElementById("btnReloadDisk").style.display = "none";
    document.getElementById("btnTogglePlay").style.display = "none";
    document.getElementById("playPane").classList.remove("visible");
    const selEl = document.getElementById("projectSelect");
    let localOpt = selEl.querySelector('option[value="__active_local__"]');
    if (!localOpt) {
      localOpt = document.createElement("option");
      localOpt.value = "__active_local__";
      selEl.insertBefore(localOpt, selEl.querySelector('option[value="__browse_local__"]'));
    }
    localOpt.textContent = `${rootFolder} (Local)`;
    selEl.value = "__active_local__";
    const defaultIdx = typeof data.defaultTabIdx === "number" ? data.defaultTabIdx : 0;
  await activateWorkspaceTab(uiState, defaultIdx);
  };

  const openNativeFolderPicker = async () => {
    // Prefer modern File System Access API ("Select Folder" dialog, no scary "Upload" prompt)
    if (typeof window.showDirectoryPicker === "function") {
      try {
        const dirHandle = await window.showDirectoryPicker({ mode: "read" });
        const topDirs = [];
        let topFileCount = 0;
        for await (const [name, entry] of dirHandle.entries()) {
          if (entry.kind === "directory") {
            if (!ignoreDirSet.has(name) && !name.startsWith(".") && name !== "ide" && name !== "skills") {
              topDirs.push({ name, handle: entry });
            }
          } else if (entry.kind === "file" && supportedExt.test(name)) {
            topFileCount++;
          }
        }
        // Multi-folder / large monorepo: create lazy per-subfolder tabs immediately so huge repos open in <0.5s!
        if (topDirs.length >= 2) {
          topDirs.sort((a, b) => a.name.localeCompare(b.name));
          const lazyTabs = [];
          if (topFileCount > 0) {
            lazyTabs.push({
              id: "__top__",
              name: `${dirHandle.name || "Root"} (top-level)`,
              lang: "auto",
              fileCount: topFileCount,
              lazy: true,
              topLevelOnly: true,
              dirHandle,
              analysis: null,
            });
          }
          topDirs.forEach((d) => {
            lazyTabs.push({
              id: d.name,
              name: d.name,
              lang: "auto",
              fileCount: 0,
              lazy: true,
              topLevelOnly: false,
              dirHandle: d.handle,
              analysis: null,
            });
          });
          uiState.currentLocalPaths = [];
          uiState.currentWorkspaceTabs = lazyTabs;
          document.getElementById("btnReloadDisk").style.display = "none";
          document.getElementById("btnTogglePlay").style.display = "none";
          document.getElementById("playPane").classList.remove("visible");
          const selEl = document.getElementById("projectSelect");
          let localOpt = selEl.querySelector('option[value="__active_local__"]');
          if (!localOpt) {
            localOpt = document.createElement("option");
            localOpt.value = "__active_local__";
            selEl.insertBefore(localOpt, selEl.querySelector('option[value="__browse_local__"]'));
          }
          localOpt.textContent = `${dirHandle.name || "Local Folder"} (Local)`;
          selEl.value = "__active_local__";
          await activateWorkspaceTab(uiState, 0);
          return;
        }
        const filesPayload = [];
        const walk = async (handle, prefix) => {
          for await (const [name, entry] of handle.entries()) {
            if (filesPayload.length >= 160) return;
            if (entry.kind === "directory") {
              if (!ignoreDirSet.has(name) && !name.startsWith(".")) {
                await walk(entry, prefix ? `${prefix}/${name}` : name);
              }
            } else if (entry.kind === "file" && supportedExt.test(name)) {
              const file = await entry.getFile();
              filesPayload.push({
                name,
                path: prefix ? `${prefix}/${name}` : name,
                content: await file.text(),
              });
            }
          }
        };
        await walk(dirHandle, "");
        await renderPickedFiles(dirHandle.name || "Local Folder", filesPayload);
        return;
      } catch (err) {
        if (err && err.name === "AbortError") return; // User cancelled dialog
      }
    }
    if (nativeFolderInput) {
      nativeFolderInput.value = "";
      nativeFolderInput.click();
    } else {
      openLocalBrowser("Browse Local Folder");
    }
  };

  if (nativeFolderInput) {
    nativeFolderInput.addEventListener("change", async () => {
      const fileList = Array.from(nativeFolderInput.files || []);
      if (!fileList.length) return;
      const picked = fileList.filter((f) => supportedExt.test(f.name) && !/(^|\/)(node_modules|\.git|__pycache__|venv|\.venv|dist|build)\//i.test(f.webkitRelativePath || f.name));
      const rootFolder = picked.length ? ((picked[0].webkitRelativePath || picked[0].name).split("/")[0] || "Local Folder") : "Local Folder";
      const filesPayload = await Promise.all(picked.slice(0, 120).map(async (f) => ({
        name: f.name,
        path: f.webkitRelativePath || f.name,
        content: await f.text(),
      })));
      await renderPickedFiles(rootFolder, filesPayload);
    });
  }
  document.getElementById("btnReloadDisk").addEventListener("click", () => refreshActiveGraphFromDisk(uiState, "Reloaded from local disk."));
  document.getElementById("btnExportSkeleton").addEventListener("click", async () => {
    if (!uiState.currentAnalysis) return;
    const banner = document.getElementById("testBanner");
    const targetDir = uiState.currentLocalPaths && uiState.currentLocalPaths.length ? uiState.currentLocalPaths[0] : "";
    const activeTab = uiState.currentWorkspaceTabs && uiState.currentWorkspaceTabs[uiState.activeTabIdx];
    const projectName = (activeTab && activeTab.name) || (uiState.projects[uiState.currentProjectId] && uiState.projects[uiState.currentProjectId].name) || "Project";
    const res = await fetch("/api/export-skeleton", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        analysis: uiState.currentAnalysis,
        projectName,
        projectId: uiState.currentProjectId || "",
        targetDir,
      }),
    });
    const data = await res.json();
    banner.style.display = "block";
    if (data.ok) {
      banner.className = "test-banner pass";
      banner.textContent = `EXPORTED AI SKELETON: ${data.path} (${data.fileCount} YAML files, ${data.bytes} bytes)`;
      if (navigator.clipboard && data.indexYaml) {
        navigator.clipboard.writeText(data.indexYaml).catch(() => {});
      }
    } else {
      banner.className = "test-banner fail";
      banner.textContent = `EXPORT FAILED: ${data.error || "Unknown error"}`;
    }
  });
  document.getElementById("projectSelect").addEventListener("change", (e) => {
    const val = e.target.value;
    if (val === "__browse_local__") {
      const curLocal = uiState.currentLocalPaths && uiState.currentLocalPaths[0] ? `__recent__::${uiState.currentLocalPaths[0]}` : "";
      e.target.value = uiState.currentProjectId && uiState.projects[uiState.currentProjectId]
        ? uiState.currentProjectId
        : (curLocal || (e.target.querySelector('option[value="__active_local__"]') ? "__active_local__" : ""));
      openLocalBrowser("Browse Local Project");
      return;
    }
    if (val.startsWith("__recent__::")) {
      openLocalDiskPath(uiState, val.slice("__recent__::".length));
      return;
    }
    if (val && val !== "__active_local__") selectBuiltInProject(uiState, val);
  });
  document.getElementById("btnTogglePlay").addEventListener("click", () => {
    document.getElementById("playPane").classList.toggle("visible");
    setTimeout(() => renderMinimap(uiState), 50);
  });

  // Ctrl+K Quick Search & Custom Code modals
  const searchModal = document.getElementById("searchModal");
  const searchInput = document.getElementById("searchInput");
  const searchList = document.getElementById("searchList");
  const customModal = document.getElementById("customModal");
  const renderSearchResults = (q) => {
    if (!uiState.currentAnalysis) return;
    const ql = q.trim().toLowerCase();
    const items = [];
    Object.entries(uiState.currentAnalysis.graphs || {}).forEach(([gid, g]) => {
      (g.nodes || []).forEach((n) => {
        if (!ql || n.title.toLowerCase().includes(ql) || n.fn.toLowerCase().includes(ql)) items.push({ title: n.title, sub: `${n.fn}() in ${gid}`, gid, nid: n.id });
      });
      (g.stores || []).forEach((s) => {
        if (!ql || s.var.toLowerCase().includes(ql)) items.push({ title: `STATE: ${s.var}`, sub: `Global State in ${gid}`, gid, nid: s.id });
      });
    });
    searchList.innerHTML = items.slice(0, 14).map((it, idx) =>
      `<div class="search-item" data-idx="${idx}"><strong>${escHtml(it.title)}</strong><span style="color:var(--chrome-muted);font-size:11px;">${escHtml(it.sub)}</span></div>`
    ).join("") || `<div style="color:var(--chrome-muted);font-size:12px;padding:8px;">No matching blocks</div>`;
    searchList.querySelectorAll(".search-item").forEach((el) => {
      el.addEventListener("click", () => {
        const it = items[Number(el.dataset.idx)];
        uiState.navStack = it.gid === uiState.currentAnalysis.entry ? [it.gid] : [uiState.currentAnalysis.entry, it.gid];
        renderBreadcrumbs(uiState);
        renderGraphPipeline(uiState, it.gid);
        searchModal.classList.remove("open");
        const p = uiState.nodePositions[it.nid];
        if (p) {
          const z = uiState.zoomLevel || 1;
          uiState.panX = canvasScrollEl.clientWidth / 2 - (p.x + 90) * z;
          uiState.panY = canvasScrollEl.clientHeight / 2 - (p.y + 40) * z;
          applyViewportTransform();
          setHoverFocus(uiState, it.nid);
          setTimeout(() => setHoverFocus(uiState, null), 1600);
        }
      });
    });
  };
  const openSearch = () => { searchModal.classList.add("open"); searchInput.value = ""; renderSearchResults(""); setTimeout(() => searchInput.focus(), 20); };
  const btnSearch = document.getElementById("btnSearch");
  if (btnSearch) btnSearch.addEventListener("click", openSearch);
  searchInput.addEventListener("input", () => renderSearchResults(searchInput.value));
  searchModal.addEventListener("click", (e) => { if (e.target === searchModal) searchModal.classList.remove("open"); });
  const btnChooserCustom = document.getElementById("btnChooserCustom");
  if (btnChooserCustom) btnChooserCustom.addEventListener("click", () => { document.getElementById("chooserOverlay").classList.add("hidden"); customModal.classList.add("open"); });
  document.getElementById("btnCloseModal").addEventListener("click", () => customModal.classList.remove("open"));
  document.getElementById("btnAnalyzeCustom").addEventListener("click", async () => {
    const res = await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lang: document.getElementById("customLang").value, code: document.getElementById("customInput").value }),
    });
    const data = await res.json();
    if (!data.ok) { alert("Parse error: " + data.error); return; }
    uiState.currentAnalysis = data.analysis;
    uiState.navStack = [data.analysis.entry];
    renderBreadcrumbs(uiState);
    renderGraphPipeline(uiState, data.analysis.entry);
    customModal.classList.remove("open");
  });
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openSearch(); }
    else if (e.key === "Escape") { searchModal.classList.remove("open"); customModal.classList.remove("open"); browseModal.classList.remove("open"); }
  });

  // Run & Verify button
  document.getElementById("btnRunTests").addEventListener("click", async () => {
    const banner = document.getElementById("testBanner");
    banner.className = "test-banner pass";
    banner.textContent = "Running sandbox tests & verifying @example blocks...";

    if (uiState.currentLocalPaths && uiState.currentLocalPaths.length) {
      const activeTab = (uiState.currentWorkspaceTabs || [])[uiState.activeTabIdx] || {};
      const verifyPath = activeTab.path || uiState.currentLocalPaths[0];
      const verifyRes = await fetch("/api/verify-blocks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          path: verifyPath,
          lang: activeTab.lang && activeTab.lang !== "auto" ? activeTab.lang : "",
          topLevelOnly: !!activeTab.topLevelOnly,
        }),
      }).then((r) => r.json());
      if (!verifyRes.ok) {
        banner.className = "test-banner fail";
        banner.textContent = "VERIFY FAILED: " + (verifyRes.error || "Unknown error");
        return;
      }
      uiState.blockVerifyResults = verifyRes.blocks || {};
      if (uiState.navStack.length) renderGraphPipeline(uiState, uiState.navStack[uiState.navStack.length - 1]);
      const vals = Object.entries(uiState.blockVerifyResults).filter(([k]) => k !== "__suite__").map(([, v]) => v);
      const nPass = vals.filter((b) => b.status === "pass").length;
      const nFail = vals.filter((b) => b.status === "fail").length;
      const nSkip = vals.filter((b) => b.status === "not_checked").length;
      banner.className = `test-banner ${nFail > 0 ? "fail" : "pass"}`;
      banner.textContent = `Local Verify (${verifyRes.lang}): ${nPass} passed, ${nFail} failed, ${nSkip} not_checked.`;
      return;
    }

    const [testRes, verifyRes] = await Promise.all([
      fetch(`/api/test?project=${encodeURIComponent(uiState.currentProjectId)}`).then((r) => r.json()),
      fetch(`/api/verify-blocks?project=${encodeURIComponent(uiState.currentProjectId)}`).then((r) => r.json()),
    ]);
    if (verifyRes.ok && verifyRes.blocks) {
      uiState.blockVerifyResults = verifyRes.blocks;
      if (uiState.navStack.length) renderGraphPipeline(uiState, uiState.navStack[uiState.navStack.length - 1]);
    }
    const vals = Object.entries(uiState.blockVerifyResults || {}).filter(([k]) => k !== "__suite__").map(([, v]) => v);
    const verifiedCount = vals.filter((b) => b.status === "pass").length;
    const notCheckedCount = vals.filter((b) => b.status === "not_checked").length;
    banner.className = `test-banner ${testRes.ok ? "pass" : "fail"}`;
    banner.textContent = (testRes.ok ? "PASS: " : "FAIL: ") + testRes.output
      + (verifiedCount ? `  |  @example passed: ${verifiedCount}` : "")
      + (notCheckedCount ? `  |  not_checked: ${notCheckedCount}` : "");
  });

  // Live Web Snake Sandbox tester
  if (typeof WebSnake !== "undefined") {
    const canvas = document.getElementById("snakeCanvas");
    const ctx = canvas.getContext("2d");
    let snakeState = WebSnake.createWebSnake(18, 14);
    window.__liveSnakeState = snakeState;
    let playing = false, snakeTimer = null;
    const highlightFns = (fnNames) => {
      uiState.lastTracedFns = fnNames;
      Object.values(uiState.nodeElements).forEach((el) => {
        el.classList.toggle("traced", fnNames.includes(el.dataset.fn));
        if (el._refreshStoreBody) el._refreshStoreBody();
      });
      if (uiState.currentGraph) {
        const boxes = reflowBlockPositions(uiState);
        drawSignalWires(uiState, boxes);
      }
    };
    const runTick = () => {
      const traced = [];
      WebSnake.stepWebSnake(snakeState, Math.random, (id) => traced.push(id));
      WebSnake.renderWebSnake(ctx, snakeState, 20);
      document.getElementById("liveScore").textContent = snakeState.score;
      document.getElementById("liveTick").textContent = snakeState.tickCount;
      if (traced.length) {
        highlightFns(traced);
        document.getElementById("traceLog").textContent = `Tick #${snakeState.tickCount} (${snakeState.direction}):\n` + traced.join(" -> ");
      }
      if (!snakeState.alive || snakeState.won) { playing = false; document.getElementById("btnPlayPause").textContent = "Play"; clearTimeout(snakeTimer); }
    };
    const schedule = () => { if (!playing) return; runTick(); if (playing) snakeTimer = setTimeout(schedule, snakeState.speedMs); };
    document.getElementById("btnPlayPause").addEventListener("click", () => {
      if (!snakeState.alive || snakeState.won) { snakeState = WebSnake.createWebSnake(18, 14); window.__liveSnakeState = snakeState; }
      playing = !playing;
      document.getElementById("btnPlayPause").textContent = playing ? "Pause" : "Play";
      if (playing) schedule(); else clearTimeout(snakeTimer);
    });
    document.getElementById("btnStepOnce").addEventListener("click", () => { playing = false; clearTimeout(snakeTimer); document.getElementById("btnPlayPause").textContent = "Play"; runTick(); });
    document.getElementById("btnResetGame").addEventListener("click", () => {
      playing = false; clearTimeout(snakeTimer); document.getElementById("btnPlayPause").textContent = "Play";
      snakeState = WebSnake.createWebSnake(18, 14); window.__liveSnakeState = snakeState;
      WebSnake.renderWebSnake(ctx, snakeState, 20);
      document.getElementById("liveScore").textContent = "0"; document.getElementById("liveTick").textContent = "0";
      document.getElementById("traceLog").textContent = "Reset. Ready for tick.";
      highlightFns([]);
    });
    document.querySelectorAll(".dpad button").forEach((btn) => btn.addEventListener("click", () => { WebSnake.queueDirection(snakeState, btn.dataset.dir); highlightFns(["queueDirection"]); }));
    document.addEventListener("keydown", (e) => {
      if (uiState.currentProjectId !== "web_snake" || customModal.classList.contains("open")) return;
      const map = { ArrowUp: "UP", w: "UP", W: "UP", ArrowDown: "DOWN", s: "DOWN", S: "DOWN", ArrowLeft: "LEFT", a: "LEFT", A: "LEFT", ArrowRight: "RIGHT", d: "RIGHT", D: "RIGHT" };
      if (map[e.key]) { e.preventDefault(); WebSnake.queueDirection(snakeState, map[e.key]); highlightFns(["queueDirection"]); }
    });
    WebSnake.renderWebSnake(ctx, snakeState, 20);
  }

  // Load built-in projects into top-bar dropdown (starts on blank infinite canvas)
  const res = await fetch("/api/projects");
  uiState.projects = await res.json();
  const sel = document.getElementById("projectSelect");
  sel.innerHTML = `<option value="" disabled selected hidden>Select project...</option>`;
  Object.values(uiState.projects).forEach((p) => {
    const opt = document.createElement("option");
    opt.value = p.id;
    opt.textContent = `${p.name} (${p.badge})`;
    sel.appendChild(opt);
  });
  const browseOpt = document.createElement("option");
  browseOpt.value = "__browse_local__";
  browseOpt.textContent = "Browse locally...";
  sel.appendChild(browseOpt);
  renderRecentProjectOptions();

  const initOpen = new URLSearchParams(window.location.search).get("open");
  if (initOpen) await openLocalDiskPath(uiState, initOpen);

  const workspaceReady = true;
  return workspaceReady;
}
