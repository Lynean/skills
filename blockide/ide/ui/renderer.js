// BlockIDE UI — Block Card Renderer, Hover Focus, Orthogonal SVG Wire Router & Graph Pipeline

// @desc Highlights a hovered block along with its directly connected wires, pins, and neighbor blocks while dimming unrelated elements.
// @in uiState: Object - Shared IDE state
// @in nid: string|null - Hovered node ID or null to clear focus
// @out activeHoverId: string|null - Currently highlighted node ID
// @writes uiState: update hoveredNodeId
// @reads uiState: read nodeElements
// @group Renderer | Interactions
// @color blue
function setHoverFocus(uiState, nid) {
  uiState.hoveredNodeId = nid;
  const stage = document.getElementById("stage");
  const svg = document.getElementById("wireSvg");
  const wires = document.querySelectorAll("#wireSvg .svg-wire, #wireSvg circle");
  const groupEls = document.querySelectorAll("#wireSvg .group-box, #wireSvg .group-label");
  const pins = document.querySelectorAll("#labelLayer .signal-group");
  const cards = Object.values(uiState.nodeElements);

  if (!nid) {
    stage.classList.remove("has-hover");
    cards.forEach((c) => c.classList.remove("hovered", "hover-neighbor"));
    wires.forEach((w) => w.classList.remove("hover-wire"));
    groupEls.forEach((g) => g.classList.remove("hover-group"));
    pins.forEach((p) => p.classList.remove("hover-pin"));
    const activeHoverId = null;
    return activeHoverId;
  }

  stage.classList.add("has-hover");
  const isGroupHover = typeof nid === "string" && nid.startsWith("__group__:");
  const targetGroup = isGroupHover ? nid.slice("__group__:".length) : "";
  const focusIds = new Set();
  if (isGroupHover && uiState.currentGraph) {
    (uiState.currentGraph.nodes || []).forEach((n) => {
      if (n.group === targetGroup) focusIds.add(n.id);
    });
  } else {
    focusIds.add(nid);
  }

  groupEls.forEach((g) => {
    g.classList.toggle("hover-group", isGroupHover && g.getAttribute("data-group") === targetGroup);
  });

  const neighbors = new Set();
  const promotedWires = [];
  wires.forEach((w) => {
    const f = w.getAttribute("data-from");
    const t = w.getAttribute("data-to");
    const connected = focusIds.has(f) || focusIds.has(t);
    w.classList.toggle("hover-wire", connected);
    if (connected) {
      promotedWires.push(w);
      if (f && !focusIds.has(f)) neighbors.add(f);
      if (t && !focusIds.has(t)) neighbors.add(t);
    }
  });
  // Bring highlighted wires & junction dots to the front of the SVG layer while hovered
  if (svg) promotedWires.forEach((w) => svg.appendChild(w));
  pins.forEach((p) => {
    const f = p.dataset.from;
    const t = p.dataset.to;
    p.classList.toggle("hover-pin", focusIds.has(f) || focusIds.has(t));
  });
  cards.forEach((c) => {
    const id = c.dataset.nid;
    c.classList.toggle("hovered", focusIds.has(id));
    c.classList.toggle("hover-neighbor", !focusIds.has(id) && neighbors.has(id));
  });
  const activeHoverId = nid;
  return activeHoverId;
}

