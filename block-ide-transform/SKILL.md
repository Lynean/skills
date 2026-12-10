---
name: block-ide-transform
description: Transforms an existing codebase (Python, JS/TS, C/C++, Rust, Go, etc.) into a Block-Diagram IDE-ready project by adding BlockIDE comments (@entry, @desc, @in, @out, @group, @color, @if, @cell, @example), decomposing monolithic files if needed, generating the progressive-disclosure .blockide/ YAML skeleton (index.yaml + subsystems/*.yaml), and verifying zero regressions. Use when retrofitting, annotating, or visualizing an existing codebase. Don't use for writing brand-new code from scratch (use block-ide-code instead).
---

# Block-Diagram IDE — Transform Existing Codebase (`block-ide-transform`)

This skill retrofits an **existing codebase** so it can be:
1. Visualized live in the Simulink-style Dataflow Block-Diagram IDE (`ide/server.py`), and
2. Navigated cleanly by AI agents via a progressive-disclosure **`.blockide/` YAML skeleton** (`index.yaml` -> `subsystems/<name>.yaml` -> exact `file:Lstart-Lend` or `@cell`).

> Compatible with Antigravity, Claude Code, Codex, Cursor, and Gemini CLI.

---

## 1. Transformation Workflow (4 Mandatory Steps)

### Step 1 — Inventory & Baseline
1. Inspect the target folder/file(s): list entry points, major functions/classes, shared mutable state (globals/stores/structs), and existing tests.
2. Run the project's existing test suite first to establish a passing baseline (never break existing behavior).

### Step 2 — Annotate & (Optionally) Decompose
1. **Preserve 100% Behavior:** Keep all public APIs, CLI flags, UI features, and edge cases intact.
2. **Add BlockIDE Comments:** Above each function/method, add `@desc`, `@in`, `@out`, `@group`, `@color`, `@trigger` (if event/timer-driven), and `@example` / `@note` where pure/testable. Mark the top-level orchestrator with `@entry`.
3. **Add Inline `@cell` & `@if` Markers Where Helpful:**
   - For long functions (>40 lines), insert `// @cell <step description>` (or `# @cell ...`) to split the body into collapsible logical cells.
   - Above long, combined, or vague `if (...)` conditions, optionally add `// @if <natural condition>` so purple Enable wires read clearly without truncation.
4. **Named Returns (Only When Needed for Clean Pins):** Ensure returned values match `@out <name>` (e.g. `const result = ...; return result;`).
5. **Decompose Monoliths (If Requested or >500-Line Single File):** Split into focused domain modules + 1 thin `@entry` orchestrator, and extract shared mutable state into a single state object so the IDE renders a clean 2-highway `GLOBAL STATE` bus.
6. **Multi-Project Repos:** Drop a `.blockide.json` manifest in the repo root if the repo contains multiple independent apps/services so the IDE opens them as tabs.

### Step 3 — Generate `.blockide/` AI Skeleton (Mandatory)
Run the analyzer CLI to generate the progressive-disclosure YAML skeleton:
```bash
python ide/analyzer.py <project_folder> --write-skeleton
```
This writes:
- `<project_folder>/.blockide/index.yaml` — compact entry point, subsystem directory, and data schemas.
- `<project_folder>/.blockide/subsystems/<name>.yaml` — per-subsystem blocks, `@cell` line ranges, dataflow wires, purple Enable gates, and Global State reads/writes.

### Step 4 — Verify Run (Mandatory)
1. **Code Parity:** Re-run the project's existing test suite (and any new `@example` checks via `spec_runner.py` / **Run & Verify** in the IDE) and confirm **100% pass** after adding comments/refactors.
2. **Graph & Skeleton Verification:** Confirm `analyzer.py` extracts the `@entry` graph, subsystems, Global State bus, and `.blockide/index.yaml` cleanly with zero parse errors.
3. **Optional Visual Check:** Launch `python ide/server.py --open <project_folder> --browser` to inspect the live diagram.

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
1. Read `.blockide/index.yaml` first (~300 tokens) to locate the target subsystem.
2. Read only `.blockide/subsystems/<name>.yaml` to pinpoint the exact block, its `@cell` line range, and its Global State / wire blast radius.
3. Read and edit only the exact `file:Lstart-Lend` range, then re-run `python ide/analyzer.py <project_folder> --write-skeleton` and tests.
