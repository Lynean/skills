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
A self-contained, zero-dependency Python 3.11+ engineering skill following `pstack` verification principles:
- **Cross-vendor outside expert loop (`scripts/outside.py`):** Automated test-case generation (`cases`), plan nitpicking (`nitpick`), case coverage enforcement (`covered`), and blind final review (`review`) across Antigravity, Codex, and Claude Code.
- **Planted-mistake mutation checker (`scripts/engine.py mistakes`):** Proves tests and checks actually fail when realistic bugs are introduced, plus a local \$0.00 project ledger (`cobuilder`, `tests`, `facts`, `procurement`).
- **Enforced domain gates:**
  - **PCB & PDF Datasheets (`scripts/pcb_check.py`):** Verifies real `%PDF-` datasheets in `datasheets/`, KiCad schematic/PCB pin-count parity, `.kicad_pro` rule integrity, and native `kicad-cli` ERC/DRC (`--schematic-parity`).
  - **Headless 3D CAD (`scripts/cad_check.py`):** Watertight manifold checks, bounding-box/volume invariants, STL/GLB exports, studio PNG renders, and 3-view SVG blueprints via `sculta-3d`.
  - **Browser UI & Interactive Simulation (`scripts/browse.mjs`):** End-to-end headless browser walkthroughs with persistence/reopen verification.

#### Quick Start
Copy [`buildanything/`](./buildanything) into your agent's skills folder (`~/.agents/skills/buildanything`, `~/.claude/skills/buildanything`, or `~/.codex/skills/buildanything`) and see [`buildanything/SKILL.md`](./buildanything/SKILL.md).