// @desc Attaches pointer drag-to-move, click-to-expand in-place, and hover-focus handlers to a block card.
// @in uiState: Object - Shared IDE state
// @in card: HTMLElement - Block card DOM element
// @in nid: string - Node ID
// @writes uiState: update nodePositions on drag
// @group Renderer | Interactions
// @trigger pointerdown / pointerenter
function attachCardInteractions(uiState, card, nid) {
  let dragging = false;
  let moved = false;
  let startMouseX = 0, startMouseY = 0;
  let origX = 0, origY = 0, origDx = 0, origDy = 0;

  const onDown = (e) => {
    if (e.target.closest(".block-expanded-body") || e.target.closest("button")) return;
    dragging = true;
    moved = false;
    startMouseX = e.clientX;
    startMouseY = e.clientY;
    origX = uiState.nodePositions[nid].x;
    origY = uiState.nodePositions[nid].y;
    origDx = uiState.nodePositions[nid].dx || 0;
    origDy = uiState.nodePositions[nid].dy || 0;
    card.classList.add("dragging");
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  const onMove = (e) => {
    if (!dragging) return;
    const dx = (e.clientX - startMouseX) / uiState.zoomLevel;
    const dy = (e.clientY - startMouseY) / uiState.zoomLevel;
    if (Math.abs(dx) > 4 || Math.abs(dy) > 4) moved = true;
    if (!moved) return;
    const nx = Math.max(16, origX + dx);
    const ny = Math.max(24, origY + dy);
    uiState.nodePositions[nid].x = nx;
    uiState.nodePositions[nid].y = ny;
    uiState.nodePositions[nid].dx = origDx + (nx - origX);
    uiState.nodePositions[nid].dy = origDy + (ny - origY);
    card.style.left = `${nx}px`;
    card.style.top = `${ny}px`;
    const boxes = reflowBlockPositions(uiState);
    drawSignalWires(uiState, boxes);
  };

  const onUp = () => {
    if (!dragging) return;
    dragging = false;
    card.classList.remove("dragging");
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
    if (!moved) {
      // Update Agent Chat target context whenever a block is clicked
      const fnId = card.dataset.fn || "";
      const fnMeta = (uiState.currentAnalysis && uiState.currentAnalysis.functions && uiState.currentAnalysis.functions[fnId]) || null;
      const nodeMeta = (uiState.currentGraph && uiState.currentGraph.nodes || []).find((x) => x.id === nid) || null;
      if (fnMeta || nodeMeta) {
        uiState.selectedBlockContext = {
          scopeId: uiState.currentGraph ? uiState.currentGraph.id : "",
          blockTitle: (nodeMeta && nodeMeta.title) || (fnMeta && fnMeta.title) || fnId,
          blockFn: fnId,
          filePath: (fnMeta && fnMeta.filePath) || "",
          startLine: (fnMeta && fnMeta.startLine) || "",
          endLine: (fnMeta && fnMeta.endLine) || "",
          group: (nodeMeta && (nodeMeta.groupName || nodeMeta.group)) || (fnMeta && fnMeta.group) || "",
        };
        if (typeof updateAgentContextChip === "function") updateAgentContextChip(uiState);
      }
      if (!card.classList.contains("group-superblock")) {
        const isOpen = card.classList.toggle("expanded");
        const ch = card.querySelector(".exp-chevron");
        if (ch) ch.textContent = isOpen ? "collapse" : (card.classList.contains("store") ? "inspect" : "expand");
        const boxes = reflowBlockPositions(uiState);
        drawSignalWires(uiState, boxes);
      }
    } else {
      saveNodeOffsets(uiState);
    }
  };

  card.addEventListener("pointerdown", onDown);
  card.addEventListener("pointerenter", () => setHoverFocus(uiState, nid));
  card.addEventListener("pointerleave", () => setHoverFocus(uiState, null));
}

// @desc Builds all draggable, in-place expandable HTML block cards (subsystems, leaf blocks, library blocks, and Global State store cards) into #nodeLayer.
// @in uiState: Object - Shared IDE state
// @in graph: Object - Active subsystem dataflow graph
// @in layoutCols: Array<Array<Object>> - Topological column buckets
// @out cardCount: number - Total rendered cards (blocks + stores)
// @writes uiState: populate nodeElements and nodePositions
// @reads uiState: read currentAnalysis, blockVerifyResults, langPacksByExt
// @group Renderer | Cards
// @color green
function buildBlockCards(uiState, graph, layoutCols) {
  const nodeLayer = document.getElementById("nodeLayer");
  nodeLayer.innerHTML = "";
  uiState.nodePositions = {};
  uiState.nodeElements = {};
  uiState.openSignalKey = null;

  const funcs = uiState.currentAnalysis.functions;
  const savedOffsets = loadSavedOffsets(uiState, graph.id);
  const dark = isDarkTheme();

  layoutCols.forEach((colNodes, cIdx) => {
    (colNodes || []).forEach((n) => {
      const s = savedOffsets[n.id] || {};
      uiState.nodePositions[n.id] = { x: 0, y: 0, col: cIdx, dx: s.dx || 0, dy: s.dy || 0 };
    });
  });

  graph.nodes.forEach((n) => {
    // Collapsed @group superblock: dense block showing member count + aggregated inputs/outputs; click to expand into member blocks
    if (n.kind === "group") {
      const card = document.createElement("div");
      card.className = "block-card group-superblock";
      card.dataset.nid = n.id;
      card.dataset.fn = n.fn;
      const stepHtml = n.stepOrder ? `<span class="step-badge">#${n.stepOrder}</span>` : "";
      const memberPreview = (n.memberTitles || []).slice(0, 4).join(", ") + ((n.memberTitles || []).length > 4 ? "…" : "");
      card.innerHTML = `
        <div class="block-top-strip">
          <span>${stepHtml}GROUP · ${n.memberCount} BLOCKS</span>
          <span class="exp-chevron">expand group</span>
        </div>
        <div class="block-summary">
          <div class="block-title">${escHtml(n.title)}</div>
          <div style="font-size:10.5px;color:var(--chrome-muted);margin-top:4px;line-height:1.35;">${escHtml(memberPreview)}</div>
          <div class="block-presets" style="margin-top:6px;padding-top:5px;">
            <button class="block-preset-btn" data-preset="Explain how the blocks inside this @group work together, their shared dataflow, and side effects.">Explain Group</button>
            <button class="block-preset-btn" data-preset="Refine or rename the @group tags on the blocks in this group so their architectural boundary is clearer without changing executable code.">Regroup</button>
          </div>
        </div>`;
      card.querySelectorAll(".block-preset-btn").forEach((btn) => {
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          if (typeof window.__queueBlockPreset === "function") {
            window.__queueBlockPreset({
              nodeId: n.id,
              blockKind: "group",
              blockTitle: n.title,
              blockFn: "",
              filePath: "",
              startLine: "",
              endLine: "",
              group: n.groupName,
              scopeId: graph.id,
            }, btn.dataset.preset);
          }
        });
      });
      card.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        e.stopPropagation();
        const gKey = `${graph.id}::${n.groupName}`;
        uiState.expandedGroups[gKey] = true;
        renderGraphPipeline(uiState, graph.id);
      });
      attachCardInteractions(uiState, card, n.id);
      nodeLayer.appendChild(card);
      uiState.nodeElements[n.id] = card;
      return;
    }

    const fn = funcs[n.fn] || {};
    const isSub = Boolean(fn.isSubsystem);
    const isLib = Boolean(fn.isLibrary);
    const isInline = Boolean(n.isInline || fn.isInline);
    const card = document.createElement("div");
    card.className = `block-card ${isSub ? "subsystem" : isLib ? "library" : "leaf"}${isInline ? " inline-step" : ""}`;
    card.dataset.nid = n.id;
    card.dataset.fn = n.fn;

    const cases = fn.cases || [];
    const casesHtml = cases.length
      ? `<table class="cases-table">
           <thead><tr><th>Call / Input</th><th>Return / Output</th></tr></thead>
           <tbody>${cases.map((c) => `<tr><td>${escHtml(c.call)}</td><td>${escHtml(c.ret)}</td></tr>`).join("")}</tbody>
         </table>`
      : "";
    const notes = fn.notes || [];
    const notesHtml = notes.length
      ? `<div class="exp-notes">${notes.map((nt) => `<div class="exp-note">Note: ${escHtml(nt)}</div>`).join("")}</div>`
      : "";
    const consts = fn.constants || [];
    const constsHtml = consts.length
      ? `<table class="cases-table">
           <thead><tr><th>Constant</th><th>Value</th></tr></thead>
           <tbody>${consts.map((c) => `<tr><td class="case-in">${escHtml(c.name)}</td><td class="case-out">${escHtml(c.value)}</td></tr>`).join("")}</tbody>
         </table>`
      : "";
    const rawCode = fn.code || "";
    const codeCells = typeof splitCodeIntoCells === "function" ? splitCodeIntoCells(rawCode, fn.startLine || 1) : [];
    let codeBlockHtml = "";
    if (codeCells.length > 0) {
      codeBlockHtml = `<div class="exp-code-container code-cells-wrap">${codeCells.map((cell) => {
        const cellCodeHtml = cell.lines
          .map((item) => `<span class="ln">${item.ln}</span>${highlightCodeLine(item.text, fn.file || "", uiState.langPacksByExt)}`)
          .join("\n");
        const badgeLabel = cell.isPreamble ? "HEADER" : `CELL ${cell.index}`;
        const rangeLabel = cell.startLine === cell.endLine ? `L${cell.startLine}` : `L${cell.startLine}-L${cell.endLine}`;
        return `
          <div class="code-cell ${cell.isPreamble ? "preamble" : ""}">
            <div class="code-cell-head">
              <div class="code-cell-head-left">
                <span class="code-cell-badge">${badgeLabel}</span>
                <span class="code-cell-desc">${escHtml(cell.desc)}</span>
              </div>
              <div class="code-cell-meta">
                <span>${rangeLabel}</span>
                <span class="cell-toggle">collapse</span>
              </div>
            </div>
            <div class="code-cell-body">
              <pre class="exp-code">${cellCodeHtml}</pre>
            </div>
          </div>`;
      }).join("")}</div>`;
    } else {
      const codeLines = rawCode.split(/\r?\n/);
      const codeHtml = codeLines
        .map((l, i) => `<span class="ln">${(fn.startLine || 1) + i}</span>${highlightCodeLine(l, fn.file || "", uiState.langPacksByExt)}`)
        .join("\n");
      codeBlockHtml = `<div class="exp-code-container"><pre class="exp-code">${codeHtml}</pre></div>`;
    }

    const vInfo = uiState.blockVerifyResults[n.fn];
    const vBadge = vInfo
      ? (vInfo.status === "pass"
          ? `<span class="verify-dot" title="Verified ${vInfo.passed}/${vInfo.total} @example cases"></span>`
          : `<span class="verify-fail" title="Failed @example sandbox test">FAIL ${vInfo.passed}/${vInfo.total}</span>`)
      : "";
    const guardHtml = n.guard ? `<div><span class="guard-chip ${n.isError ? "err" : ""}">${escHtml(n.guard)}</span></div>` : "";
    const trigHtml = (n.triggers && n.triggers.length)
      ? `<div>${n.triggers.map((t) => `<span class="trigger-chip">TRIGGER: ${escHtml(t)}</span>`).join(" ")}</div>`
      : "";

    const blockKindLabel = isInline ? "inline" : isSub ? "subsystem" : isLib ? "library" : "function";
    const presetDefs = isLib
      ? [
          { label: "Explain", prompt: "Explain what this library call does here, its inputs, outputs, and any side effects." },
        ]
      : isInline
      ? [
          { label: "Explain", prompt: "Explain what this inline statement step does, what variables it reads/writes, and why it runs at this point." },
          { label: "Rename @cell", prompt: "Add or improve a concise 1-line @cell comment directly above this inline statement block describing its step (do NOT use @desc/@in/@out on inline statements, and do not change executable code)." },
          { label: "Extract Function", prompt: "Extract these inline statements into a well-named helper function with proper @desc, @in, and @out comments and call it from here." },
        ]
      : [
          { label: "Explain", prompt: "Explain what this function block does, its inputs, outputs, and side effects." },
          { label: "Split @cells", prompt: "Add concise 1-line @cell comments inside this function body to break it into clear logical steps without changing executable code." },
          { label: "Edit @desc/@in/@out", prompt: "Add or improve the @desc, @in, and @out comments directly above this function definition without changing executable code." },
          { label: "Group (@group)", prompt: "Assign a clear @group tag above this function and its closely related helpers so they collapse cleanly into a superblock." },
        ];
    const presetsHtml = `<div class="block-presets">${presetDefs.map((p) =>
      `<button class="block-preset-btn" data-preset="${escHtml(p.prompt)}">${escHtml(p.label)}</button>`
    ).join("")}</div>`;

    const stepHtml = n.stepOrder ? `<span class="step-badge">#${n.stepOrder}</span>` : "";
    card.innerHTML = `
      <div class="block-top-strip">
        <span>${stepHtml}${vBadge}${isSub ? "SUBSYSTEM" : isLib ? "LIB: " + escHtml(fn.libPkg || "library") : isInline ? "INLINE" : escHtml(fn.file || "block")}</span>
        <span class="exp-chevron">expand</span>
      </div>
      <div class="block-summary">
        <div class="block-title">${escHtml(n.title)}</div>
        ${trigHtml}
        ${guardHtml}
      </div>
      <div class="block-expanded-body">
        <div class="exp-desc">${escHtml(fn.desc || "Auto-detected function block.")}</div>
        <div class="exp-actions">
          ${isSub ? `<button class="exp-btn zoom" data-action="zoom">Zoom Into Subsystem</button>` : ""}
          ${!isLib && fn.filePath ? `<button class="exp-btn" data-action="edit">Edit Code &amp; Comments</button>` : ""}
          <button class="exp-btn primary" data-action="save" style="display:none;background:var(--green);color:#fff !important;border-color:var(--green);">Save to Disk</button>
          <button class="exp-btn accent" data-action="popout-editor" style="display:none;">Expand to Side Editor</button>
          <button class="exp-btn" data-action="cancel-edit" style="display:none;">Cancel</button>
          <button class="exp-btn" data-action="collapse">Collapse</button>
        </div>
        ${presetsHtml}
        ${casesHtml}
        ${constsHtml}
        ${notesHtml}
        ${codeBlockHtml}
        <div class="exp-editor-wrap">
          <pre class="exp-editor-pre" aria-hidden="true"></pre>
          <textarea class="exp-editor" spellcheck="false"></textarea>
        </div>
      </div>
    `;

    const customCol = resolveBlockColor(n.color || fn.color, dark);
    if (customCol) {
      card.style.borderColor = customCol.border;
      card.style.background = customCol.bg;
      const strip = card.querySelector(".block-top-strip");
      strip.style.background = customCol.strip;
      strip.style.color = customCol.text;
    }

    const zoomBtn = card.querySelector('[data-action="zoom"]');
    if (zoomBtn) {
      zoomBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        uiState.navStack.push(n.fn);
        renderBreadcrumbs(uiState);
        renderGraphPipeline(uiState, n.fn);
      });
    }
    if (isSub) {
      card.querySelector(".block-summary").addEventListener("dblclick", (e) => {
        e.stopPropagation();
        uiState.navStack.push(n.fn);
        renderBreadcrumbs(uiState);
        renderGraphPipeline(uiState, n.fn);
      });
    }
    card.querySelectorAll(".block-preset-btn").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        if (typeof window.__queueBlockPreset === "function") {
          window.__queueBlockPreset({
            nodeId: n.id,
            blockKind: blockKindLabel,
            blockTitle: n.title,
            blockFn: n.fn || "",
            filePath: fn.filePath || "",
            startLine: fn.metaStartLine || fn.startLine || "",
            endLine: fn.endLine || "",
            group: n.group || fn.group || "",
            scopeId: graph.id,
          }, btn.dataset.preset);
        }
      });
    });

    card.querySelector('[data-action="collapse"]').addEventListener("click", (e) => {
      e.stopPropagation();
      card.classList.remove("expanded");
      card.querySelector(".exp-chevron").textContent = "expand";
      const boxes = reflowBlockPositions(uiState);
      drawSignalWires(uiState, boxes);
    });

    card.querySelectorAll(".code-cell-head").forEach((head) => {
      head.addEventListener("click", (e) => {
        e.stopPropagation();
        const cellEl = head.closest(".code-cell");
        if (!cellEl) return;
        const collapsed = cellEl.classList.toggle("collapsed");
        const tog = head.querySelector(".cell-toggle");
        if (tog) tog.textContent = collapsed ? "expand" : "collapse";
        const boxes = reflowBlockPositions(uiState);
        drawSignalWires(uiState, boxes);
      });
    });

    const editBtn = card.querySelector('[data-action="edit"]');
    const saveBtn = card.querySelector('[data-action="save"]');
    const popoutBtn = card.querySelector('[data-action="popout-editor"]');
    const cancelBtn = card.querySelector('[data-action="cancel-edit"]');
    const codePre = card.querySelector(".exp-code-container");
    const editorWrap = card.querySelector(".exp-editor-wrap");
    const editorPre = card.querySelector(".exp-editor-pre");
    const editorTa = card.querySelector(".exp-editor");
    const syncInlineHighlight = () => {
      if (!editorPre || !editorTa) return;
      editorPre.innerHTML = editorTa.value.split("\n").map((l) => highlightCodeLine(l, fn.file || "", uiState.langPacksByExt)).join("\n") + "\n";
      editorPre.scrollTop = editorTa.scrollTop;
      editorPre.scrollLeft = editorTa.scrollLeft;
    };
    if (editBtn && editorTa && editorWrap) {
      editorTa.addEventListener("input", syncInlineHighlight);
      editorTa.addEventListener("scroll", () => {
        if (editorPre) { editorPre.scrollTop = editorTa.scrollTop; editorPre.scrollLeft = editorTa.scrollLeft; }
      });
      editBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        editorTa.value = fn.editableSource || fn.code || "";
        syncInlineHighlight();
        codePre.style.display = "none";
        editorWrap.classList.add("active");
        editBtn.style.display = "none";
        saveBtn.style.display = "inline-block";
        if (popoutBtn) popoutBtn.style.display = "inline-block";
        cancelBtn.style.display = "inline-block";
        const boxes = reflowBlockPositions(uiState);
        drawSignalWires(uiState, boxes);
        editorTa.focus();
        if (document.getElementById("codePane").classList.contains("visible") && fn.filePath) {
          openFileInSideEditor(uiState, fn.filePath, fn.file, fn.metaStartLine || fn.startLine, fn.endLine);
        }
      });
      if (popoutBtn) {
        popoutBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          if (fn.filePath) openFileInSideEditor(uiState, fn.filePath, fn.file, fn.metaStartLine || fn.startLine, fn.endLine);
        });
      }
      cancelBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        editorWrap.classList.remove("active");
        codePre.style.display = "block";
        editBtn.style.display = "inline-block";
        saveBtn.style.display = "none";
        if (popoutBtn) popoutBtn.style.display = "none";
        cancelBtn.style.display = "none";
        const boxes = reflowBlockPositions(uiState);
        drawSignalWires(uiState, boxes);
      });
      saveBtn.addEventListener("click", async (e) => {
        e.stopPropagation();
        saveBtn.textContent = "Saving...";
        const res = await fetch("/api/save-block", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            filePath: fn.filePath,
            startLine: fn.metaStartLine || fn.startLine,
            endLine: fn.endLine,
            newContent: editorTa.value,
          }),
        });
        const data = await res.json();
        if (!data.ok) {
          alert("Save failed: " + data.error);
          saveBtn.textContent = "Save to Disk";
          return;
        }
        await refreshActiveGraphFromDisk(uiState, `Saved changes to ${fn.file} and refreshed diagram.`);
      });
    }

    attachCardInteractions(uiState, card, n.id);
    nodeLayer.appendChild(card);
    uiState.nodeElements[n.id] = card;
  });

  // Global State / Data Store cards on the bottom State Bus
  (graph.stores || []).forEach((st) => {
    const sv = savedOffsets[st.id] || {};
    uiState.nodePositions[st.id] = { x: 0, y: 0, col: -1, dx: sv.dx || 0, dy: sv.dy || 0, isStore: true };
    const card = document.createElement("div");
    card.className = "block-card store";
    card.dataset.nid = st.id;
    card.dataset.storeVar = st.var;

    const buildStoreBody = () => {
      const liveSnake = typeof window !== "undefined" ? window.__liveSnakeState : null;
      const schema = lookupSignalSchema(uiState, st.var, liveSnake);
      const typeLabel = st.typeHint || schema.type;
      return `
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
          <span class="sig-pop-type">${escHtml(typeLabel)}</span>
          <button class="exp-btn" data-action="collapse">Collapse</button>
        </div>
        <table class="sig-field-table">
          <tbody>${schema.fields.map((f) => f.name
            ? `<tr><td>${escHtml(f.name)}</td><td>${escHtml(f.value)}</td></tr>`
            : `<tr><td colspan="2" style="font-weight:400;">${escHtml(f.value)}</td></tr>`
          ).join("")}</tbody>
        </table>`;
    };

    card.innerHTML = `
      <div class="block-top-strip">
        <span>GLOBAL STATE</span>
        <span class="exp-chevron">inspect</span>
      </div>
      <div class="block-summary"><div class="block-title">${escHtml(st.var)}</div></div>
      <div class="block-expanded-body">${buildStoreBody()}</div>
    `;
    const wireStoreCollapse = () => {
      const btn = card.querySelector('[data-action="collapse"]');
      if (btn) {
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          card.classList.remove("expanded");
          card.querySelector(".exp-chevron").textContent = "inspect";
          const boxes = reflowBlockPositions(uiState);
          drawSignalWires(uiState, boxes);
        });
      }
    };
    card._refreshStoreBody = () => {
      card.querySelector(".block-expanded-body").innerHTML = buildStoreBody();
      wireStoreCollapse();
    };
    wireStoreCollapse();
    attachCardInteractions(uiState, card, st.id);
    nodeLayer.appendChild(card);
    uiState.nodeElements[st.id] = card;
  });

  const cardCount = graph.nodes.length + (graph.stores || []).length;
  return cardCount;
}

