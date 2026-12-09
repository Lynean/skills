---
name: block-diagram-ide
description: Authors, structures, and sandbox-verifies Python, JavaScript, and C codebases for the Simulink-style Dataflow Block-Diagram IDE using a 2-agent workflow (Agent 1: architecture & spec comments; Agent 2: bottom-up implementation & @example sandbox verification). Use when designing visual block-diagram programs, refactoring code for AST auto-wiring, or launching the Block-Diagram IDE.
---

# Block-Diagram IDE — Cross-Agent Skill (Claude · Gemini · GPT · Cursor)

Use this skill to write **Simulink-style dataflow codebases** where the **code AST** is the single source of truth for wires, subsystems, OOP layers, and Global State stores, and **lightweight comments** carry human specs, executable examples, notes, triggers, groups, and colors.

---

## 1. Two-Agent Collaboration Protocol

Always execute in **two phases** (either with two separate agents, or sequentially in one session):

### Phase 1 — Architect / Spec Agent (Skeleton First)
1. Write the **top-level orchestrator** (`main`, `run_*`, `app_loop`) and **empty function/method stubs** with explicit parameter names and type hints.
2. Annotate every function with lightweight metadata comments (Section 2).
3. **Stop & review in the IDE** (`python ide/server.py` → `http://127.0.0.1:8765/`): because `main` and the stubs already exist, the full 2D signal-flow diagram, subsystems, and `⛁ GLOBAL STATE` stores render *before* any implementation code is written.

### Phase 2 — Implementer / Verifier Agent (Bottom-Up Fill-In)
1. Fill in **leaf blocks first**, then subsystems.
2. Follow every **Code-to-Diagram Rule** (Section 3) so AST auto-wiring stays 100% accurate.
3. Run the automated sandbox verifier (`▶ Run & Verify` in the IDE or `spec_runner.py`) until every block's `@example` rows pass (`●` green).
4. **Feedback Escape Hatch:** If implementing a block reveals a missing input parameter, impossible edge case, or shared-state conflict, report back to Phase 1 to revise the spec instead of writing brittle workarounds.

---

## 2. Comment Metadata Specification

Use `#` in Python and `//` in JavaScript / C immediately above each function or method definition:

| Tag | Format | Purpose |
|---|---|---|
| `@entry` | `@entry` | Marks the top-level orchestrator function shown first in the IDE |
| `@desc` | `@desc <plain English summary>` | Natural-language description shown when a block expands |
| `@example` | `@example func(a, b) => expected_return` | Executable 2-column test row (`Call / Input \| Return / Output`). Supports multiple rows (normal + edge cases unified) |
| `@note` | `@note <constraint or caveat>` | Qualitative note rendered below the examples table (not an executable test row) |
| `@in` | `@in name: type - description` | Documents an input signal's data type & description for pin popovers |
| `@out` | `@out name: type - description` | Documents an output pin's variable name, data type & description |
| `@writes` | `@writes var: specific action` | Labels a write arrow into a `⛁ GLOBAL STATE` block (e.g. `model: update weights (Adam)`) |
| `@reads` | `@reads var: specific action` | Labels a read arrow out of a `⛁ GLOBAL STATE` block (e.g. `model: eval inference`) |
| `@trigger` | `@trigger <event or rate>` | Renders an event/interrupt/timer badge (`⚡ GPIO ISR`, `⚡ on keydown`, `⚡ 120ms tick`) |
| `@group` | `@group <Domain> \| <Sub-label>` | Draws a dashed subsystem container box around blocks sharing the same group |
| `@color` | `@color <preset_or_hex>` | Colors the block (`blue`, `green`, `orange`, `purple`, `red`, `teal`, `amber`, `slate`, or `#hex`) |

---

## 3. Mandatory Code-to-Diagram Rules (For Clean AST Auto-Wiring)

1. **Named Return Variables (Zero Mystery Pins):**
   Always assign the return value to the **exact variable name** declared in `@out` before returning:
   ```python
   # Good
   game_dict = {"width": width, "height": height, "alive": True}
   return game_dict
   ```
2. **Explicit Dataflow in Orchestrators:**
   In orchestrator/subsystem functions, assign each step's result to a clear variable and pass it explicitly to downstream blocks so Def-Use analysis draws exact port-to-port wires, fan-out branches, and loop feedback rails.
