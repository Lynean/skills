# Lynean / skills

Reusable cross-agent skills compatible with **Antigravity (Gemini)**, **Claude Code**, **OpenAI Codex / GPT**, and **Cursor**.

## Skills

### [`blockide/`](./blockide) — Simulink-Style Dataflow Block-Diagram IDE
A visual-first, AST auto-wired dataflow IDE & 2-agent skill where code renders as interactive signal-flow blocks (subsystems, `GLOBAL STATE` stores, `LIB` black-box blocks, split output/input pins, light/dark themes, in-graph code editing, resizable multi-tab side editor, and declarative language packs).

#### Quick Start
```powershell
# Launch the local IDE in your browser
.\blockide\start_blockide.bat

# Or open a specific local project directly
.\blockide\start_blockide.bat C:\path\to\your\project
```

See [`blockide/README.md`](./blockide/README.md) for a full feature walkthrough with screenshots, and [`blockide/SKILL.md`](./blockide/SKILL.md) for the 2-agent protocol, comment metadata spec, `.blockide.json` multi-project workspaces, and declarative language packs (`ide/languages/*.json`).

---

### [`buildanything/`](./buildanything) — Engineering Co-Builder Skill (Hardware, Firmware & Software)
A self-contained, zero-dependency Python 3.11+ engineering skill with a `poteto-mode`-style task-shape router and `pstack` verification gates:
- **Cross-vendor outside expert loop (`scripts/outside.py`):** Automated blind test-case generation (`cases`), plan nitpicking (`nitpick`), case coverage enforcement (`covered`), and bounded blind review (`review`) across Antigravity, Codex, and Claude Code.
- **Planted-mistake mutation checker (`scripts/engine.py mistakes`):** Proves tests and checks actually fail when realistic bugs are introduced, plus a local \$0.00 project ledger (`cobuilder`, `tests`, `facts`, `procurement`).
- **Revision-bound staleness & fab gates:**
  - **Evidence freshness (`scripts/evidence_gate.py`):** Hashes every verified input file/directory (`SHA-256`) and deterministically flips prior passes to `STALE` whenever inputs change.
  - **Fab & release packager (`scripts/fab_pack.py`):** Exports KiCad Gerbers, drill files, CPL CSVs, standardized `bom.csv`, 3D CAD exports, and SHA-256 `MANIFEST.json` — refusing to pack if any evidence is `STALE` or `FAIL`.
- **Enforced domain gates:**
  - **PCB & PDF Datasheets (`scripts/pcb_check.py`):** Verifies readable text-searchable `%PDF-` datasheets (`datasheet` + `datasheets` list), generates `--doc-index DOCS_INDEX.md`, checks KiCad pin-count parity, and runs native `kicad-cli` ERC/DRC (`--schematic-parity`).
  - **Headless 3D CAD (`scripts/cad_check.py`):** Watertight manifold checks, bounding-box/volume invariants, STL/GLB exports, studio PNG renders, and 3-view SVG blueprints via `sculta-3d`.
  - **Firmware HAL boundary (`scripts/fw_check.py`):** Blocks direct vendor SDK / bus imports inside `--core-dir` (C/C++/Python/Rust), runs host tests, and enforces binary size limits.
  - **Browser UI & Interactive Simulation (`scripts/browse.mjs`):** End-to-end headless browser walkthroughs with persistence/reopen verification.
  - **Day-2 Bring-Up & Forensics (`references/bringup.md`):** Safe current-limited hardware bring-up and evidence-first root-cause debugging.

#### Quick Start
Copy [`buildanything/`](./buildanything) into your agent's skills folder (`~/.agents/skills/buildanything`, `~/.claude/skills/buildanything`, or `~/.codex/skills/buildanything`) and see [`buildanything/SKILL.md`](./buildanything/SKILL.md).

#### Ensuring your agent uses `/buildanything` every time
Skills alone can fade over long conversations. Pin a 3-line standing rule in your host's always-on rules file (`~/.gemini/GEMINI.md` for Antigravity, `CLAUDE.md` for Claude Code, `AGENTS.md` for Codex, or `.cursor/rules`):
```markdown
For any coding, hardware, firmware, or CAD build/edit task, follow the `buildanything` skill:
run unit tests + `engine.py mistakes` + a blind `outside.py review` before claiming done,
and explicitly report which checks ran vs. were skipped.
```
Pair it with `evidence_gate.py status` + unit tests in `.github/workflows/ci.yml` (or a `pre-commit` hook) for mechanical enforcement.

---

### [`digital-brain/`](./digital-brain) — Personal Engineering Knowledge Vault (Obsidian / Markdown)
Teaches the developer at real engineering decision points (3–5 lines: *What → Why → What breaks if changed*) and saves distilled, reusable cross-project lessons, gotchas, and milestone handovers into an Obsidian vault (`DIGITAL_BRAIN_VAULT`) or `./docs/brain/` via `scripts/brain_note.py` without duplicating project plans.