// @desc Draws all orthogonal SVG signal wires (env rail, forward/bypass, feedback rail, output rail, and Global State bus) plus collision-free split output/input pins.
// @in uiState: Object - Shared IDE state
// @in boxes: Object - Measured block bounding boxes from reflowBlockPositions
// @out wireCount: number - Number of SVG wire paths rendered
// @reads uiState: read currentGraph, lastTracedFns, openSignalKey
// @group Renderer | Wires
// @color green
function drawSignalWires(uiState, boxes) {
  const graph = uiState.currentGraph;
  if (!graph) return 0;
  const svg = document.getElementById("wireSvg");
  const labelLayer = document.getElementById("labelLayer");
  svg.innerHTML = "";
  labelLayer.innerHTML = "";

  const nodes = graph.nodes;
  let maxX = 900, maxY = 520;
  Object.values(boxes).forEach((b) => {
    maxX = Math.max(maxX, b.x + b.w + 190);
    maxY = Math.max(maxY, b.y + b.h + 140);
  });
  const stage = document.getElementById("stage");
  // In Flow view, draw crisp execution-order arrows (#1 -> #2 -> #3 ...)
  if (uiState.viewMode === "flow" && nodes.length >= 2) {
    const ordered = [...nodes].sort((a, b) => (a.stepOrder || 0) - (b.stepOrder || 0));
    for (let i = 0; i < ordered.length - 1; i++) {
      const a = boxes[ordered[i].id], b = boxes[ordered[i + 1].id];
      if (!a || !b) continue;
      let d = "";
      if (a.col === b.col) {
        const cx = a.x + a.w / 2;
        d = `M ${cx} ${a.y + a.h} L ${cx} ${b.y - 2}`;
      } else {
        const sx = a.x + a.w, sy = a.y + a.h / 2;
        const tx = b.x - 2, ty = b.y + b.h / 2;
        const mx = (sx + tx) / 2;
        d = `M ${sx} ${sy} L ${mx} ${sy} L ${mx} ${ty} L ${tx} ${ty}`;
      }
      svg.appendChild(makeSvgEl("path", {
        d, class: "svg-wire seq-flow", "data-from": ordered[i].id, "data-to": ordered[i + 1].id,
        "marker-end": "url(#arrow-env)",
      }));
      wireCount++;
    }
  }

  stage.style.width = `${maxX}px`;
  stage.style.height = `${maxY}px`;
  svg.setAttribute("width", maxX);
  svg.setAttribute("height", maxY);

  const dark = isDarkTheme();
  const defs = makeSvgEl("defs");
  const addMarker = (id, color) => {
    const mk = makeSvgEl("marker", { id, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" });
    mk.appendChild(makeSvgEl("path", { d: "M 0 1.2 L 10 5 L 0 8.8 z", fill: color }));
    defs.appendChild(mk);
  };
  addMarker("arrow-wire", dark ? "#ffffff" : "#334155");
  addMarker("arrow-env", dark ? "#38bdf8" : "#0284c7");
  addMarker("arrow-fb", "#d97706");
  addMarker("arrow-out", dark ? "#34d399" : "#059669");
  addMarker("arrow-store-w", "#d97706");
  addMarker("arrow-store-r", dark ? "#38bdf8" : "#0284c7");
  addMarker("arrow-enable", dark ? "#c084fc" : "#9333ea");
  addMarker("arrow-traced", "#10b981");
  svg.appendChild(defs);

  // @cell Drawing non-overlapping dashed @group containers
  const groupBuckets = {};
  nodes.forEach((n) => {
    if (!n.group || !boxes[n.id]) return;
    if (!groupBuckets[n.group]) groupBuckets[n.group] = [];
    groupBuckets[n.group].push({ id: n.id, box: boxes[n.id] });
  });
  const rectOverlaps = (a, b) => !(a.x2 <= b.x1 || a.x1 >= b.x2 || a.y2 <= b.y1 || a.y1 >= b.y2);
  const placedGroupRects = [];
  Object.entries(groupBuckets).forEach(([gLabel, items]) => {
    const otherBoxes = nodes.filter((n) => n.group !== gLabel && boxes[n.id]).map((n) => {
      const b = boxes[n.id];
      return { x1: b.x - 16, y1: b.y - 24, x2: b.x + b.w + 16, y2: b.y + b.h + 16 };
    });
    // Partition into contiguous clusters so a group box never swallows or crosses unrelated nodes/groups
    const clusters = [];
    items.forEach((it) => {
      let merged = false;
      for (const cl of clusters) {
        const candList = [...cl, it];
        const candRect = {
          x1: Math.min(...candList.map((c) => c.box.x)) - 20,
          y1: Math.min(...candList.map((c) => c.box.y)) - 28,
          x2: Math.max(...candList.map((c) => c.box.x + c.box.w)) + 20,
          y2: Math.max(...candList.map((c) => c.box.y + c.box.h)) + 18,
        };
        if (!otherBoxes.some((ob) => rectOverlaps(candRect, ob)) && !placedGroupRects.some((pg) => rectOverlaps(candRect, pg))) {
          cl.push(it);
          merged = true;
          break;
        }
      }
      if (!merged) clusters.push([it]);
    });

    clusters.forEach((cl) => {
      let gx1 = Math.min(...cl.map((c) => c.box.x)) - 20;
      let gy1 = Math.min(...cl.map((c) => c.box.y)) - 28;
      let gx2 = Math.max(...cl.map((c) => c.box.x + c.box.w)) + 20;
      let gy2 = Math.max(...cl.map((c) => c.box.y + c.box.h)) + 18;
      for (const pg of placedGroupRects) {
        if (rectOverlaps({ x1: gx1, y1: gy1, x2: gx2, y2: gy2 }, pg)) {
          if (gy1 < pg.y2 && gy2 > pg.y2) gy1 = Math.min(Math.min(...cl.map((c) => c.box.y)) - 8, pg.y2 + 6);
          if (gy2 > pg.y1 && gy1 < pg.y1) gy2 = Math.max(Math.max(...cl.map((c) => c.box.y + c.box.h)) + 6, pg.y1 - 6);
          if (gx1 < pg.x2 && gx2 > pg.x2) gx1 = Math.min(Math.min(...cl.map((c) => c.box.x)) - 8, pg.x2 + 6);
          if (gx2 > pg.x1 && gx1 < pg.x1) gx2 = Math.max(Math.max(...cl.map((c) => c.box.x + c.box.w)) + 6, pg.x1 - 6);
        }
      }
      placedGroupRects.push({ x1: gx1, y1: gy1, x2: gx2, y2: gy2 });
      const gRect = makeSvgEl("rect", {
        x: gx1, y: gy1, width: Math.max(40, gx2 - gx1), height: Math.max(40, gy2 - gy1), rx: 8,
        class: "group-box", "data-group": gLabel,
        fill: dark ? "rgba(30,41,59,0.28)" : "rgba(255,255,255,0.42)",
        stroke: dark ? "#f87171" : "#dc2626", "stroke-width": 1.4, "stroke-dasharray": "6 4",
      });
      const gText = makeSvgEl("text", {
        x: gx1 + 12, y: gy1 + 16, class: "group-label", "data-group": gLabel,
        fill: dark ? "#fca5a5" : "#b91c1c", "font-size": 10.5, "font-weight": 700,
        style: items.length >= 2 ? "cursor:pointer;" : "",
      }, items.length >= 2 ? `${gLabel}  [collapse]` : gLabel);
      const enterGroup = () => setHoverFocus(uiState, `__group__:${gLabel}`);
      const leaveGroup = () => {
        if (uiState.hoveredNodeId === `__group__:${gLabel}`) setHoverFocus(uiState, null);
      };
      if (items.length >= 2) {
        gText.addEventListener("click", (e) => {
          e.stopPropagation();
          const gKey = `${graph.id}::${gLabel}`;
          uiState.expandedGroups[gKey] = false;
          renderGraphPipeline(uiState, graph.id);
        });
      }
      gRect.addEventListener("mouseenter", enterGroup);
      gRect.addEventListener("mouseleave", leaveGroup);
      gText.addEventListener("mouseenter", enterGroup);
      gText.addEventListener("mouseleave", leaveGroup);
      svg.appendChild(gRect);
      svg.appendChild(gText);
    });
  });

  // @cell Drawing purple dashed LOOP containers around blocks inside for/while loops (label placed at bottom-left so it never overlaps top-left @group headers)
  const loopBuckets = {};
  nodes.forEach((n) => {
    if (!n.inLoop || !boxes[n.id]) return;
    const lKey = n.loopHeader || "loop";
    if (!loopBuckets[lKey]) loopBuckets[lKey] = [];
    loopBuckets[lKey].push({ id: n.id, box: boxes[n.id] });
  });
  const loopPillBounds = [];
  Object.entries(loopBuckets).forEach(([lHeader, items]) => {
    const lx1 = Math.min(...items.map((c) => c.box.x)) - 14;
    const ly1 = Math.min(...items.map((c) => c.box.y)) - 12;
    const lx2 = Math.max(...items.map((c) => c.box.x + c.box.w)) + 14;
    const ly2 = Math.max(...items.map((c) => c.box.y + c.box.h)) + 42;
    const lblText = `LOOP: ${lHeader}`;
    const pillW = Math.max(96, lblText.length * 6.3 + 14);
    const boxW = Math.max(40, lx2 - lx1, pillW + 16);
    svg.appendChild(makeSvgEl("rect", {
      x: lx1, y: ly1, width: boxW, height: Math.max(40, ly2 - ly1), rx: 8,
      class: "loop-box",
      fill: dark ? "rgba(192,132,252,0.11)" : "rgba(147,51,234,0.08)",
      stroke: dark ? "#d8b4fe" : "#7e22ce", "stroke-width": 1.6, "stroke-dasharray": "5 3",
    }));
    svg.appendChild(makeSvgEl("rect", {
      x: lx1 + 8, y: ly2 - 20, width: pillW, height: 16, rx: 4,
      fill: dark ? "#2e1065" : "#f3e8ff", stroke: dark ? "#d8b4fe" : "#7e22ce", "stroke-width": 1,
    }));
    svg.appendChild(makeSvgEl("text", {
      x: lx1 + 14, y: ly2 - 9, class: "loop-label",
      fill: dark ? "#f3e8ff" : "#581c87", "font-size": 10, "font-weight": 700,
    }, lblText));
    loopPillBounds.push({ x1: lx1 + 5, y1: ly2 - 23, x2: lx1 + 11 + pillW, y2: ly2 - 1 });
  });

  const bundleEdges = (rawEdges) => {
    const map = new Map();
    rawEdges.forEach((e) => {
      const key = `${e.from}=>${e.to}|${e.feedback ? 1 : 0}`;
      if (!map.has(key)) map.set(key, { ...e, signals: [e.label] });
      else if (!map.get(key).signals.includes(e.label)) map.get(key).signals.push(e.label);
    });
    return Array.from(map.values());
  };
  const regularEdges = graph.edges.filter((e) => !e.storeRole && !e.enableEdge);
  const storeEdges = graph.edges.filter((e) => e.storeRole);
  const enableEdges = graph.edges.filter((e) => e.enableEdge);
  const nodeById = {};
  nodes.forEach((n) => { nodeById[n.id] = n; });
  const isBackwardEdge = (e) => {
    if (e.feedback) return true;
    const a = boxes[e.from], b = boxes[e.to];
    if (!a || !b) return false;
    if (a.col > b.col) return true;
    if (a.x > b.x + 20) return true;
    const na = nodeById[e.from], nb = nodeById[e.to];
    if (a.col === b.col && na && nb && (na.stepOrder || 0) > (nb.stepOrder || 0)) return true;
    return false;
  };
  const bundled = bundleEdges(regularEdges);
  const forwardEdges = bundled.filter((e) => !isBackwardEdge(e));
  const backwardEdges = bundled.filter((e) => isBackwardEdge(e));

  const envByTarget = new Map();
  (graph.envInputs || []).forEach((ev) => {
    if (!envByTarget.has(ev.to)) envByTarget.set(ev.to, []);
    if (!envByTarget.get(ev.to).includes(ev.label)) envByTarget.get(ev.to).push(ev.label);
  });
  const bundledEnv = Array.from(envByTarget.entries()).map(([to, signals]) => ({ to, signals }));

  const inCounts = {}, outCounts = {}, inUsed = {}, outUsed = {};
  nodes.forEach((n) => { inCounts[n.id] = 0; outCounts[n.id] = 0; inUsed[n.id] = 0; outUsed[n.id] = 0; });
  bundledEnv.forEach((e) => { inCounts[e.to] = (inCounts[e.to] || 0) + 1; });
  forwardEdges.forEach((e) => { outCounts[e.from]++; inCounts[e.to]++; });
  (graph.finalOutputs || []).forEach((o) => { outCounts[o.from]++; });

  const nextPortY = (nid, side) => {
    const b = boxes[nid];
    const total = side === "in" ? inCounts[nid] : outCounts[nid];
    const idx = side === "in" ? inUsed[nid]++ : outUsed[nid]++;
    if (total <= 1) return b.y + Math.min(b.h / 2, 54);
    const pad = 10;
    const neededSpan = (total - 1) * 26;
    const span = Math.max(Math.min(b.h - pad * 2, Math.max(96, neededSpan)), Math.min(b.h - 12, neededSpan));
    return b.y + pad + (span * idx) / (total - 1);
  };

  const placedPins = [];
  const blockBounds = [
    ...Object.values(boxes).map((b) => ({ x1: b.x - 3, y1: b.y - 3, x2: b.x + b.w + 3, y2: b.y + b.h + 3 })),
    ...loopPillBounds,
  ];

  const placePinGroup = (x, y, items, cls, alignCls, wireKey, fromId = "", toId = "", clickable = true) => {
    const estW = items.reduce((acc, it) => acc + Math.max(30, it.text.length * 6.8 + 16), 0) + Math.max(0, items.length - 1) * 4;
    const safeY = findFreePinY(x, y, estW, alignCls, placedPins, blockBounds);
    const wrap = document.createElement("div");
    wrap.className = `signal-group ${alignCls}`;
    if (fromId) wrap.dataset.from = fromId;
    if (toId) wrap.dataset.to = toId;
    wrap.style.left = `${x}px`;
    wrap.style.top = `${safeY}px`;
    items.forEach(({ text, lookup }, sIdx) => {
      const sigKey = `${wireKey}:${sIdx}:${text}`;
      const chip = document.createElement("div");
      chip.className = `signal-chip ${cls} ${clickable && uiState.openSignalKey === sigKey ? "open" : ""}`;
      chip.textContent = text;
      if (clickable) chip.title = "Click to inspect type / fields";

      if (clickable && uiState.openSignalKey === sigKey) {
        wrap.classList.add("has-open");
        const liveSnake = typeof window !== "undefined" ? window.__liveSnakeState : null;
        const schema = lookupSignalSchema(uiState, lookup, liveSnake);
        const pop = document.createElement("div");
        pop.className = "signal-popover";
        pop.innerHTML = `
          <div class="sig-pop-head">
            <strong style="font-size:12px;">${escHtml(text)}</strong>
            <span class="sig-pop-type">${escHtml(schema.type)}</span>
          </div>
          <table class="sig-field-table">
            <tbody>${schema.fields.map((f) => f.name
              ? `<tr><td>${escHtml(f.name)}</td><td>${escHtml(f.value)}</td></tr>`
              : `<tr><td colspan="2" style="font-weight:400;">${escHtml(f.value)}</td></tr>`
            ).join("")}</tbody>
          </table>`;
        pop.addEventListener("click", (e) => e.stopPropagation());
        chip.appendChild(pop);
      }

      if (clickable) {
        chip.addEventListener("click", (e) => {
          e.stopPropagation();
          uiState.openSignalKey = uiState.openSignalKey === sigKey ? null : sigKey;
          drawSignalWires(uiState, boxes);
        });
      }
      wrap.appendChild(chip);
    });
    labelLayer.appendChild(wrap);
  };

  const colRight = {};
  nodes.forEach((n) => {
    const b = boxes[n.id];
    colRight[b.col] = Math.max(colRight[b.col] || 0, b.x + b.w);
  });

  let wireCount = 0;
  // @cell Routing Left Environment Input Rail
  const ENV_RAIL_X = 24;
  let lastEnvClearY = 0;
  bundledEnv.forEach((env, idx) => {
    const b = boxes[env.to];
    if (!b) return;
    const py = nextPortY(env.to, "in");
    const pairs = env.signals.map(splitPinPair);
    const hasDistinct = pairs.some((p) => p.outName !== p.inName);
    const estW = (arr) => arr.reduce((acc, s) => acc + Math.max(30, s.length * 6.8 + 16), 0) + Math.max(0, arr.length - 1) * 4;
    const srcW = estW(pairs.map((p) => p.outName));
    const dstW = estW(pairs.map((p) => p.inName));
    const availW = b.x - ENV_RAIL_X - 24;
    const useSingleMapped = hasDistinct && b.col === 0 && (srcW + dstW + 28 > availW);
    const mappedItems = pairs.map((p) => ({
      text: p.outName !== p.inName ? `${p.outName} → ${p.inName}` : p.inName,
      lookup: p.full,
    }));
    let d = "", startY = py;
    if (b.col === 0) {
      const lineStartX = useSingleMapped ? Math.min(ENV_RAIL_X, b.x - estW(mappedItems.map((m) => m.text)) - 20) : ENV_RAIL_X;
      d = `M ${lineStartX} ${py} L ${b.x - 2} ${py}`;
    } else {
      const earlierBoxes = nodes.map((n) => boxes[n.id]).filter((bx) => bx.col < b.col);
      const baseClearY = Math.max(py, ...earlierBoxes.map((bx) => bx.y + bx.h)) + 34;
      const clearY = lastEnvClearY > 0 ? Math.max(baseClearY, lastEnvClearY + 32) : baseClearY;
      lastEnvClearY = clearY;
      startY = clearY;
      maxY = Math.max(maxY, clearY + 60);
      const turnX = Math.max((colRight[b.col - 1] || b.x - 60) + 22, b.x - 44);
      d = `M ${ENV_RAIL_X} ${clearY} L ${turnX} ${clearY} L ${turnX} ${py} L ${b.x - 2} ${py}`;
    }
    svg.appendChild(makeSvgEl("path", { d, class: "svg-wire env", "data-to": env.to, "marker-end": "url(#arrow-env)" }));
    wireCount++;
    if (hasDistinct) {
      if (!useSingleMapped) {
        placePinGroup(ENV_RAIL_X + 6, startY - 2, pairs.map((p) => ({ text: p.outName, lookup: p.full })), "env", "pin-out", `env_src_${idx}`, "", env.to);
        placePinGroup(b.x - 10, py - 2, pairs.map((p) => ({ text: p.inName, lookup: p.full })), "env pin-in-style", "pin-in", `env_dst_${idx}`, "", env.to);
      } else {
        // Short env wire: keep a single clear "src → param" label directly on the input arrow (no orphan floating row)
        placePinGroup(b.x - 10, py - 2, mappedItems, "env pin-in-style", "pin-in", `env_dst_${idx}`, "", env.to);
      }
    } else {
      placePinGroup(b.x - 10, py - 2, pairs.map((p) => ({ text: p.inName, lookup: p.full })), "env pin-in-style", "pin-in", `env_dst_${idx}`, "", env.to);
    }
  });

  // @cell Routing Forward and Bypass Signal Wires
  let bypassLane = 0;
  const gutterCount = {};
  forwardEdges.forEach((e, idx) => {
    const a = boxes[e.from], b = boxes[e.to];
    if (!a || !b) return;
    const sy = nextPortY(e.from, "out");
    const ty = nextPortY(e.to, "in");
    const sx = a.x + a.w, tx = b.x - 2;
    const srcFn = (nodes.find((n) => n.id === e.from) || {}).fn || "";
    const isTraced = uiState.lastTracedFns.includes(srcFn);
    const gutterLeft = Math.max(sx, colRight[a.col] || sx) + 28;
    let d = "";
    if (b.col - a.col > 1 && tx > gutterLeft + 40) {
      const laneY = Math.max(18, Math.min(a.y, b.y) - 38 - bypassLane * 24);
      bypassLane++;
      const stubOut = gutterLeft + (idx % 3) * 14;
      const stubIn = tx - 28 - (idx % 3) * 10;
      d = `M ${sx} ${sy} L ${stubOut} ${sy} L ${stubOut} ${laneY} L ${stubIn} ${laneY} L ${stubIn} ${ty} L ${tx} ${ty}`;
    } else if (tx >= gutterLeft + 20) {
      const gIdx = gutterCount[a.col] || 0;
      gutterCount[a.col] = gIdx + 1;
      const midX = gutterLeft + Math.max(24, (tx - 28) - gutterLeft) * Math.min(0.85, 0.28 + (gIdx % 4) * 0.22);
      d = `M ${sx} ${sy} L ${midX} ${sy} L ${midX} ${ty} L ${tx} ${ty}`;
    } else {
      const midY = (a.y + a.h + b.y) / 2;
      d = `M ${sx} ${sy} L ${sx + 24} ${sy} L ${sx + 24} ${midY} L ${tx - 24} ${midY} L ${tx - 24} ${ty} L ${tx} ${ty}`;
    }
    svg.appendChild(makeSvgEl("path", {
      d, class: `svg-wire ${isTraced ? "traced" : ""}`, "data-from": e.from, "data-to": e.to,
      "marker-end": isTraced ? "url(#arrow-traced)" : "url(#arrow-wire)",
    }));
    wireCount++;
    const pairs = e.signals.map(splitPinPair);
    placePinGroup(sx + 8, sy - 2, pairs.map((p) => ({ text: p.outName, lookup: p.full })), "pin-out-style", "pin-out", `fwd_out_${idx}`, e.from, e.to);
    placePinGroup(tx - 10, ty - 2, pairs.map((p) => ({ text: p.inName, lookup: p.full })), "pin-in-style", "pin-in", `fwd_in_${idx}`, e.from, e.to);
  });

  // @cell Routing Backward / Feedback Signal Wires (bottom-to-bottom if later block sits higher, top-to-top if later block sits lower)
  const allBoxList = Object.values(boxes);
  const edgeSlotOut = {}, edgeSlotIn = {};
  const nextEdgeX = (box, key, baseFrac, stepDir) => {
    const k = `${box.x}:${box.y}:${key}`;
    const n = edgeSlotOut[k] || 0;
    edgeSlotOut[k] = n + 1;
    const frac = Math.max(0.18, Math.min(0.84, baseFrac + stepDir * n * 0.14));
    return box.x + box.w * frac;
  };
  const nextTargetX = (box, key, baseFrac, stepDir) => {
    const k = `${box.x}:${box.y}:${key}`;
    const n = edgeSlotIn[k] || 0;
    edgeSlotIn[k] = n + 1;
    const frac = Math.max(0.16, Math.min(0.82, baseFrac + stepDir * n * 0.14));
    return box.x + box.w * frac;
  };
  let botBackLane = 0, topBackLane = 0;
  backwardEdges.forEach((e, idx) => {
    const a = boxes[e.from], b = boxes[e.to];
    if (!a || !b) return;
    const isFb = !!e.feedback;
    const srcFn = (nodeById[e.from] || {}).fn || "";
    const isTraced = !isFb && uiState.lastTracedFns.includes(srcFn);
    const wireCls = isFb ? "svg-wire feedback" : `svg-wire ${isTraced ? "traced" : ""}`;
    const markerEnd = isFb ? "url(#arrow-fb)" : (isTraced ? "url(#arrow-traced)" : "url(#arrow-wire)");
    const outPinCls = isFb ? "feedback pin-out-style" : "pin-out-style";
    const inPinCls = isFb ? "feedback pin-in-style" : "pin-in-style";

    // Rule: if later (source) block sits higher (or same row), use bottom-to-bottom edges;
    // if later (source) block sits lower, use upper (top-to-top) edges.
    const useBottomEdges = a.y <= b.y;
    let d = "", sx = 0, sy = 0, tx = 0, ty = 0;

    if (useBottomEdges) {
      sx = nextEdgeX(a, "bot", 0.72, -1);
      sy = a.y + a.h;
      tx = nextTargetX(b, "bot", 0.28, 1);
      ty = b.y + b.h + 2;
      const spanL = Math.min(sx, tx) - 10, spanR = Math.max(sx, tx) + 10;
      const blockingSpan = allBoxList.filter((bx) => bx.x < spanR && bx.x + bx.w > spanL && bx.y + bx.h >= Math.min(sy, ty) - 10);
      const baseBottom = Math.max(a.y + a.h, b.y + b.h, ...blockingSpan.map((bx) => bx.y + bx.h));
      const railY = baseBottom + 36 + botBackLane * 36;
      const blockedVertically = allBoxList.some((bx) => bx !== a && sx >= bx.x - 4 && sx <= bx.x + bx.w + 4 && bx.y >= sy - 4 && bx.y < railY);
      if (blockedVertically) {
        const clearX = Math.max(a.x + a.w, b.x + b.w) + 28 + botBackLane * 14;
        const stepY = sy + 16;
        d = `M ${sx} ${sy} L ${sx} ${stepY} L ${clearX} ${stepY} L ${clearX} ${railY} L ${tx} ${railY} L ${tx} ${ty}`;
        maxX = Math.max(maxX, clearX + 60);
      } else {
        d = `M ${sx} ${sy} L ${sx} ${railY} L ${tx} ${railY} L ${tx} ${ty}`;
      }
      botBackLane++;
      maxY = Math.max(maxY, railY + 60);
      svg.appendChild(makeSvgEl("path", { d, class: wireCls, "data-from": e.from, "data-to": e.to, "marker-end": markerEnd }));
      wireCount++;
      const pairs = e.signals.map(splitPinPair);
      placePinGroup(sx + 6, sy + 4, pairs.map((p) => ({ text: p.outName, lookup: p.full })), outPinCls, "pin-out", `fb_out_${idx}`, e.from, e.to);
      placePinGroup(tx - 6, ty + 4, pairs.map((p) => ({ text: p.inName, lookup: p.full })), inPinCls, "pin-in", `fb_in_${idx}`, e.from, e.to);
    } else {
      sx = nextEdgeX(a, "top", 0.72, -1);
      sy = a.y;
      tx = nextTargetX(b, "top", 0.28, 1);
      ty = b.y - 2;
      const spanL = Math.min(sx, tx) - 10, spanR = Math.max(sx, tx) + 10;
      const blockingSpan = allBoxList.filter((bx) => bx.x < spanR && bx.x + bx.w > spanL && bx.y <= Math.max(sy, ty) + 10 && bx.y + bx.h >= Math.min(sy, ty) - 36);
      const baseTop = Math.min(a.y, b.y, ...blockingSpan.map((bx) => bx.y));
      const railY = Math.max(12, baseTop - 32 - topBackLane * 30);
      const blockedVertically = allBoxList.some((bx) => bx !== a && sx >= bx.x - 4 && sx <= bx.x + bx.w + 4 && bx.y + bx.h <= sy + 4 && bx.y + bx.h > railY);
      if (blockedVertically) {
        const clearX = Math.max(a.x + a.w, b.x + b.w) + 28 + topBackLane * 14;
        const stepY = Math.max(12, sy - 16);
        d = `M ${sx} ${sy} L ${sx} ${stepY} L ${clearX} ${stepY} L ${clearX} ${railY} L ${tx} ${railY} L ${tx} ${ty}`;
        maxX = Math.max(maxX, clearX + 60);
      } else {
        d = `M ${sx} ${sy} L ${sx} ${railY} L ${tx} ${railY} L ${tx} ${ty}`;
      }
      topBackLane++;
      svg.appendChild(makeSvgEl("path", { d, class: wireCls, "data-from": e.from, "data-to": e.to, "marker-end": markerEnd }));
      wireCount++;
      const pairs = e.signals.map(splitPinPair);
      placePinGroup(sx + 6, sy - 4, pairs.map((p) => ({ text: p.outName, lookup: p.full })), outPinCls, "pin-out", `fb_out_${idx}`, e.from, e.to);
      placePinGroup(tx - 6, ty - 4, pairs.map((p) => ({ text: p.inName, lookup: p.full })), inPinCls, "pin-in", `fb_in_${idx}`, e.from, e.to);
    }
  });

  // 4. Right Output Rail
  const maxBlockRight = Math.max(400, ...nodes.map((n) => boxes[n.id].x + boxes[n.id].w));
  const OUT_RAIL_X = maxBlockRight + 115;
  let outSkipLane = 0;
  (graph.finalOutputs || []).forEach((o, idx) => {
    const b = boxes[o.from];
    if (!b) return;
    const py = nextPortY(o.from, "out");
    const sx = b.x + b.w;
    const blocking = nodes.map((n) => boxes[n.id]).filter((bx) => bx.col > b.col && py >= bx.y - 12 && py <= bx.y + bx.h + 12);
    let d = "";
    if (blocking.length === 0) {
      d = `M ${sx} ${py} L ${OUT_RAIL_X} ${py}`;
    } else {
      const clearY = Math.max(...blocking.map((bx) => bx.y + bx.h)) + 32 + outSkipLane * 30;
      outSkipLane++;
      maxY = Math.max(maxY, clearY + 60);
      const turnX = Math.max(sx + 24, (colRight[b.col] || sx) + 24);
      d = `M ${sx} ${py} L ${turnX} ${py} L ${turnX} ${clearY} L ${OUT_RAIL_X} ${clearY}`;
    }
    svg.appendChild(makeSvgEl("path", { d, class: "svg-wire out", "data-from": o.from, "marker-end": "url(#arrow-out)" }));
    wireCount++;
    placePinGroup(sx + 8, py - 2, [{ text: o.label, lookup: o.label }], "out pin-out-style", "pin-out", `out_${idx}`, o.from, "");
  });

  // @cell Routing Global State 2-Highway Bus (1 Write Highway + 1 Read Highway per store)
  const blkWriteTot = {}, blkReadTot = {}, blkWriteUsed = {}, blkReadUsed = {};
  storeEdges.forEach((e) => {
    const isWrite = e.storeRole === "write";
    const blkId = isWrite ? e.from : e.to;
    if (isWrite) blkWriteTot[blkId] = (blkWriteTot[blkId] || 0) + 1;
    else blkReadTot[blkId] = (blkReadTot[blkId] || 0) + 1;
  });

  const storeWColor = dark ? "#f59e0b" : "#d97706";
  const storeRColor = dark ? "#38bdf8" : "#0284c7";
  const storesById = {};
  (graph.stores || []).forEach((st) => { storesById[st.id] = { writes: [], reads: [] }; });
  storeEdges.forEach((e, idx) => {
    const isWrite = e.storeRole === "write";
    const stId = isWrite ? e.to : e.from;
    if (!storesById[stId]) storesById[stId] = { writes: [], reads: [] };
    (isWrite ? storesById[stId].writes : storesById[stId].reads).push({ e, idx });
  });

  Object.entries(storesById).forEach(([stId, bucket]) => {
    const storeBox = boxes[stId];
    if (!storeBox) return;
    const writeTrunkX = storeBox.x + storeBox.w * 0.34;
    const readTrunkX = storeBox.x + storeBox.w * 0.66;
    const storeTopY = storeBox.y;
    const writeBusY = storeTopY - 46;
    const readBusY = storeTopY - 24;

    // 1 shared Write Highway trunk into store
    if (bucket.writes.length > 0) {
      const tapXs = [writeTrunkX];
      bucket.writes.forEach(({ e, idx }) => {
        const blockBox = boxes[e.from];
        if (!blockBox) return;
        const tot = blkWriteTot[e.from] || 1, u = blkWriteUsed[e.from] || 0;
        blkWriteUsed[e.from] = u + 1;
        const blkFrac = tot === 1 ? 0.28 : 0.14 + (0.34 * u) / (tot - 1);
        const blockX = blockBox.x + blockBox.w * blkFrac;
        const blockY = blockBox.y + blockBox.h;
        tapXs.push(blockX);
        // Individual block tap joining the shared Write Highway -> trunk -> store
        const d = `M ${blockX} ${blockY} L ${blockX} ${writeBusY} L ${writeTrunkX} ${writeBusY} L ${writeTrunkX} ${storeTopY - 2}`;
        svg.appendChild(makeSvgEl("path", {
          d, class: "svg-wire store-write", "data-from": e.from, "data-to": e.to,
          "marker-end": "url(#arrow-store-w)",
        }));
        svg.appendChild(makeSvgEl("circle", {
          cx: blockX, cy: writeBusY, r: 3, fill: storeWColor, "data-from": e.from, "data-to": e.to,
        }));
        wireCount++;
        const pair = splitPinPair(e.label);
        const lookupKey = e.storeVar || pair.full;
        placePinGroup(blockX, blockY + 6, [{ text: pair.outName, lookup: lookupKey }], "store-write pin-out-style", "pin-bot", `st_${idx}`, e.from, e.to, true);
      });
      // Junction dot where horizontal Write Highway enters the single vertical trunk
      svg.appendChild(makeSvgEl("circle", { cx: writeTrunkX, cy: writeBusY, r: 3.6, fill: storeWColor }));
      void tapXs;
    }

    // 1 shared Read Highway trunk out of store
    if (bucket.reads.length > 0) {
      bucket.reads.forEach(({ e, idx }) => {
        const blockBox = boxes[e.to];
        if (!blockBox) return;
        const tot = blkReadTot[e.to] || 1, u = blkReadUsed[e.to] || 0;
        blkReadUsed[e.to] = u + 1;
        const blkFrac = tot === 1 ? 0.72 : 0.56 + (0.32 * u) / (tot - 1);
        const blockX = blockBox.x + blockBox.w * blkFrac;
        const blockY = blockBox.y + blockBox.h;
        const d = `M ${readTrunkX} ${storeTopY} L ${readTrunkX} ${readBusY} L ${blockX} ${readBusY} L ${blockX} ${blockY + 2}`;
        svg.appendChild(makeSvgEl("path", {
          d, class: "svg-wire store-read", "data-from": e.from, "data-to": e.to,
          "marker-end": "url(#arrow-store-r)",
        }));
        svg.appendChild(makeSvgEl("circle", {
          cx: blockX, cy: readBusY, r: 3, fill: storeRColor, "data-from": e.from, "data-to": e.to,
        }));
        wireCount++;
        const pair = splitPinPair(e.label);
        const lookupKey = e.storeVar || pair.full;
        placePinGroup(blockX, blockY + 6, [{ text: pair.outName, lookup: lookupKey }], "store-read pin-in-style", "pin-bot", `st_${idx}`, e.from, e.to, true);
      });
      svg.appendChild(makeSvgEl("circle", { cx: readTrunkX, cy: readBusY, r: 3.6, fill: storeRColor }));
    }
  });

  // @cell Routing Enable / Control Guard Wires (if-conditions from Global State or upstream blocks)
  enableEdges.forEach((e, idx) => {
    const a = boxes[e.from], b = boxes[e.to];
    if (!a || !b) return;
    const tx = b.x + b.w * 0.5;
    const ty = b.y - 2;
    let d = "";
    if (a.isStore) {
      const sx = a.x + a.w * 0.84;
      const sy = a.y;
      const sideX = Math.max(b.x + b.w + 26, sx + 24) + (idx % 3) * 14;
      const topY = b.y - 24 - (idx % 3) * 14;
      d = `M ${sx} ${sy} L ${sx} ${sy - 14} L ${sideX} ${sy - 14} L ${sideX} ${topY} L ${tx} ${topY} L ${tx} ${ty}`;
    } else {
      const sx = a.x + a.w * 0.5;
      const sy = a.y;
      const topY = Math.min(a.y, b.y) - 28 - (idx % 3) * 16;
      d = `M ${sx} ${sy} L ${sx} ${topY} L ${tx} ${topY} L ${tx} ${ty}`;
    }
    svg.appendChild(makeSvgEl("path", {
      d, class: "svg-wire enable", "data-from": e.from, "data-to": e.to,
      "marker-end": "url(#arrow-enable)",
    }));
    wireCount++;
    const lbl = e.sourceLabel ? `${e.label} (${e.sourceLabel})` : e.label;
    placePinGroup(tx, b.y - 6, [{ text: lbl, lookup: e.sourceLabel || e.label }], "enable", "pin-top", `en_${idx}`, e.from, e.to, false);
  });

  // In Flow view, draw crisp execution-order arrows (#1 -> #2 -> #3 ...)
  if (uiState.viewMode === "flow" && nodes.length >= 2) {
    const ordered = [...nodes].sort((a, b) => (a.stepOrder || 0) - (b.stepOrder || 0));
    for (let i = 0; i < ordered.length - 1; i++) {
      const a = boxes[ordered[i].id], b = boxes[ordered[i + 1].id];
      if (!a || !b) continue;
      let d = "";
      if (a.col === b.col) {
        const cx = a.x + a.w / 2;
        d = `M ${cx} ${a.y + a.h} L ${cx} ${b.y - 2}`;
      } else {
        const sx = a.x + a.w, sy = a.y + a.h / 2;
        const tx = b.x - 2, ty = b.y + b.h / 2;
        const mx = (sx + tx) / 2;
        d = `M ${sx} ${sy} L ${mx} ${sy} L ${mx} ${ty} L ${tx} ${ty}`;
      }
      svg.appendChild(makeSvgEl("path", {
        d, class: "svg-wire seq-flow", "data-from": ordered[i].id, "data-to": ordered[i + 1].id,
        "marker-end": "url(#arrow-env)",
      }));
      wireCount++;
    }
  }

  // @cell Rendering Pinned Agent Explanation Note Cards on Canvas
  const noteBounds = renderCanvasNotes(uiState, boxes, svg);
  if (noteBounds) {
    maxX = Math.max(maxX, noteBounds.maxX);
    maxY = Math.max(maxY, noteBounds.maxY);
  }

  stage.style.width = `${maxX}px`;
  stage.style.height = `${maxY}px`;
  svg.setAttribute("width", maxX);
  svg.setAttribute("height", maxY);

  if (uiState.hoveredNodeId && uiState.nodeElements[uiState.hoveredNodeId]) {
    setHoverFocus(uiState, uiState.hoveredNodeId);
  } else {
    setHoverFocus(uiState, null);
  }
  renderMinimap(uiState);
  return wireCount;
}

// @desc Converts Markdown text into safe formatted HTML (headings, fenced code blocks, inline code, bold, italic, lists, paragraphs).
// @in mdText: string - Raw Markdown text
// @out html: string - Safe rendered HTML string
// @group Renderer | Notes
function renderAgentMarkdown(mdText) {
  const src = String(mdText || "").replace(/\r\n/g, "\n");
  const codeBlocks = [];
  const placeholderSrc = src.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_m, _lang, code) => {
    const idx = codeBlocks.length;
    codeBlocks.push(`<pre><code>${escHtml(code.replace(/\n$/, ""))}</code></pre>`);
    return `\u0000CODEBLOCK_${idx}\u0000`;
  });

  const inlineFmt = (line) => {
    let s = escHtml(line);
    s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
    s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    return s;
  };

  const lines = placeholderSrc.split("\n");
  const out = [];
  let inUl = false, inOl = false, inTable = false, tableHeaderDone = false;
  const closeLists = () => {
    if (inUl) { out.push("</ul>"); inUl = false; }
    if (inOl) { out.push("</ol>"); inOl = false; }
    if (inTable) { out.push("</tbody></table>"); inTable = false; tableHeaderDone = false; }
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    const cbMatch = line.match(/^\u0000CODEBLOCK_(\d+)\u0000$/);
    if (cbMatch) {
      closeLists();
      out.push(codeBlocks[Number(cbMatch[1])]);
      continue;
    }
    if (!line) {
      closeLists();
      continue;
    }
    // Markdown pipe table support
    if (line.startsWith("|") && line.endsWith("|")) {
      const cells = line.slice(1, -1).split("|").map((c) => c.trim());
      if (cells.every((c) => /^:?-{2,}:?$/.test(c))) {
        tableHeaderDone = true;
        continue;
      }
      if (!inTable) {
        if (inUl) { out.push("</ul>"); inUl = false; }
        if (inOl) { out.push("</ol>"); inOl = false; }
        const nextLine = (lines[i + 1] || "").trim();
        const hasSep = nextLine.startsWith("|") && nextLine.endsWith("|") && nextLine.slice(1, -1).split("|").every((c) => /^:?-{2,}:?$/.test(c.trim()));
        if (hasSep) {
          out.push(`<table><thead><tr>${cells.map((c) => `<th>${inlineFmt(c)}</th>`).join("")}</tr></thead><tbody>`);
          inTable = true;
          tableHeaderDone = false;
          continue;
        }
      }
      if (inTable) {
        out.push(`<tr>${cells.map((c) => `<td>${inlineFmt(c)}</td>`).join("")}</tr>`);
        continue;
      }
    } else if (inTable) {
      out.push("</tbody></table>");
      inTable = false;
      tableHeaderDone = false;
    }
    if (/^---+$/.test(line)) {
      closeLists();
      out.push("<hr />");
      continue;
    }
    const hMatch = line.match(/^(#{1,4})\s+(.+)$/);
    if (hMatch) {
      closeLists();
      const lvl = hMatch[1].length;
      out.push(`<h${lvl}>${inlineFmt(hMatch[2])}</h${lvl}>`);
      continue;
    }
    const ulMatch = line.match(/^[-*•]\s+(.+)$/);
    if (ulMatch) {
      if (inOl) { out.push("</ol>"); inOl = false; }
      if (!inUl) { out.push("<ul>"); inUl = true; }
      out.push(`<li>${inlineFmt(ulMatch[1])}</li>`);
      continue;
    }
    const olMatch = line.match(/^\d+[.)]\s+(.+)$/);
    if (olMatch) {
      if (inUl) { out.push("</ul>"); inUl = false; }
      if (!inOl) { out.push("<ol>"); inOl = true; }
      out.push(`<li>${inlineFmt(olMatch[1])}</li>`);
      continue;
    }
    closeLists();
    out.push(`<p>${inlineFmt(line)}</p>`);
  }
  closeLists();
  return out.join("");
}

// @desc Renders draggable, collapsible Agent Explanation Note cards on the canvas with dashed connector lines to their target blocks.
// @in uiState: Object - Shared IDE state
// @in boxes: Object - Map of nodeId -> bounding box
// @in svg: SVGElement - Wire SVG layer
// @out bounds: Object - { maxX, maxY } expanded to include note cards
// @group Renderer | Notes
function renderCanvasNotes(uiState, boxes, svg) {
  const nodeLayer = document.getElementById("nodeLayer");
  if (!nodeLayer || !uiState.currentGraph) return null;
  nodeLayer.querySelectorAll(".canvas-note-card").forEach((el) => el.remove());
  const graphId = uiState.currentGraph.id;
  const notes = (uiState.canvasNotes && uiState.canvasNotes[graphId]) || [];
  if (!notes.length) return null;

  let maxX = 0, maxY = 0;
  notes.forEach((note, idx) => {
    const tgtBox = note.targetNodeId ? boxes[note.targetNodeId] : null;
    if (typeof note.x !== "number" || typeof note.y !== "number") {
      if (tgtBox) {
        note.x = tgtBox.x + tgtBox.w + 36;
        note.y = Math.max(16, tgtBox.y - 10 + idx * 24);
      } else {
        note.x = 60 + idx * 30;
        note.y = 40 + idx * 30;
      }
    }

    const card = document.createElement("div");
    card.className = `canvas-note-card ${note.collapsed ? "collapsed" : ""}`;
    card.style.left = `${note.x}px`;
    card.style.top = `${note.y}px`;
    card.innerHTML = `
      <div class="canvas-note-head">
        <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">NOTE · ${escHtml(note.title || "Explanation")}</span>
        <div style="display:flex;gap:4px;flex-shrink:0;">
          <button class="agent-pin-btn" data-act="toggle" title="Collapse/expand note">${note.collapsed ? "Expand" : "Hide"}</button>
          <button class="agent-pin-btn" data-act="remove" title="Remove note from canvas">x</button>
        </div>
      </div>
      <div class="canvas-note-body agent-md">${renderAgentMarkdown(note.markdown)}</div>`;

    const head = card.querySelector(".canvas-note-head");
    let dragging = false, sx = 0, sy = 0, ox = 0, oy = 0;
    head.addEventListener("pointerdown", (e) => {
      if (e.target.closest("button")) return;
      e.stopPropagation();
      dragging = true;
      sx = e.clientX; sy = e.clientY;
      ox = note.x; oy = note.y;
      head.setPointerCapture(e.pointerId);
    });
    head.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const z = uiState.zoom || 1;
      note.x = Math.max(8, ox + (e.clientX - sx) / z);
      note.y = Math.max(8, oy + (e.clientY - sy) / z);
      card.style.left = `${note.x}px`;
      card.style.top = `${note.y}px`;
    });
    head.addEventListener("pointerup", () => {
      if (!dragging) return;
      dragging = false;
      drawSignalWires(uiState, boxes);
    });
    card.querySelector('[data-act="toggle"]').addEventListener("click", (e) => {
      e.stopPropagation();
      note.collapsed = !note.collapsed;
      drawSignalWires(uiState, boxes);
    });
    card.querySelector('[data-act="remove"]').addEventListener("click", (e) => {
      e.stopPropagation();
      uiState.canvasNotes[graphId] = notes.filter((n) => n.id !== note.id);
      drawSignalWires(uiState, boxes);
    });

    nodeLayer.appendChild(card);
    const cw = card.offsetWidth || 320;
    const ch = card.offsetHeight || 120;
    maxX = Math.max(maxX, note.x + cw + 60);
    maxY = Math.max(maxY, note.y + ch + 60);

    if (tgtBox && svg) {
      const fromX = note.x >= tgtBox.x + tgtBox.w ? tgtBox.x + tgtBox.w : tgtBox.x;
      const fromY = tgtBox.y + Math.min(tgtBox.h / 2, 34);
      const toX = note.x >= tgtBox.x + tgtBox.w ? note.x : note.x + cw;
      const toY = note.y + 18;
      const mx = (fromX + toX) / 2;
      const d = `M ${fromX} ${fromY} L ${mx} ${fromY} L ${mx} ${toY} L ${toX} ${toY}`;
      svg.appendChild(makeSvgEl("path", { d, class: "svg-wire note-link" }));
    }
  });
  return { maxX, maxY };
}

