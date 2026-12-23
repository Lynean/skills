---
name: digital-brain
description: Teach the developer at real engineering decision points and save distilled, reusable mental models, gotchas, and milestone handovers into a personal knowledge vault (Obsidian or local Markdown) without duplicating project plans. Use when asked to explain/save lessons to a digital brain or Obsidian vault, or at project milestone handovers.
---

# Digital Brain

Help the developer genuinely own what was built — and compound reusable engineering lessons across projects — without flooding them with textbook prose.

## Core Rules

1. **Check what the developer already knows (once per session).**
   Run `python <skill>/scripts/brain_note.py --index` once at session start. If a topic already has a note in the vault, link `[[slug]]` instead of re-explaining it.
2. **Teach at decision points, not every edit.**
   Only pause to explain when a real trade-off, architecture choice, datasheet catch, or root-cause bug occurs. Use 3–5 lines:
   - **What we chose:** concrete value/design.
   - **Why:** exact spec, constraint, or failure that forced it.
   - **What breaks if changed later:** the invariant to watch next time.
3. **One shared global brain, zero blocking.**
   - Project files (`PLAN.md`, `bom.json`, `verify_design.py`, `ledger/`) own *this* project's live state.
   - Reusable lessons go straight to `DIGITAL_BRAIN_VAULT` (Obsidian) if set, or one shared user folder (`~/BuildAnything/brain`) if unset — so every new project remembers what you already learned, and **never blocks a build waiting for a vault path** (just note once at handover that setting `DIGITAL_BRAIN_VAULT` points it at Obsidian). Never duplicate raw `PLAN.md` or BOM tables into the vault.
4. **Only save verified lessons.**
   Mark any unverified hypothesis explicitly as `Unverified`. Never save guessed numbers as facts.

## Indexing & Saving Notes (`scripts/brain_note.py`)

```bash
# 1. Check existing notes once per session (compact [[slug]] — Title [tags] list)
python <skill>/scripts/brain_note.py --index

# 2. Save a new distilled lesson (writes to DIGITAL_BRAIN_VAULT or ~/BuildAnything/brain)
python <skill>/scripts/brain_note.py \
  --title "LiPo 0.5C Charge Limit on Ultra-Small Cells" \
  --type lesson \
  --project "MouseRing CDE3301" \
  --tags hardware battery lipo \
  --source "LP551215.pdf" \
  --what "Set MCP73831 Rprog to 47 kOhm (21.3 mA nom, 22.8 mA max)." \
  --why "LP551215 50 mAh cell caps charge current at 25 mA (0.5C), not 1C." \
  --breaks "Using 22 kOhm (45.5 mA) over-charges the cell by +82%."
```

If the Obsidian plugin/CLI is installed, you can also open or search the vault directly through it.
