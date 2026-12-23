"""Write or index Obsidian-compatible Markdown notes in a shared personal digital brain vault.

Creates YAML-frontmatter notes under <vault>/<subdir>/<slug>.md without overwriting
unrelated files. Defaults to DIGITAL_BRAIN_VAULT, or ~/BuildAnything/brain if unset.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from datetime import date
from pathlib import Path


DEFAULT_VAULT = Path.home() / "BuildAnything" / "brain"


def default_vault() -> Path:
    env_val = os.environ.get("DIGITAL_BRAIN_VAULT", "").strip()
    return Path(env_val) if env_val else DEFAULT_VAULT
def _slug(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", text.strip().lower()).strip("-")
    return s or "note"


def write_note(
    vault: Path,
    title: str,
    note_type: str,
    project: str,
    tags: list[str],
    what: str,
    why: str,
    breaks: str,
    source: str = "",
    subdir: str = "engineering",
    overwrite: bool = False,
) -> Path:
    vault_resolved = vault.resolve()
    target_dir = (vault_resolved / subdir).resolve()
    if not target_dir.is_relative_to(vault_resolved):
        raise ValueError(f"Refusing to write outside vault: subdir '{subdir}' resolves to {target_dir}")
    target_dir.mkdir(parents=True, exist_ok=True)
    base_slug = _slug(title)
    path = target_dir / f"{base_slug}.md"
    if path.exists() and not overwrite:
        idx = 2
        while (target_dir / f"{base_slug}-{idx}.md").exists():
            idx += 1
        path = target_dir / f"{base_slug}-{idx}.md"

    clean_tags = sorted({t.strip().lstrip("#") for t in tags if t.strip()})
    lines = [
        "---",
        f"title: {json.dumps(title)}",
        f"date: {date.today().isoformat()}",
        f"type: {note_type}",
        f"project: {json.dumps(project)}",
        f"tags: {json.dumps(clean_tags)}",
    ]
    if source.strip():
        lines.append(f"source: {json.dumps(source.strip())}")
    lines.extend([
        "---",
        "",
        f"# {title}",
        "",
        f"- **What we chose:** {what.strip()}",
        f"- **Why:** {why.strip()}",
        f"- **What breaks if changed:** {breaks.strip()}",
    ])
    if source.strip():
        lines.append(f"- **Source / Evidence:** `{source.strip()}`")
    lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def list_index(vault: Path, subdir: str = "engineering") -> list[str]:
    vault_resolved = vault.resolve()
    target_dir = (vault_resolved / subdir).resolve()
    if not target_dir.is_relative_to(vault_resolved):
        raise ValueError(f"Refusing to read outside vault: subdir '{subdir}' resolves to {target_dir}")
    if not target_dir.is_dir():
        return []
    entries: list[str] = []
    for p in sorted(target_dir.glob("*.md")):
        title = p.stem
        tags_list: list[str] = []
        lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        if lines and lines[0].strip() == "---":
            in_tags_block = False
            for line in lines[1:]:
                if line.strip() == "---":
                    break
                if in_tags_block:
                    if line.lstrip().startswith("- "):
                        raw_item = line.lstrip()[2:].strip()
                        try:
                            tags_list.append(str(json.loads(raw_item)))
                        except Exception:
                            tags_list.append(raw_item.strip("\"'"))
                        continue
                    elif line.strip() == "":
                        continue
                    else:
                        in_tags_block = False
                if line.startswith("title:"):
                    raw = line.split(":", 1)[1].strip()
                    try:
                        title = str(json.loads(raw))
                    except Exception:
                        title = raw.strip("\"'")
                elif line.startswith("tags:"):
                    raw_t = line.split(":", 1)[1].strip()
                    if not raw_t:
                        in_tags_block = True
                    else:
                        try:
                            parsed = json.loads(raw_t)
                            if isinstance(parsed, list):
                                tags_list.extend(str(x) for x in parsed)
                        except Exception:
                            inner = raw_t.strip("[] ")
                            if inner:
                                tags_list.extend(x.strip().strip("\"'") for x in inner.split(",") if x.strip())
        suffix = f" {json.dumps(tags_list)}" if tags_list else ""
        entries.append(f"- [[{p.stem}]] — {title}{suffix}")
    return entries


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Write or index distilled engineering notes in an Obsidian / Markdown vault.")
    ap.add_argument("--vault", type=Path, default=None, help="Vault path (default: DIGITAL_BRAIN_VAULT or ~/BuildAnything/brain)")
    ap.add_argument("--subdir", default="engineering", help="Subfolder inside the vault (default: engineering)")
    ap.add_argument("--index", action="store_true", help="List existing [[slug]] titles/tags in the vault and exit")
    ap.add_argument("--title", default=None)
    ap.add_argument("--type", dest="note_type", default="lesson", choices=["lesson", "decision", "handover", "gotcha"])
    ap.add_argument("--project", default=None)
    ap.add_argument("--tags", nargs="*", default=[])
    ap.add_argument("--source", default="")
    ap.add_argument("--what", default=None)
    ap.add_argument("--why", default=None)
    ap.add_argument("--breaks", default=None)
    ap.add_argument("--overwrite", action="store_true", help="Overwrite an existing note with the same slug")
    args = ap.parse_args(argv)
    vault = args.vault if args.vault is not None else default_vault()

    if args.index:
        entries = list_index(vault, subdir=args.subdir)
        if not entries:
            print(f"No notes yet in {(vault / args.subdir)}.")
        else:
            print("\n".join(entries))
        return 0

    missing = [k for k in ("title", "project", "what", "why", "breaks") if not getattr(args, k)]
    if missing:
        ap.error("the following arguments are required when not using --index: " + ", ".join(f"--{k}" for k in missing))

    out = write_note(
        vault=vault,
        title=args.title,
        note_type=args.note_type,
        project=args.project,
        tags=args.tags,
        what=args.what,
        why=args.why,
        breaks=args.breaks,
        source=args.source,
        subdir=args.subdir,
        overwrite=args.overwrite,
    )
    print(f"SAVED: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
