---
name: block-ide-code
description: Authors brand-new Python, JavaScript/TypeScript, C/C++, Rust, or Go programs from scratch for the Simulink-style Dataflow Block-Diagram IDE using a strict 2-agent workflow (Agent 1 Architect spec comments & @example contracts -> Agent 2 bottom-up implementation -> sandbox verification & .blockide/ YAML skeleton export). Use when writing new visual block-diagram programs or greenfield features. Don't use for annotating or refactoring existing codebases (use block-ide-transform instead).
---

# Block-Diagram IDE — Greenfield 2-Agent Coding (`block-ide-code`)

This skill guides **greenfield authoring** of clean, AST-auto-wired block-diagram codebases that render cleanly in the local Dataflow Block-Diagram IDE (`ide/server.py`) and export a lightweight `.blockide/` YAML skeleton for AI navigation.

> Compatible with Antigravity, Claude Code, Codex, Cursor, and Gemini CLI.

---

## 1. The 2-Agent Greenfield Workflow

Always execute in two distinct passes (either as 2 collaborating agents or 2 sequential phases):

### Phase 1 — Agent 1 (Architect & Spec Author)
1. **Pick Preset & Design the Graph:** Choose the best **architecture preset** (`--preset <name>`): `pipeline` (ML/data), `embedded` (C/C++/Rust firmware), `webapp` (Frontend SPA), `api` (Backend routes/queues), `fullstack` (Frontend <-> Backend HTTP), or `pubsub` (ROS/EventBus topics). Identify the entry point (`@entry`), subsystems, leaf blocks, and shared mutable `GLOBAL STATE`.
2. **Write Comment Contracts & Empty Stubs First:** Write **all** BlockIDE metadata comments (`@entry`, `@desc`, `@in`, `@out`, `@example`, `@note`, `@trigger`, `@group`, `@color`, `@if`, `@cell`) and empty function signatures before writing implementation logic.
3. **Define Executable `@example` Cases:** Include both normal cases and edge cases in unified `@example func(args) => expected` rows. Use `@note` for qualitative caveats that aren't executable tests.

### Phase 2 — Agent 2 (Bottom-Up Implementer & Verifier)
1. **Implement Bottom-Up:** Fill in leaf blocks first, then subsystems, then the `@entry` orchestrator.
2. **Enforce Named Returns:** Always assign the return value to the **exact variable name** declared in `@out` right before `return` so port pins never show mystery names.
3. **Verify in Sandbox (Mandatory):**
   - Run all unit tests + per-block `@example` verification (`python ide/spec_runner.py` or **Run & Verify** in the IDE).
   - Fix any failing block until **100% of `@example` cases and tests pass**.
4. **Export AI Skeleton (Mandatory):**
   - Run `python ide/analyzer.py <project_folder> --write-skeleton` to generate `.blockide/index.yaml`, `.blockide/subsystems/<name>.yaml`, and (above 40 subsystems) `.blockide/files/<module>.yaml`.

---

## 2. Comment Metadata Specification

Use `#` in Python and `//` in JS/TS/C/Rust/Go immediately above each function or method:

| Tag | Format | Purpose |
|---|---|---|
| `@entry` | `@entry` | Marks the top-level orchestrator shown first in the IDE |
| `@desc` | `@desc <plain English summary>` | Natural-language description shown when a block expands |
| `@example` | `@example func(a, b) => expected` | Executable 2-column test row (`Call / Input \| Return / Output`, normal + edge cases) |
| `@note` | `@note <constraint or caveat>` | Qualitative note below the examples table |
| `@in` | `@in name: type - description` | Input signal data type & description for pin popovers |
| `@out` | `@out name: type - description` | Output pin variable name, type & description (emits green output rail if unconsumed) |
| `@trigger` | `@trigger <target> · <event>` | Event/interrupt/timer badge (e.g. `#btnRun · click`, `120ms tick`) |
| `@group` | `@group <Domain> \| <Sub-label>` | Dashed non-overlapping subsystem container around related blocks |
| `@color` | `@color <preset_or_hex>` | Block color (`blue`, `green`, `orange`, `purple`, `red`, `teal`, `amber`, `slate`, or `#hex`) |
| `@cell` | `@cell <step description>` *(inside body)* | Labels meaningful non-function inline blocks (canvas title + `.blockide/` YAML `desc`) and splits code into collapsible cells (1-line only; no `@desc/@in/@out` needed) |
| `@if` | `@if <natural condition>` *(optional, above `if`)* | Natural-language label for long/vague `if (...)` purple Enable wires |
| `@pub` / `@sub` | `@pub /topic: Type` / `@sub /topic: Type` *(optional)* | Wires Pub/Sub / ROS nodes by topic (auto-detected for ROS 1/2 & EventBus) |
| `@calls` | `@calls POST /api/path` *(optional)* | Links Frontend callers to Backend endpoints (auto-detected for `fetch`/`axios`) |

---

## 3. Mandatory AST Auto-Wiring Rules

1. **Named Return Variables:** Assign to the exact `@out` variable before returning (`game_dict = {...}; return game_dict`).
2. **Explicit Orchestrator Dataflow:** Assign each step's result to a named variable and pass it explicitly to downstream blocks so Def-Use analysis draws exact port-to-port wires and loop feedback rails.
3. **Global State Bus:** Shared mutable objects, dicts, and C/C++ pointers (`*`), pointer aliases (`T *p = &x`), references (`&`), and smart pointers (`shared_ptr`/`unique_ptr`) are automatically detected by the AST and rendered on a 2-highway Global State bus (1 orange dashed Write Highway + 1 blue Read Highway) with `read <var>` / `write <var>` pins anchored under each block — no manual `@reads`/`@writes` comments needed.
4. **Adding Any New Language:** Drop a declarative JSON language pack into `ide/languages/<lang>.json` (or `.blockide-langs.json` in the project root) with `extensions`, `commentPrefix`, `fnPattern`, `mutParamPattern`, `structPattern`, and `highlight` token lists.

---

## 4. Launch & Verify

```bash
python ide/server.py --open path/to/project --browser
python ide/analyzer.py path/to/project --write-skeleton
```