// @desc Projects a raw graph by folding any unexpanded @group (>=2 blocks) into a single dense superblock with aggregated external inputs, outputs, and Global State edges.
// @in uiState: Object - Shared IDE state
// @in rawGraph: Object - Unfolded graph from analyzer.py
// @out projected: Object - Display graph with collapsed group superblocks
// @group Renderer | Pipeline
function projectCollapsedGroups(uiState, rawGraph) {
  const byGroup = new Map();
  (rawGraph.nodes || []).forEach((n) => {
    if (!n.group) return;
    if (!byGroup.has(n.group)) byGroup.set(n.group, []);
    byGroup.get(n.group).push(n);
  });
  const collapsedGroups = new Set();
  byGroup.forEach((members, gName) => {
    const gKey = `${rawGraph.id}::${gName}`;
    if (members.length >= 2 && !uiState.expandedGroups[gKey]) {
      collapsedGroups.add(gName);
    }
  });
  if (collapsedGroups.size === 0) return rawGraph;

  const idMap = {};
  const newNodes = [];
  const emittedGroups = new Set();
  (rawGraph.nodes || []).forEach((n) => {
    if (n.group && collapsedGroups.has(n.group)) {
      const gid = `grp_${n.group.replace(/[^A-Za-z0-9_]+/g, "_")}`;
      idMap[n.id] = gid;
      if (!emittedGroups.has(n.group)) {
        emittedGroups.add(n.group);
        const members = byGroup.get(n.group);
        newNodes.push({
          id: gid,
          fn: gid,
          kind: "group",
          groupName: n.group,
          title: n.group,
          memberCount: members.length,
          memberTitles: members.map((m) => m.title),
          file: members[0].file || "",
          group: null,
          color: members[0].color || "red",
          triggers: [],
          guard: "",
          isError: false,
          inLoop: members.some((m) => m.inLoop),
          loopHeader: (members.find((m) => m.loopHeader) || {}).loopHeader || "",
          stepOrder: Math.min(...members.map((m) => m.stepOrder || 999)),
        });
      }
    } else {
      idMap[n.id] = n.id;
      newNodes.push(n);
    }
  });

  const remap = (id) => idMap[id] || id;
  const newEdges = [];
  const seenE = new Set();
  (rawGraph.edges || []).forEach((e) => {
    const f = remap(e.from);
    const t = remap(e.to);
    if (f === t && !e.feedback) return; // hide internal wires inside collapsed group
    const key = `${f}|${t}|${e.label}|${e.storeRole || ""}|${e.enableEdge ? 1 : 0}`;
    if (seenE.has(key)) return;
    seenE.add(key);
    newEdges.push({ ...e, from: f, to: t });
  });

  const newEnvs = [];
  const seenEnv = new Set();
  (rawGraph.envInputs || []).forEach((ev) => {
    const t = remap(ev.to);
    const key = `${t}|${ev.label}`;
    if (!seenEnv.has(key)) { seenEnv.add(key); newEnvs.push({ ...ev, to: t }); }
  });

  const newOuts = [];
  const seenOut = new Set();
  (rawGraph.finalOutputs || []).forEach((o) => {
    const f = remap(o.from);
    const key = `${f}|${o.label}`;
    if (!seenOut.has(key)) { seenOut.add(key); newOuts.push({ ...o, from: f }); }
  });

  return { ...rawGraph, nodes: newNodes, edges: newEdges, envInputs: newEnvs, finalOutputs: newOuts };
}

