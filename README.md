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