3. **Global State (`⛁`) vs. Pure Functions:**
   - **Pure transformations:** return new values directly (drawn as block-to-block wires).
   - **Shared mutable state** (C non-`const` struct pointers, file-scope `static g_*` globals, mutable JS objects, PyTorch `model` / `TRAIN_HISTORY`): let the analyzer promote them to `⛁ GLOBAL STATE` blocks and describe *what* is read/written using `@writes var: action` and `@reads var: action`.
4. **OOP & External Libraries:**
   - Add parameter type hints (`def forward_pass(model: CatDogCNN, images):`) so callable instances auto-link to `ClassName.forward` or methods.
   - Inside class methods (`forward(self, x)`), assign each layer/library call (`h1 = self.conv1(x)`, `a1 = F.relu(h1)`) to its own variable so every external library call renders as a `📦 Library` black-box block with live `inspect.getdoc()` documentation.

---

## 4. Running & Verifying with the IDE

From the `block_ide_poc/` directory:

```bash
# Start the interactive Block-Diagram IDE (http://127.0.0.1:8765/)
python ide/server.py
```

- **Zoom / Pan:** `Ctrl + Wheel` (or `+`/`−`/`100%`) to zoom; drag empty canvas space to pan; use the bottom-right **Minimap**.
- **Quick Search:** Press `Ctrl+K` to jump to any block, subsystem, library layer, or Global State store.
- **Verify:** Click **▶ Run & Verify** to execute project tests + automated per-block `@example` checks (green dot `●` on pass, red `✗ N/M` on failure).
- **Custom Code:** Click **Analyze Custom Code** to paste any Python, JS, or C file and inspect its auto-wired diagram immediately.
- **Multi-Project Workspaces (`.blockide.json`):** Drop a `.blockide.json` file in any monorepo root to render multiple projects as tabs when that folder is opened:
  ```json
  {
    "name": "My Workspace",
    "projects": [
      { "id": "api", "name": "Backend API", "lang": "python", "path": "backend" },
      { "id": "fw", "name": "ESP32 Firmware", "lang": "c", "path": "firmware" }
    ]
  }
  ```
  *(Even without `.blockide.json`, opening a folder with multiple project subfolders or a single file with multiple `@entry` functions automatically creates one tab per project/entry.)*

---

## 5. Adding Any New Programming Language (Declarative Language Packs)

If a project uses a language not yet built in (Python, JS/TS, C/C++, Rust, Go, Java), **any agent can add full AST auto-wiring + VS Code syntax highlighting** by dropping a JSON file into `ide/languages/<lang>.json` (or `.blockide-langs.json` in the project root):

```json
{
  "id": "zig",
  "name": "Zig",
  "extensions": [".zig"],
  "commentPrefix": "//",
  "fnPattern": "^[ \\t]*(?:pub\\s+)?fn\\s+([A-Za-z_]\\w*)\\s*\\(([^)]*)\\)[^{]*\\{",
  "mutParamPattern": "\\*",
  "structPattern": "const\\s+([A-Za-z_]\\w*)\\s*=\\s*struct\\s*\\{([^}]+)\\}",
  "highlight": {
    "ctrl": ["if", "else", "while", "for", "switch", "return", "try", "catch"],
    "decl": ["pub", "fn", "const", "var", "struct", "enum", "true", "false"],
    "types": ["u8", "u16", "u32", "usize", "i32", "f32", "bool", "void"]
  }
}
```

Both `server.py`, `analyzer.py`, and `index.html` load these packs dynamically — zero changes to IDE source code required.

---

## 6. Installing This Skill Across AI Agents

Copy the `block-diagram-ide/` folder into your agent's skills directory:
- **Antigravity / Gemini:** `~/.agents/skills/block-diagram-ide/` (or workspace `.agents/skills/block-diagram-ide/`)
- **Claude Code:** `~/.claude/skills/block-diagram-ide/` (or project `.claude/skills/block-diagram-ide/`)
- **OpenAI Codex / GPT:** `.codex/skills/block-diagram-ide/` (or reference `SKILL.md` in `AGENTS.md`)
- **Cursor:** `.cursor/skills/block-diagram-ide/`
