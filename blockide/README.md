# BlockIDE — Simulink-Style Dataflow Block-Diagram IDE

**BlockIDE** is a zero-dependency, local-first visual IDE and AI-agent companion that turns real source code (**Python, JavaScript/TypeScript, C/C++, Rust, Go**, plus declarative language packs) into interactive Simulink-style dataflow diagrams directly from disk.

Every screenshot below is **BlockIDE analyzing its own frontend codebase** (`block_ide_poc/ide/ui/*.js`).

---

## Feature Walkthrough (Self-Hosted Example)

### 1. AST Auto-Wired Dataflow Canvas, Collapsible `@group` Superblocks & Global State Bus
BlockIDE parses your codebase directly into topological dataflow columns — no manual diagram drawing required:
- **Subsystems & Leaf Blocks** with `#1, #2, ...` execution-order badges, split output/input signal pins, and `IN` / `OUT` scope pills in the breadcrumb bar.
- **Collapsible `@group` Superblocks** (e.g. `GROUP · 7 BLOCKS — Renderer | Pipeline`) fold multi-block domains into a single dense block with aggregated external inputs and outputs; click to expand into member blocks or `[collapse]` back.
- **Global State 2-Highway Bus** (`uiState` at the bottom) separates writes (amber dashed) and reads (cyan) across every block that touches shared state or C/C++ pointers.
- **Control-Flow Enable Wires** (purple dashed `if ...` arrows) and **Feedback Loops** (amber bottom-to-bottom / top-to-top arrows) show guards and loop-carried state without cluttering forward dataflow.

![BlockIDE Self-Hosted Dataflow Canvas](docs/screenshots/01_dataflow_overview.png)

---

### 2. In-Place Block Expansion, Constants Table & Block-Specific Agent Presets
Click any block on the canvas to expand it in place without losing your visual context:
- **Metadata & Contracts:** Displays the block's `@desc` summary, `@example` call/return contract table, and a dedicated **Constants table** (`MAX_PER_COL = 3`) kept cleanly inside the block instead of polluting the Global State bus.
- **Block-Kind-Matched Agent Presets:** Every block exposes actions tailored to its exact kind:
  - **Function / Subsystem blocks:** `Explain`, `Split @cells`, `Edit @desc/@in/@out`, `Group (@group)`
  - **Inline statement blocks:** `Explain`, `Rename @cell`, `Extract Function`
  - **Collapsed `@group` superblocks:** `Explain Group`, `Regroup`
- **In-Graph Code Editing:** Click **Edit Code & Comments** to modify code and `@cell`/`@desc` comments directly inside the block and **Save to Disk** — the diagram reloads in place while preserving your active tab, zoom/pan, and expanded blocks.

![Expanded Block with Constants Table and Agent Presets](docs/screenshots/02_expanded_block_presets.png)

---

### 3. Resizable VS Code-Style Side Editor
Click **Expand to Side Editor** (or **Inspect Scope** on the top bar) to open a full-height, multi-tab side editor synced to the exact line range of the selected block:
- Syntax highlighting aligned line-for-line with the editor gutter.
- Built-in **`Find`** bar (`Ctrl+F`, Enter / Shift+Enter match navigation) and **`Save File (Ctrl+S)`**.
- Drag the center divider to resize smoothly alongside the infinite canvas.

![Resizable VS Code-Style Side Editor](docs/screenshots/03_side_editor_sync.png)

---

### 4. Built-In CLI Agent Drawer (Live Streaming, Batch Queue, Session Resume & Canvas Notes)
Work with your local coding CLI (**Claude Code**, **OpenAI Codex**, or **Gemini CLI**) directly from the diagram:
- **Multi-Block Batch Queue:** Click presets across any number of blocks or tabs to queue targeted prompts (automatically tagged with tab, scope, block kind, file path, and exact line range), then push everything in one pass with **`Send Batch (N)`**.
- **Live Streaming & Edit Permissions:** Streams tokens and tool-use status (`Running tool: Edit...`) live via SSE, renders formatted Markdown (headings, lists, code blocks, tables), and includes an **`Allow file edits`** toggle (`--permission-mode acceptEdits` / `--full-auto` / `--yolo`).
- **Local Session Discovery & Resume:** Automatically discovers existing `~/.claude/projects/` and `~/.codex/sessions/` sessions for the active project folder so you can see whether you're in a `NEW` session or resume a prior session with message preview.
- **Pinned Canvas Note Cards:** Asking the agent to **Explain** automatically pins a draggable, collapsible Markdown note card on the canvas with a dashed connector wire to the target block.

![Built-In Agent Chat Drawer with Batch Queue and Session Picker](docs/screenshots/04_agent_chat_drawer.png)

---

### 5. Light & Dark Themes with Hover-Focus Tracing
Switch between **Dark** and **Light** themes at any time. Hovering over any block or `@group` container dims unrelated nodes and promotes its connected upstream/downstream wires and neighbor blocks to the front.

![Light Theme with Hover-Focus Highlighting](docs/screenshots/05_light_theme_hover_focus.png)

---

## Core Capabilities

| Capability | Details |
|---|---|
| **Languages** | Python, JavaScript/TypeScript (`.js`, `.mjs`, `.cjs`, `.jsx`, `.ts`, `.tsx`), C/C++ (`.c`, `.h`, `.cpp`, `.hpp`, `.ino`), Rust (`.rs`), Go (`.go`), plus extensible JSON language packs (`ide/languages/*.json`). |
| **Large Monorepos** | Fast filename-only scan creates **lazy on-demand subfolder tabs** (e.g. 32 modules in ~0.6s) and analyzes each module only when clicked. |
| **Workspace Navigation** | Infinite drag-to-pan canvas (`Ctrl+Wheel` zoom, plain wheel scrolls code), live minimap, **Recent Projects (last 5)** dropdown persistence, and **`+ New Folder`** inside the local disk browser. |
| **Architecture Presets** | Auto-detects `pipeline`, `embedded`, `webapp`, `api`, `fullstack` (Frontend `fetch` -> Backend API bridge), and `pubsub` (ROS 1/2 & EventBus topic wiring). |
| **AI Navigation Skeleton** | **Export Skeleton** writes `.blockide/index.yaml` -> `files/<module>.yaml` -> `subsystems/<fn>.yaml` so AI agents navigate large codebases progressively with minimal context tokens. |
| **Comment Metadata Spec** | Zero-touch compatible (works on unannotated code via AST & docstrings) and enhanced by `#` / `//` tags: `@entry`, `@desc`, `@in`, `@out`, `@group`, `@color`, `@trigger`, `@cell`, `@if`, `@example`, `@note`. |

---

## Quick Start

```powershell
# Launch the local IDE at http://127.0.0.1:8765/
.\start_blockide.bat

# Or launch and open a specific local project folder immediately
.\start_blockide.bat C:\path\to\your\project
```

Or run the server directly with Python 3.10+ (zero third-party dependencies):

```bash
python ide/server.py
```

---

## Companion Agent Skills

BlockIDE ships with two companion skills (automatically exposed to the built-in CLI agent via `--add-dir`):
- **`block-ide-code`** — 2-agent workflow for authoring new visual dataflow programs from scratch (Architect spec + `@example` contracts -> bottom-up implementation -> verification & `.blockide/` skeleton export).
- **`block-ide-transform`** — Retrofits an existing codebase with comment-only BlockIDE annotations (or Zero-Touch Mode for large repositories) and exports the progressive `.blockide/` YAML map.
