"""Write, index, and auto-map beginner-friendly Obsidian Markdown notes in a shared digital brain vault.

Supports rich Markdown bodies (--body / --body-file) with Obsidian callouts, Mermaid
diagrams, LaTeX math, code blocks, and [[wikilinks]], plus automatic Home.md generation
with pinned latest notes, topological reading order, dependency graph, and full directory.
Defaults to DIGITAL_BRAIN_VAULT, or ~/BuildAnything/brain if unset.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from collections import deque
from datetime import date
from pathlib import Path

DEFAULT_VAULT = Path.home() / "BuildAnything" / "brain"
WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")


def default_vault() -> Path:
    env_val = os.environ.get("DIGITAL_BRAIN_VAULT", "").strip()
    return Path(env_val) if env_val else DEFAULT_VAULT


def _slug(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", text.strip().lower()).strip("-")
    return s or "note"


def normalize_tags(raw_tags: list[str]) -> list[str]:
    """Normalize tags to valid Obsidian tags (no commas or spaces; kebab-case)."""
    out: set[str] = set()
    for item in raw_tags:
        for piece in re.split(r"[,;\s]+", item.strip()):
            cleaned = piece.strip().lstrip("#").lower()
            cleaned = re.sub(r"[^a-z0-9/_-]+", "-", cleaned).strip("-")
            if cleaned:
                out.add(cleaned)
    return sorted(out)


def _format_quick_body(title: str, what: str, why: str, breaks: str, source: str = "") -> str:
    parts = [
        f"# {title}",
        "",
        "> [!abstract] TL;DR",
        f"> **What we chose:** {what.strip()}",
        "",
        "> [!info] Why (The Reasoning)",
        f"> {why.strip()}",
        "",
        "> [!warning] What Breaks If Changed",
        f"> {breaks.strip()}",
    ]
    if source.strip():
        parts.extend(["", f"**Source / Evidence:** `{source.strip()}`"])
    return "\n".join(parts) + "\n"


def _parse_yaml_list(lines: list[str], start_idx: int, raw_inline: str) -> tuple[list[str], int]:
    items: list[str] = []
    if raw_inline:
        try:
            parsed = json.loads(raw_inline)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()], start_idx
        except Exception:
            inner = raw_inline.strip("[] ")
            if inner:
                return [x.strip().strip("\"'") for x in inner.split(",") if x.strip()], start_idx
        return items, start_idx
    idx = start_idx + 1
    while idx < len(lines):
        ln = lines[idx]
        if ln.strip() == "---":
            break
        if ln.lstrip().startswith("- "):
            raw_item = ln.lstrip()[2:].strip()
            try:
                items.append(str(json.loads(raw_item)).strip())
            except Exception:
                items.append(raw_item.strip("\"'"))
            idx += 1
        elif ln.strip() == "":
            idx += 1
        else:
            break
    return items, idx - 1


def _parse_note(path: Path, vault_resolved: Path) -> dict:
    raw = path.read_text(encoding="utf-8", errors="ignore")
    lines = raw.splitlines()
    meta: dict[str, object] = {
        "slug": path.stem,
        "path": path,
        "rel_folder": path.parent.relative_to(vault_resolved).as_posix(),
        "title": path.stem,
        "date": "",
        "type": "lesson",
        "project": "General",
        "tags": [],
        "prereqs": [],
        "mtime": path.stat().st_mtime,
    }
    body_start = 0
    if lines and lines[0].strip() == "---":
        i = 1
        while i < len(lines):
            line = lines[i]
            if line.strip() == "---":
                body_start = i + 1
                break
            if ":" in line:
                key, val = line.split(":", 1)
                key = key.strip()
                val = val.strip()
                if key in ("title", "date", "type", "project"):
                    try:
                        meta[key] = str(json.loads(val))
                    except Exception:
                        meta[key] = val.strip("\"'")
                elif key in ("tags", "prereqs"):
                    lst, end_i = _parse_yaml_list(lines, i, val)
                    meta[key] = lst
                    i = end_i
            i += 1

    # Extract wikilinks from body BEFORE any "## Used In" reverse-link section
    body_lines = lines[body_start:]
    fwd_lines: list[str] = []
    for ln in body_lines:
        if re.match(r"^##\s+used\s+in\b", ln.strip(), re.I):
            break
        fwd_lines.append(ln)
    body_links = []
    for m in WIKILINK_RE.finditer("\n".join(fwd_lines)):
        target_slug = m.group(1).strip().rsplit("/", 1)[-1]
        if target_slug and target_slug != path.stem and target_slug != "Home":
            body_links.append(target_slug)
    meta["body_links"] = sorted(set(body_links))
    return meta


def rebuild_home(vault: Path) -> Path:
    """Deterministically generate Home.md with pinned latest notes, reading order, dependency graph, and full directory."""
    vault_resolved = vault.resolve()
    vault_resolved.mkdir(parents=True, exist_ok=True)
    notes: list[dict] = []
    for p in sorted(vault_resolved.rglob("*.md")):
        rel = p.relative_to(vault_resolved)
        if any(part.startswith(".") for part in rel.parts):
            continue
        if rel.as_posix().lower() == "home.md":
            continue
        notes.append(_parse_note(p, vault_resolved))

    by_slug = {n["slug"]: n for n in notes}

    # Build directed dependency edges: prereq -> dependent
    prereqs_of: dict[str, list[str]] = {}
    dependents_of: dict[str, list[str]] = {n["slug"]: [] for n in notes}
    for n in notes:
        slug = n["slug"]
        explicit = [s.rsplit("/", 1)[-1] for s in n["prereqs"] if s.rsplit("/", 1)[-1] in by_slug and s.rsplit("/", 1)[-1] != slug]
        inferred = [
            s for s in n["body_links"]
            if s in by_slug and s != slug and (by_slug[s]["rel_folder"] == "fundamentals" or n["rel_folder"] != "fundamentals")
        ]
        deps = sorted(set(explicit) | set(inferred))
        prereqs_of[slug] = deps
        for d in deps:
            dependents_of[d].append(slug)

    # Topological layering (Kahn's algorithm) for Suggested Reading Order
    indeg = {s: len(prereqs_of[s]) for s in by_slug}
    layers: list[list[dict]] = []
    remaining = set(by_slug.keys())
    while remaining:
        ready = sorted(
            (s for s in remaining if indeg[s] == 0),
            key=lambda s: (0 if by_slug[s]["rel_folder"] == "fundamentals" else 1, by_slug[s]["date"], s),
        )
        if not ready:
            # Break any cycle deterministically
            ready = [sorted(remaining)[0]]
        layers.append([by_slug[s] for s in ready])
        for s in ready:
            remaining.remove(s)
            for dep in dependents_of[s]:
                if dep in remaining:
                    indeg[dep] = max(0, indeg[dep] - 1)

    # Latest added pinned (top 5 by date then mtime descending)
    latest = sorted(notes, key=lambda n: (str(n["date"]), float(n["mtime"]), n["slug"]), reverse=True)[:5]

    out_lines = [
        "---",
        'title: "Engineering Digital Brain — Home"',
        f"date: {date.today().isoformat()}",
        "type: moc",
        'tags: ["index", "home"]',
        "---",
        "",
        "# Engineering Digital Brain",
        "",
        "> [!tip] Latest Added (Pinned)",
    ]
    if latest:
        for n in latest:
            folder_badge = f"`{n['rel_folder']}`" if n["rel_folder"] != "." else "`root`"
            d_str = f" ({n['date']})" if n["date"] else ""
            out_lines.append(f"> - {folder_badge} [[{n['slug']}|{n['title']}]]{d_str}")
    else:
        out_lines.append("> - No notes yet.")

    out_lines.extend([
        "",
        "## Recommended Reading Order (Start Here → Applied)",
        "",
    ])
    if not layers:
        out_lines.append("_No notes in vault yet._")
    else:
        for lvl_idx, group in enumerate(layers, 1):
            label = "Start Here (No Prerequisites)" if lvl_idx == 1 else f"Level {lvl_idx} (Builds on Earlier Notes)"
            out_lines.append(f"### Step {lvl_idx} — {label}")
            for n in group:
                deps = prereqs_of[n["slug"]]
                req_txt = " _(requires: " + ", ".join(f"[[{d}]]" for d in deps) + ")_" if deps else " _(no prerequisites)_"
                folder_tag = f"`{n['rel_folder']}`" if n["rel_folder"] != "." else "`root`"
                out_lines.append(f"- {folder_tag} [[{n['slug']}|{n['title']}]]{req_txt}")
            out_lines.append("")

    # Auto-generated Mermaid dependency graph covering every note
    out_lines.extend([
        "## Knowledge Dependency Graph",
        "",
        "```mermaid",
        "flowchart LR",
    ])
    node_ids = {n["slug"]: f"N{idx}" for idx, n in enumerate(notes, 1)}
    fundamentals = [n for n in notes if n["rel_folder"] == "fundamentals"]
    applied = [n for n in notes if n["rel_folder"] != "fundamentals"]

    def _m_label(text: str) -> str:
        return text.replace('"', "'")

    if fundamentals:
        out_lines.append('  subgraph Fundamentals["1. Fundamentals (Ground Up)"]')
        for n in fundamentals:
            out_lines.append(f'    {node_ids[n["slug"]]}["{_m_label(n["title"])}"]')
        out_lines.append("  end")
    if applied:
        out_lines.append('  subgraph Engineering["2. Applied Project Lessons"]')
        for n in applied:
            out_lines.append(f'    {node_ids[n["slug"]]}["{_m_label(n["title"])}"]')
        out_lines.append("  end")
    for n in notes:
        for pre in prereqs_of[n["slug"]]:
            out_lines.append(f"  {node_ids[pre]} --> {node_ids[n['slug']]}")
    out_lines.extend(["```", ""])

    # Complete Directory guaranteeing 100% of vault notes are mentioned
    out_lines.append(f"## Complete Vault Directory ({len(notes)} Notes)")
    out_lines.append("")
    if fundamentals:
        out_lines.append("### Fundamentals")
        for n in sorted(fundamentals, key=lambda x: x["slug"]):
            out_lines.append(f"- [[{n['slug']}|{n['title']}]]")
        out_lines.append("")
    by_proj: dict[str, list[dict]] = {}
    for n in applied:
        by_proj.setdefault(str(n["project"] or "General"), []).append(n)
    for proj in sorted(by_proj.keys()):
        out_lines.append(f"### Project: {proj}")
        for n in sorted(by_proj[proj], key=lambda x: x["slug"]):
            out_lines.append(f"- [[{n['slug']}|{n['title']}]]")
        out_lines.append("")

    home_path = vault_resolved / "Home.md"
    home_path.write_text("\n".join(out_lines).rstrip() + "\n", encoding="utf-8")
    return home_path


def write_note(
    vault: Path,
    title: str,
    note_type: str,
    project: str,
    tags: list[str],
    what: str = "",
    why: str = "",
    breaks: str = "",
    source: str = "",
    subdir: str = "engineering",
    overwrite: bool = False,
    body: str = "",
    prereqs: list[str] | None = None,
    update_home: bool = True,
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

    clean_tags = normalize_tags(tags)
    clean_prereqs = sorted({p.strip().lstrip("[").rstrip("]") for p in (prereqs or []) if p.strip()})
    header = [
        "---",
        f"title: {json.dumps(title)}",
        f"date: {date.today().isoformat()}",
        f"type: {note_type}",
        f"project: {json.dumps(project)}",
        f"tags: {json.dumps(clean_tags)}",
    ]
    if clean_prereqs:
        header.append(f"prereqs: {json.dumps(clean_prereqs)}")
    if source.strip():
        header.append(f"source: {json.dumps(source.strip())}")
    header.extend(["---", ""])

    if body.strip():
        content = body.strip() + "\n"
        if not content.startswith("# "):
            content = f"# {title}\n\n" + content
    else:
        content = _format_quick_body(title, what, why, breaks, source)

    path.write_text("\n".join(header) + content, encoding="utf-8")
    if update_home:
        rebuild_home(vault_resolved)
    return path


def list_index(vault: Path, subdir: str = "") -> list[str]:
    """List notes across the whole vault (or a specific subdir) as '- [folder] [[slug]] — Title [tags]'."""
    vault_resolved = vault.resolve()
    target_dir = (vault_resolved / subdir).resolve() if subdir else vault_resolved
    if not target_dir.is_relative_to(vault_resolved):
        raise ValueError(f"Refusing to read outside vault: subdir '{subdir}' resolves to {target_dir}")
    if not target_dir.is_dir():
        return []
    entries: list[str] = []
    for p in sorted(target_dir.rglob("*.md")):
        rel = p.relative_to(vault_resolved)
        if any(part.startswith(".") for part in rel.parts) or rel.as_posix().lower() == "home.md":
            continue
        meta = _parse_note(p, vault_resolved)
        rel_folder = meta["rel_folder"]
        prefix = f"[{rel_folder}] " if rel_folder and rel_folder != "." else ""
        tags_list = meta["tags"]
        suffix = f" {json.dumps(tags_list)}" if tags_list else ""
        entries.append(f"- {prefix}[[{meta['slug']}]] — {meta['title']}{suffix}")
    return entries


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Write, index, or rebuild Home.md in an Obsidian digital brain vault.")
    ap.add_argument("--vault", type=Path, default=None, help="Vault path (default: DIGITAL_BRAIN_VAULT or ~/BuildAnything/brain)")
    ap.add_argument("--subdir", default="engineering", help="Subfolder inside the vault (default: engineering)")
    ap.add_argument("--index", action="store_true", help="List existing [[slug]] titles/tags across the vault and exit")
    ap.add_argument("--rebuild-home", action="store_true", help="Rebuild Home.md (latest pinned, reading order, dependency graph, all notes) and exit")
    ap.add_argument("--title", default=None)
    ap.add_argument("--type", dest="note_type", default="lesson", choices=["fundamental", "lesson", "decision", "handover", "gotcha"])
    ap.add_argument("--project", default="General")
    ap.add_argument("--tags", nargs="*", default=[])
    ap.add_argument("--prereqs", nargs="*", default=[], help="Prerequisite note slugs (used to build reading order & dependency graph in Home.md)")
    ap.add_argument("--source", default="")
    ap.add_argument("--body", default="", help="Rich Markdown body (callouts, Mermaid diagrams, LaTeX, tables, wikilinks)")
    ap.add_argument("--body-file", type=Path, default=None, help="Read rich Markdown body from a file")
    ap.add_argument("--what", default=None)
    ap.add_argument("--why", default=None)
    ap.add_argument("--breaks", default=None)
    ap.add_argument("--overwrite", action="store_true", help="Overwrite an existing note with the same slug")
    args = ap.parse_args(argv)
    vault = args.vault if args.vault is not None else default_vault()

    if args.rebuild_home:
        hp = rebuild_home(vault)
        print(f"REBUILT: {hp}")
        return 0

    if args.index:
        raw_argv = argv if argv is not None else os.sys.argv[1:]
        idx_sub = args.subdir if "--subdir" in raw_argv else ""
        entries = list_index(vault, subdir=idx_sub)
        if not entries:
            print(f"No notes yet in {vault}.")
        else:
            print("\n".join(entries))
        return 0

    body_text = args.body
    if args.body_file is not None:
        body_text = args.body_file.read_text(encoding="utf-8")

    if not args.title:
        ap.error("--title is required when not using --index or --rebuild-home")
    if not body_text.strip():
        missing = [k for k in ("what", "why", "breaks") if not getattr(args, k)]
        if missing:
            ap.error("provide --body/--body-file OR all of: " + ", ".join(f"--{k}" for k in missing))

    out = write_note(
        vault=vault,
        title=args.title,
        note_type=args.note_type,
        project=args.project,
        tags=args.tags,
        what=args.what or "",
        why=args.why or "",
        breaks=args.breaks or "",
        source=args.source,
        subdir=args.subdir,
        overwrite=args.overwrite,
        body=body_text,
        prereqs=args.prereqs,
    )
    print(f"SAVED: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
