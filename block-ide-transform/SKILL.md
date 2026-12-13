---
name: block-ide-transform
description: Annotates an existing codebase (Python, JS/TS, C/C++, Rust, Go, etc.) for the Block-Diagram IDE by adding ONLY BlockIDE comments (@entry, @desc, @in, @out, @group, @color, @trigger, @if, @cell, @example, @note) without rewriting or modifying executable code, then generates the progressive-disclosure .blockide/ YAML skeleton (index.yaml + subsystems/*.yaml) and runs a verification check. Use when retrofitting, annotating, or visualizing an existing codebase. Don't use for writing brand-new code from scratch (use block-ide-code instead).
---

# Block-Diagram IDE — Transform Existing Codebase (`block-ide-transform`)

This skill retrofits an **existing codebase** so it can be:
1. Visualized live in the Simulink-style Dataflow Block-Diagram IDE (`ide/server.py`), and
2. Navigated cleanly by AI agents via a progressive-disclosure **`.blockide/` YAML skeleton** (`index.yaml` -> `files/<module>.yaml` on large projects -> `subsystems/<name>.yaml` -> exact `file:Lstart-Lend` or `@cell`).

> **STRICT COMMENT-ONLY RULE:**
> **NEVER rewrite, refactor, rename, split, reorder, or alter any executable code statement.**
> Only insert BlockIDE comment lines (`# ...` or `// ...`). Every non-comment line of source code must remain **byte-for-byte identical**.

> Compatible with Antigravity, Claude Code, Codex, Cursor, and Gemini CLI.

---

## 1. Transformation Workflow (4 Mandatory Steps)

### Step 1 — Inventory & Baseline
1. Inspect the target folder/file(s): list entry points, functions/methods/classes, shared mutable state (globals/stores/structs), and existing tests.
2. Run the project's existing test suite first to establish a passing baseline.

### Step 2 — Add Comments Only (Zero Code Edits)
1. **Function Header Comments:** Immediately above each function/method, insert `#` (Python) or `//` (JS/TS/C/Rust/Go) metadata comments:
   - `@entry` on the top-level orchestrator function
   - `@desc <plain English summary>`
   - `@in <param>: <type> - <description>`
   - `@out <var_or_return>: <type> - <description>`
   - `@group <Domain> | <Sub-label>` and `@color <preset_or_hex>`
   - `@trigger <target> · <event>` (if event/timer/interrupt-driven)
   - `@example func(a, b) => expected` and `@note <caveat>` where pure/testable
2. **Inline `@cell` & `@if` Comments Inside Function Bodies:**
   - Inside long functions or functions with inline logic stages (validation, `fetch()` / API calls, DOM updates before helper calls), insert `// @cell <step description>` (or `# @cell ...`) comment lines. Pure-inline `@cell` sections are **automatically promoted into wired blocks on the canvas** without modifying any executable code, and also split the block's expanded code into collapsible cells.
   - Above long, combined, or vague `if (...)` statements, optionally insert `// @if <natural condition>` so purple Enable wires display a clear natural-language condition without truncation.
3. **Do NOT Touch Executable Code:**
   - Do not rename variables, do not extract helper functions, do not move lines, and do not reformat logic.
   - Global State reads/writes (`read <var>` / `write <var>`) are inferred automatically from the existing AST — no code changes or `@reads`/`@writes` overrides required.
4. **Optional Multi-Project Manifest:** If the repo contains multiple independent apps/services, you may add a `.blockide.json` manifest in the repo root so the IDE opens them as tabs.

### Step 3 — Generate `.blockide/` AI Skeleton (Mandatory)
Run the analyzer CLI to generate the progressive-disclosure YAML skeleton:
```bash
python ide/analyzer.py <project_folder> --write-skeleton
```
This writes:
- `<project_folder>/.blockide/index.yaml` — compact entry point. Up to 40 subsystems it lists every subsystem, standalone block, and data schema; above 40 it lists source files only, with a count of each.
- `<project_folder>/.blockide/files/<module>.yaml` *(above 40 subsystems only)* — the subsystems, standalone blocks, and data schemas of one source file.
- `<project_folder>/.blockide/subsystems/<name>.yaml` — per-subsystem blocks, `@cell` line ranges, dataflow wires, purple Enable gates, and Global State reads/writes.

### Step 4 — Verify Coverage & Run Tests (Mandatory)
1. **100% Coverage + Non-Empty Graph Gate:** Run the deterministic coverage checker on **every** project folder (for multi-project `.blockide.json` repos, run it on each project subfolder, e.g. `public/` and `functions/`) and loop until every target exits `0` (**100% of functions annotated AND `graphCount > 0`**):
   ```bash
   python ide/analyzer.py <project_folder> --check-coverage --write-skeleton
   ```
   Do **not** finish while `--check-coverage` reports any missing functions, `0 dataflow graphs`, or an `@entry` with no graph. Confirm `.blockide/index.yaml` lists all subsystems (and any `standalone_blocks:`), or, above 40 subsystems, that it lists every source file and the `files/*.yaml` pages do.
2. **Diff Check (Comment-Only Guarantee):** Confirm via `git diff` that **only comment lines** (and `.blockide/` / optional `.blockide.json`) were added — zero executable code lines modified.
3. **Test Verification:** Re-run the project's existing test suite (and `spec_runner.py` / **Run & Verify** in the IDE for any `@example` cases) and confirm **100% pass**.

---

## 2. Comment Metadata Specification

| Tag | Format | Purpose |
|---|---|---|
| `@entry` | `@entry` | Marks the top-level orchestrator shown first in the IDE |
| `@desc` | `@desc <plain English summary>` | Natural-language description shown when a block expands |
| `@example` | `@example func(a, b) => expected` | Executable 2-column test row (`Call / Input \| Return / Output`) |
| `@note` | `@note <constraint or caveat>` | Qualitative note below the examples table |
| `@in` | `@in name: type - description` | Input signal data type & description for pin popovers |
| `@out` | `@out name: type - description` | Output pin variable name, type & description |
| `@trigger` | `@trigger <target> · <event>` | Event/interrupt/timer badge (auto-detected for DOM `addEventListener` if omitted) |
| `@group` | `@group <Domain> \| <Sub-label>` | Dashed non-overlapping subsystem container around related blocks |
| `@color` | `@color <preset_or_hex>` | Block color (`blue`, `green`, `orange`, `purple`, `red`, `teal`, `amber`, `slate`, or `#hex`) |
| `@cell` | `@cell <step description>` *(inside body)* | Splits a block's code into collapsible notebook-style cells with exact line ranges |
| `@if` | `@if <natural condition>` *(optional, above `if`)* | Natural-language label for long/vague `if (...)` purple Enable wires |

---

## 3. Navigating Transformed Codebases (For Future AI Edits)

Once `.blockide/` exists in a project:
1. Read `.blockide/index.yaml` first to locate the target subsystem. If it has a `files:` list instead of `subsystems:`, open the one `.blockide/files/<module>.yaml` page for the source file you need and pick the subsystem, standalone block, or schema there.
2. Read only `.blockide/subsystems/<name>.yaml` to pinpoint the exact block, its `@cell` line range, and its Global State / wire blast radius.
3. Read and edit only the exact `file:Lstart-Lend` range, then re-run `python ide/analyzer.py <project_folder> --write-skeleton` and tests.