// @desc Orchestrates the 5-stage graph render pipeline: computeTopologicalCols -> buildBlockCards -> reflowBlockPositions -> drawSignalWires -> renderMinimap.
// @in uiState: Object - Shared IDE state
// @in graphId: string - Function/subsystem ID to render
// @out wireCount: number - Number of wires rendered on the canvas
// @writes uiState: set currentGraph and layoutCols
// @reads uiState: read currentAnalysis
// @group Renderer | Pipeline
// @color orange
function renderGraphPipeline(uiState, graphId) {
  uiState.hoveredNodeId = null;
  const stageEl = document.getElementById("stage");
  if (stageEl) stageEl.classList.remove("has-hover");
  if (!uiState.currentGraph || uiState.currentGraph.id !== graphId) {
    uiState.panX = 0;
    uiState.panY = 0;
    const sw = document.getElementById("stageWrap");
    const cs = document.getElementById("canvasScroll");
    if (sw) sw.style.transform = `translate(0px, 0px) scale(${uiState.zoomLevel || 1})`;
    if (cs) cs.style.backgroundPosition = "0px 0px";
  }
  if (!uiState.currentAnalysis || !uiState.currentAnalysis.graphs[graphId]) {
    uiState.currentGraph = null;
    document.getElementById("wireSvg").innerHTML = "";
    document.getElementById("labelLayer").innerHTML = "";
    document.getElementById("nodeLayer").innerHTML = `<div style="padding:30px;color:var(--chrome-muted);">No multi-block dataflow graph found for this scope.</div>`;
    return 0;
  }
  const rawGraph = uiState.currentAnalysis.graphs[graphId];
  const graph = projectCollapsedGroups(uiState, rawGraph);
  uiState.currentGraph = graph;
  const forwardEdges = graph.edges.filter((e) => !e.feedback && !e.storeRole && !e.enableEdge);
  let layoutCols;
  if (uiState.viewMode === "flow") {
    const ordered = [...graph.nodes].sort((a, b) => (a.stepOrder || 0) - (b.stepOrder || 0));
    layoutCols = [];
    for (let i = 0; i < ordered.length; i += 4) layoutCols.push(ordered.slice(i, i + 4));
  } else {
    layoutCols = computeTopologicalCols(graph.nodes, forwardEdges);
  }
  uiState.layoutCols = layoutCols;
  const cardCount = buildBlockCards(uiState, graph, layoutCols);
  const boxes = reflowBlockPositions(uiState);
  const wireCount = drawSignalWires(uiState, boxes);
  const drawn = renderMinimap(uiState);
  void cardCount;
  void drawn;
  return wireCount;
}
