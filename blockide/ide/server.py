#!/usr/bin/env python3
"""Zero-dependency local HTTP server for the Simulink-style Block-Diagram IDE PoC.
Uses analyzer.py to extract real dataflow graphs (AST Def-Use auto-wiring)
from Python, JS, and C source files on disk, and runs real sandbox verification tests.
"""
import argparse
import http.server
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.parse
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ide"))
import analyzer as _analyzer_mod  # noqa: E402
from spec_runner import verify_project_blocks  # noqa: E402

_ANALYZER_PATH = Path(_analyzer_mod.__file__).resolve()
_ANALYZER_MTIME = _ANALYZER_PATH.stat().st_mtime


def _fresh_analyzer():
    global _ANALYZER_MTIME
    try:
        mt = _ANALYZER_PATH.stat().st_mtime
        if mt != _ANALYZER_MTIME:
            importlib.reload(_analyzer_mod)
            _ANALYZER_MTIME = mt
    except Exception:
        pass
    return _analyzer_mod


def analyze_project(*args, **kwargs):
    return _fresh_analyzer().analyze_project(*args, **kwargs)


def load_language_packs(*args, **kwargs):
    return _fresh_analyzer().load_language_packs(*args, **kwargs)


def write_skeleton_dir(*args, **kwargs):
    return _fresh_analyzer().write_skeleton_dir(*args, **kwargs)

PROJECTS = {
    "blockide_ui": {
        "name": "BlockIDE UI (Self-Hosted)",
        "lang": "javascript",
        "badge": "Self-Hosted UI",
        "desc": "The Block-Diagram IDE's own modular JS frontend (state, syntax, layout, renderer, side_editor, workspace, app).",
        "files": [
            "ide/ui/state.js",
            "ide/ui/syntax.js",
            "ide/ui/layout.js",
            "ide/ui/renderer.js",
            "ide/ui/side_editor.js",
            "ide/ui/workspace.js",
            "ide/ui/app.js",
        ],
        "test_cmd": ["node", str(ROOT / "ide" / "ui" / "test_ui_core.mjs")],
    },
}


IGNORE_DIRS = _analyzer_mod.IGNORE_DIRS
BUILTIN_EXT_MAP = _analyzer_mod.BUILTIN_EXT_MAP


def _get_ext_map(extra_dir: Path | None = None) -> dict[str, str]:
    return _fresh_analyzer().get_ext_map(extra_dir)


def _collect_source_files(target: Path, ext_map: dict[str, str] | None = None, top_level_only: bool = False) -> list[dict]:
    ext_map = ext_map or _get_ext_map(target if target.is_dir() else target.parent)
    files_data = []
    if target.is_file() and target.suffix.lower() in ext_map:
        files_data.append({"name": target.name, "path": str(target), "content": target.read_text(encoding="utf-8", errors="replace")})
    elif target.is_dir():
        if top_level_only:
            for fp in sorted(target.iterdir()):
                if fp.is_file() and fp.suffix.lower() in ext_map:
                    files_data.append({"name": fp.name, "path": str(fp), "content": fp.read_text(encoding="utf-8", errors="replace")})
        else:
            for root_str, dirs, filenames in os.walk(target):
                dirs[:] = sorted(d for d in dirs if d not in IGNORE_DIRS and not d.startswith("."))
                root_p = Path(root_str)
                for fn in sorted(filenames):
                    fp = root_p / fn
                    if fp.suffix.lower() in ext_map:
                        files_data.append({"name": fp.name, "path": str(fp), "content": fp.read_text(encoding="utf-8", errors="replace")})
    return files_data


def _scan_dir_fast(target: Path, ext_map: dict[str, str], top_level_only: bool = False) -> tuple[int, str]:
    """Fast filename-only scan returning (source_file_count, dominant_lang) without reading file contents."""
    counts: dict[str, int] = {}
    total = 0
    if top_level_only:
        try:
            for fp in target.iterdir():
                if fp.is_file():
                    lid = ext_map.get(fp.suffix.lower())
                    if lid:
                        counts[lid] = counts.get(lid, 0) + 1
                        total += 1
        except OSError:
            pass
    else:
        for _root, dirs, filenames in os.walk(target):
            dirs[:] = [d for d in dirs if d not in IGNORE_DIRS and not d.startswith(".")]
            for fn in filenames:
                ext = Path(fn).suffix.lower()
                lid = ext_map.get(ext)
                if lid:
                    counts[lid] = counts.get(lid, 0) + 1
                    total += 1
    lang = max(counts, key=counts.get) if counts else "python"
    return total, lang


def _analyze_file_bundle(files_data: list[dict], forced_lang: str = "", extra_dir: Path | None = None, preset: str = "") -> tuple[str, int, dict]:
    ext_map = _get_ext_map(extra_dir)
    counts: dict[str, int] = {}
    for f in files_data:
        ext = Path(f["name"]).suffix.lower()
        lid = ext_map.get(ext)
        if lid:
            counts[lid] = counts.get(lid, 0) + 1
    lang = forced_lang or (max(counts, key=counts.get) if counts else "python")
    matched = [f for f in files_data if ext_map.get(Path(f["name"]).suffix.lower()) == lang]
    non_tests = [f for f in matched if not f["name"].lower().startswith("test")]
    use_files = non_tests if non_tests else matched
    analysis = analyze_project(use_files, lang, extra_dir=extra_dir, preset=preset)
    return lang, len(use_files), analysis


def _analyze_local_paths(paths: list[Path]) -> dict:
    """Read local files/folders directly from disk.
    Supports:
    1. Explicit `.blockide.json` workspace manifest -> returns one tab per declared project.
    2. Multi-project folder (subfolders with source files) -> auto-splits into tabs per project subfolder.
    3. Single file / folder with multiple `@entry` functions -> returns one tab per entry pipeline.
    """
    # 1. Explicit `.blockide.json` workspace manifest
    if len(paths) == 1 and paths[0].is_dir():
        manifest = paths[0] / ".blockide.json"
        if manifest.exists():
            cfg = json.loads(manifest.read_text(encoding="utf-8"))
            tabs = []
            root_preset = cfg.get("preset", "")
            for p_cfg in cfg.get("projects", []):
                sub = paths[0] / p_cfg["path"]
                if not sub.exists():
                    continue
                fdata = _collect_source_files(sub)
                if not fdata:
                    continue
                lang, fcount, analysis = _analyze_file_bundle(
                    fdata,
                    forced_lang=p_cfg.get("lang", ""),
                    extra_dir=sub,
                    preset=p_cfg.get("preset", root_preset),
                )
                tabs.append({
                    "id": p_cfg.get("id", sub.name),
                    "name": p_cfg.get("name", sub.name),
                    "lang": lang,
                    "preset": analysis.get("preset", "pipeline"),
                    "fileCount": fcount,
                    "entry": p_cfg.get("entry") or analysis["entry"],
                    "analysis": analysis,
                })
            if tabs:
                return {
                    "ok": True,
                    "source": ".blockide.json",
                    "paths": [str(p) for p in paths],
                    "label": cfg.get("name", paths[0].name),
                    "tabs": tabs,
                }

        # 2. Fast-scan multi-project / large monorepo subfolders -> lazy on-demand tabs!
        ext_map = _get_ext_map(paths[0])
        top_count, top_lang = _scan_dir_fast(paths[0], ext_map, top_level_only=True)
        sub_meta = []
        total_sub_files = 0
        for child in sorted(paths[0].iterdir(), key=lambda x: x.name.lower()):
            if not child.is_dir() or child.name in IGNORE_DIRS or child.name.startswith(".") or child.name in ("ide", "skills"):
                continue
            cnt, slang = _scan_dir_fast(child, ext_map, top_level_only=False)
            if cnt > 0:
                sub_meta.append((child, cnt, slang))
                total_sub_files += cnt

        if len(sub_meta) >= 2 and (total_sub_files + top_count > 60 or top_count == 0):
            lazy_tabs = []
            if top_count > 0:
                lazy_tabs.append({
                    "id": "__top__",
                    "name": f"{paths[0].name} (top-level)",
                    "path": str(paths[0]),
                    "topLevelOnly": True,
                    "lang": top_lang,
                    "fileCount": top_count,
                    "lazy": True,
                    "entry": "",
                    "analysis": None,
                })
            for child, cnt, slang in sub_meta:
                lazy_tabs.append({
                    "id": child.name,
                    "name": child.name,
                    "path": str(child),
                    "topLevelOnly": False,
                    "lang": slang,
                    "fileCount": cnt,
                    "lazy": True,
                    "entry": "",
                    "analysis": None,
                })
            # Pick a fast, representative default tab (non-test, 2..80 files) so the first render is snappy
            default_idx = 0
            for i, t in enumerate(lazy_tabs):
                nm = t["id"].lower()
                if nm not in ("tests", "test", "docs", "examples", "scripts") and 2 <= t["fileCount"] <= 80:
                    default_idx = i
                    break
            return {
                "ok": True,
                "source": "lazy-subfolders",
                "paths": [str(p) for p in paths],
                "label": paths[0].name,
                "defaultTabIdx": default_idx,
                "tabs": lazy_tabs,
            }

    # 3. Single project folder or file(s) — split into tabs if multiple @entry pipelines exist!
    files_data = []
    for p in paths:
        files_data.extend(_collect_source_files(p))
    if not files_data:
        return {"ok": False, "error": "No supported source files (.py, .js, .c, .h) found."}

    lang, fcount, analysis = _analyze_file_bundle(files_data)
    entries = [
        fn_id for fn_id, fn in analysis.get("functions", {}).items()
        if fn.get("entry") and fn_id in analysis.get("graphs", {})
    ]
    if len(entries) >= 2:
        tabs = [
            {
                "id": eid,
                "name": analysis["functions"][eid]["title"],
                "lang": lang,
                "fileCount": fcount,
                "entry": eid,
                "analysis": {**analysis, "entry": eid},
            }
            for eid in entries
        ]
    else:
        tabs = [{
            "id": paths[0].name,
            "name": paths[0].name if len(paths) == 1 else f"{paths[0].parent.name} ({len(paths)} files)",
            "lang": lang,
            "fileCount": fcount,
            "entry": analysis["entry"],
            "analysis": analysis,
        }]

    return {
        "ok": True,
        "source": "direct",
        "lang": lang,
        "fileCount": fcount,
        "paths": [str(p) for p in paths],
        "label": paths[0].name if len(paths) == 1 else f"{paths[0].parent.name} ({len(paths)} files)",
        "tabs": tabs,
        "analysis": tabs[0]["analysis"],
    }


def _encode_claude_project_dir(work_dir: Path) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "-", str(work_dir.resolve()))


def _extract_claude_first_prompt(jsonl_path: Path) -> str:
    try:
        with jsonl_path.open("r", encoding="utf-8", errors="replace") as fh:
            for _ in range(80):
                line = fh.readline()
                if not line:
                    break
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if obj.get("type") == "user":
                    msg = obj.get("message") or {}
                    content = msg.get("content")
                    text = ""
                    if isinstance(content, str):
                        text = content
                    elif isinstance(content, list):
                        for part in content:
                            if isinstance(part, dict) and part.get("type") == "text" and part.get("text"):
                                text = part["text"]
                                break
                    text = re.sub(r"\s+", " ", text).strip()
                    if text:
                        return text[:80]
    except OSError:
        pass
    return ""


def _discover_cli_sessions(cli_name: str, work_dir: Path, limit: int = 25) -> list[dict]:
    """Discover existing local CLI sessions (.claude/projects, .codex/sessions, .gemini/tmp) matching work_dir."""
    import datetime as _dt
    home = Path.home()
    sessions: list[dict] = []
    norm_cwd = str(work_dir.resolve()).lower().rstrip("\\/")

    if cli_name == "claude":
        proj_root = home / ".claude" / "projects"
        if proj_root.is_dir():
            encoded = _encode_claude_project_dir(work_dir).lower()
            matched_dirs = []
            for d in proj_root.iterdir():
                if not d.is_dir():
                    continue
                dn = d.name.lower()
                if dn == encoded or dn.startswith(encoded + "-") or encoded.startswith(dn + "-"):
                    matched_dirs.append((0 if dn == encoded else 1, d))
            matched_dirs.sort(key=lambda x: x[0])
            cand_files = []
            for prio, d in matched_dirs[:4]:
                for fp in d.glob("*.jsonl"):
                    try:
                        st = fp.stat()
                        cand_files.append((prio, -st.st_mtime, st.st_mtime, fp, d.name))
                    except OSError:
                        pass
            cand_files.sort()
            for _prio, _neg, mtime, fp, folder_name in cand_files[:limit]:
                title = _extract_claude_first_prompt(fp) or f"Session {fp.stem[:8]}"
                ts = _dt.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
                sessions.append({
                    "id": fp.stem,
                    "title": title,
                    "updatedAt": ts,
                    "folder": folder_name,
                    "cli": "claude",
                })

    elif cli_name == "codex":
        sess_root = home / ".codex" / "sessions"
        if sess_root.is_dir():
            cand = []
            for fp in sess_root.rglob("*.jsonl"):
                try:
                    cand.append((fp.stat().st_mtime, fp))
                except OSError:
                    pass
            cand.sort(reverse=True)
            for mtime, fp in cand[:120]:
                try:
                    with fp.open("r", encoding="utf-8", errors="replace") as fh:
                        first = fh.readline()
                        obj = json.loads(first) if first else {}
                        payload = obj.get("payload") or {}
                        scwd = str(payload.get("cwd") or "").lower().rstrip("\\/")
                        sid = str(payload.get("id") or fp.stem)
                        if not scwd or (scwd != norm_cwd and not scwd.startswith(norm_cwd + "\\") and not norm_cwd.startswith(scwd + "\\")):
                            continue
                        title = ""
                        for _ in range(40):
                            ln = fh.readline()
                            if not ln:
                                break
                            try:
                                o2 = json.loads(ln)
                                p2 = o2.get("payload") or {}
                                if o2.get("type") == "response_item" and p2.get("role") == "user":
                                    for c in (p2.get("content") or []):
                                        if isinstance(c, dict) and c.get("text"):
                                            title = re.sub(r"\s+", " ", c["text"]).strip()[:80]
                                            break
                                if title:
                                    break
                            except Exception:
                                continue
                        ts = _dt.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
                        sessions.append({
                            "id": sid,
                            "title": title or f"Codex {sid[:8]}",
                            "updatedAt": ts,
                            "folder": str(payload.get("cwd") or ""),
                            "cli": "codex",
                        })
                        if len(sessions) >= limit:
                            break
                except Exception:
                    continue

    return sessions


def _read_cli_session_preview(cli_name: str, session_id: str, work_dir: Path, max_msgs: int = 8) -> list[dict]:
    """Return the last few user/assistant messages from a discovered Claude or Codex session JSONL."""
    home = Path.home()
    msgs: list[dict] = []
    if cli_name == "claude":
        proj_root = home / ".claude" / "projects"
        target = None
        if proj_root.is_dir():
            for fp in proj_root.glob(f"*/{session_id}.jsonl"):
                target = fp
                break
        if target and target.is_file():
            try:
                for line in target.read_text(encoding="utf-8", errors="replace").splitlines():
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    t = obj.get("type")
                    if t in ("user", "assistant"):
                        content = (obj.get("message") or {}).get("content")
                        text = ""
                        if isinstance(content, str):
                            text = content
                        elif isinstance(content, list):
                            parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text" and p.get("text")]
                            text = "\n".join(parts)
                        text = text.strip()
                        if text:
                            msgs.append({"role": t, "text": text[:1600]})
            except OSError:
                pass
    return msgs[-max_msgs:]


def _find_blockide_skills() -> tuple[Path | None, list[Path]]:
    """Locate BlockIDE skill directories (block-ide-transform / block-ide-code) so the CLI agent can read SKILL.md."""
    candidates = [
        ROOT.parent / ".agents" / "skills",
        ROOT.parent,
        ROOT / "skills",
    ]
    for base in candidates:
        found = []
        for sname in ("block-ide-transform", "block-ide-code"):
            sm = base / sname / "SKILL.md"
            if sm.is_file():
                found.append(sm.resolve())
        if found:
            return base.resolve(), found
    return None, []


def _build_agent_prompt(batch_items: list[dict], prompt_raw: str, ctx: dict, skill_paths: list[Path]) -> str:
    skill_line = ""
    if skill_paths:
        skill_line = "BlockIDE Skill Docs (accessible on disk for full rules):\n" + "\n".join(f"  - {p}" for p in skill_paths) + "\n"
    tag_guide = (
        "BlockIDE Comment Syntax (use `#` for Python, `//` for JS/TS/C/C++/Rust/Go):\n"
        "  Above `def`/`class`/`function` (or its decorators): `@desc`, `@in name: type - desc`, `@out name: type - desc`, `@group Domain | Sub`, `@color blue|green|teal|purple|orange|red`\n"
        "  Inside a function body (for inline statement blocks): `@cell Short step title`, `@if Guard description` (never `@desc/@in/@out` on inline statements; always place `@cell` directly BEFORE any enclosing `if`/`for`/`while` header, not inside its body)"
    )
    if batch_items:
        lines_out = [
            f"[BlockIDE Batch Request — {len(batch_items)} item(s)]",
            "Process every item below in one pass. When edits to code or BlockIDE comments are requested, edit the files on disk directly — the IDE will automatically reload the diagram. Reply concisely in Markdown with a per-item summary.",
            skill_line + tag_guide,
            "",
        ]
        for idx, it in enumerate(batch_items, 1):
            lines_out.append(f"### Item {idx}")
            if it.get("tabName"):
                lines_out.append(f"- Tab: {it['tabName']}")
            if it.get("scopeId"):
                lines_out.append(f"- Scope: {it['scopeId']}")
            if it.get("blockKind"):
                lines_out.append(f"- Block Kind: {it['blockKind']}")
            if it.get("blockTitle"):
                loc = f"{it.get('filePath', '')}:L{it.get('startLine', '')}-L{it.get('endLine', '')}" if it.get("filePath") else ""
                lines_out.append(f"- Target Block: {it['blockTitle']} ({it.get('blockFn', '')}) {loc}".strip())
            if it.get("group"):
                lines_out.append(f"- Group: {it['group']}")
            lines_out.append(f"- Request: {(it.get('prompt') or '').strip()}")
            lines_out.append("")
        return "\n".join(lines_out).strip()

    ctx_lines = ["[BlockIDE UI Context]"]
    if ctx.get("tabName"):
        ctx_lines.append(f"Tab: {ctx['tabName']}")
    if ctx.get("scopeId"):
        ctx_lines.append(f"Active scope: {ctx['scopeId']}")
    if ctx.get("blockKind"):
        ctx_lines.append(f"Block Kind: {ctx['blockKind']}")
    if ctx.get("blockTitle"):
        loc = f"{ctx.get('filePath', '')}:L{ctx.get('startLine', '')}-L{ctx.get('endLine', '')}" if ctx.get("filePath") else ""
        ctx_lines.append(f"Selected block: {ctx['blockTitle']} ({ctx.get('blockFn', '')}) {loc}".strip())
    if ctx.get("group"):
        ctx_lines.append(f"Group: {ctx['group']}")
    ctx_lines.append(skill_line + tag_guide)
    ctx_lines.append("Edit files on disk directly when requested; reply concisely in Markdown.")
    return "\n".join(ctx_lines) + "\n\nUser request:\n" + prompt_raw


def _native_pick(mode: str) -> list[str]:
    """Launch native Windows Explorer folder/file picker dialog in the foreground."""
    if os.name == "nt":
        if mode == "folder":
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$owner = New-Object System.Windows.Forms.Form; "
                "$owner.TopMost = $true; $owner.StartPosition = 'CenterScreen'; "
                "$owner.Opacity = 0; $owner.ShowInTaskbar = $false; $owner.Show(); $owner.Activate(); "
                "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog; "
                "$dlg.Description = 'Choose Project Folder'; "
                "$dlg.UseDescriptionForTitle = $true; "
                "$res = $dlg.ShowDialog($owner); $owner.Close(); "
                "if ($res -eq [System.Windows.Forms.DialogResult]::OK -and $dlg.SelectedPath) { Write-Output $dlg.SelectedPath }"
            )
        else:
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$owner = New-Object System.Windows.Forms.Form; "
                "$owner.TopMost = $true; $owner.StartPosition = 'CenterScreen'; "
                "$owner.Opacity = 0; $owner.ShowInTaskbar = $false; $owner.Show(); $owner.Activate(); "
                "$dlg = New-Object System.Windows.Forms.OpenFileDialog; "
                "$dlg.Title = 'Choose Source File(s)'; $dlg.Multiselect = $true; "
                "$dlg.Filter = 'Code Files|*.py;*.js;*.mjs;*.ts;*.c;*.h;*.cpp;*.ino;*.rs;*.go|All Files|*.*'; "
                "$res = $dlg.ShowDialog($owner); $owner.Close(); "
                "if ($res -eq [System.Windows.Forms.DialogResult]::OK) { $dlg.FileNames | ForEach-Object { Write-Output $_ } }"
            )
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-STA", "-WindowStyle", "Hidden", "-Command", ps_script],
            capture_output=True, text=True, timeout=180,
        )
        if proc.returncode == 0:
            lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
            return lines
        return []

    code = (
        "import tkinter as tk, tkinter.filedialog as fd, json; "
        "r = tk.Tk(); r.withdraw(); r.lift(); r.attributes('-topmost', True); "
        "p = fd.askdirectory(parent=r, title='Choose Project Folder'); r.destroy(); "
        "print(json.dumps([p] if p else []))"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=180)
    if proc.returncode == 0 and proc.stdout.strip():
        return json.loads(proc.stdout.strip())
    return []


class IdeHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, format, *args):
        pass

    def _send_json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def copyfile(self, source, outputfile):
        try:
            super().copyfile(source, outputfile)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/analyze":
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            body = json.loads(raw)
            lang = body.get("lang", "python")
            code = body.get("code", "")
            try:
                analysis = analyze_project([{"name": "custom." + ("py" if lang == "python" else "js" if lang == "javascript" else "c"), "content": code}], lang)
                return self._send_json({"ok": True, "analysis": analysis})
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, 400)

        if parsed.path == "/api/write-file":
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            file_path = Path(body.get("filePath", ""))
            content = body.get("content", "")
            if not file_path.is_file():
                return self._send_json({"ok": False, "error": "File does not exist on disk."}, 400)
            try:
                file_path.write_text(content, encoding="utf-8")
                return self._send_json({"ok": True, "filePath": str(file_path)})
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, 500)

        if parsed.path == "/api/save-block":
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            file_path = Path(body.get("filePath", ""))
            start_line = int(body.get("startLine", 0))
            end_line = int(body.get("endLine", 0))
            new_content = body.get("newContent", "")
            if not file_path.is_file() or start_line < 1 or end_line < start_line:
                return self._send_json({"ok": False, "error": "Invalid file path or line range."}, 400)
            try:
                orig_text = file_path.read_text(encoding="utf-8")
                eol = "\r\n" if "\r\n" in orig_text else "\n"
                orig_lines = orig_text.splitlines()
                replacement_lines = new_content.splitlines()
                updated_lines = orig_lines[: start_line - 1] + replacement_lines + orig_lines[end_line:]
                file_path.write_text(eol.join(updated_lines) + eol, encoding="utf-8")
                return self._send_json({"ok": True, "filePath": str(file_path)})
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, 500)

        if parsed.path == "/api/verify-blocks":
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
            target_str = (body.get("path") or "").strip()
            forced_lang = (body.get("lang") or "").strip()
            top_only = bool(body.get("topLevelOnly", False))
            approved_cmd = body.get("testCmd") if isinstance(body.get("testCmd"), list) else None
            if not target_str or not Path(target_str).exists():
                return self._send_json({"ok": False, "error": "Local project path does not exist."}, 400)
            target_p = Path(target_str)
            try:
                fdata = _collect_source_files(target_p, top_level_only=top_only)
                if not fdata:
                    return self._send_json({"ok": False, "error": "No supported source files found."}, 400)
                lang, _fc, analysis = _analyze_file_bundle(fdata, forced_lang=forced_lang, extra_dir=target_p if target_p.is_dir() else target_p.parent)
                ext_map = _get_ext_map(target_p if target_p.is_dir() else target_p.parent)
                file_paths = [Path(f["path"]) for f in fdata if ext_map.get(Path(f["name"]).suffix.lower()) == lang]
                per_block = verify_project_blocks(lang, file_paths, analysis["functions"], approved_cmd)
                return self._send_json({"ok": True, "lang": lang, "blocks": per_block})
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, 500)

        if parsed.path == "/api/mkdir":
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
            parent_dir = Path((body.get("dir") or "").strip() or str(ROOT))
            folder_name = (body.get("name") or "").strip()
            if not folder_name or any(ch in folder_name for ch in ("/", "\\", "..", ":", "*", "?", '"', "<", ">", "|")):
                return self._send_json({"ok": False, "error": "Invalid folder name."}, 400)
            if not parent_dir.is_dir():
                return self._send_json({"ok": False, "error": "Parent directory does not exist."}, 400)
            new_dir = parent_dir / folder_name
            try:
                new_dir.mkdir(parents=False, exist_ok=True)
                return self._send_json({"ok": True, "path": str(new_dir), "name": folder_name})
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, 500)

        if parsed.path == "/api/open-tab":
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            tab_path = Path(body.get("path", ""))
            top_only = bool(body.get("topLevelOnly", False))
            forced_lang = body.get("lang", "")
            preset = body.get("preset", "")
            if not tab_path.exists():
                return self._send_json({"ok": False, "error": "Tab path does not exist on disk."}, 400)
            try:
                fdata = _collect_source_files(tab_path, top_level_only=top_only)
                if not fdata:
                    return self._send_json({"ok": False, "error": "No supported source files found in this folder."}, 400)
                lang, fcount, analysis = _analyze_file_bundle(fdata, forced_lang=forced_lang, extra_dir=tab_path if tab_path.is_dir() else tab_path.parent, preset=preset)
                return self._send_json({
                    "ok": True,
                    "lang": lang,
                    "fileCount": fcount,
                    "preset": analysis.get("preset", "pipeline"),
                    "entry": analysis.get("entry", ""),
                    "analysis": analysis,
                })
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, 500)

        if parsed.path == "/api/open-path":
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            raw_paths = body.get("paths") or ([body["path"]] if body.get("path") else [])
            p_objs = [Path(p) for p in raw_paths if p and Path(p).exists()]
            if not p_objs:
                return self._send_json({"ok": False, "error": "Path does not exist on disk."}, 400)
            try:
                return self._send_json(_analyze_local_paths(p_objs))
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, 400)

        if parsed.path == "/api/analyze-files":
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            body = json.loads(raw)
            files = body.get("files", [])
            if not files:
                return self._send_json({"ok": False, "error": "No supported source files (.py, .js, .c, .h) found."}, 400)
            # Auto-detect language from file extensions
            counts = {"python": 0, "javascript": 0, "c": 0}
            for f in files:
                n = f.get("name", "").lower()
                if n.endswith(".py"):
                    counts["python"] += 1
                elif n.endswith((".js", ".mjs", ".cjs", ".ts")):
                    counts["javascript"] += 1
                elif n.endswith((".c", ".h", ".cpp", ".hpp", ".ino")):
                    counts["c"] += 1
            lang = max(counts, key=counts.get)
            if counts[lang] == 0:
                return self._send_json({"ok": False, "error": "No .py, .js, or .c/.h files found in selection."}, 400)
            # Filter to matching language files (and skip test_* files when non-test files exist)
            exts = (".py",) if lang == "python" else (".js", ".mjs", ".cjs", ".ts") if lang == "javascript" else (".c", ".h", ".cpp", ".hpp", ".ino")
            matched = [f for f in files if f.get("name", "").lower().endswith(exts)]
            non_tests = [f for f in matched if not Path(f["name"]).name.lower().startswith("test")]
            use_files = non_tests if non_tests else matched
            try:
                analysis = analyze_project(use_files, lang)
                return self._send_json({"ok": True, "lang": lang, "fileCount": len(use_files), "analysis": analysis})
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, 400)

        if parsed.path == "/api/export-skeleton":
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            body = json.loads(raw)
            analysis = body.get("analysis")
            project_name = body.get("projectName") or "Project"
            target_dir_str = body.get("targetDir") or ""
            project_id = body.get("projectId") or ""
            base_dir = Path(target_dir_str).resolve() if target_dir_str else None
            if base_dir and base_dir.is_file():
                base_dir = base_dir.parent
            if not base_dir and project_id in PROJECTS:
                first_f = ROOT / PROJECTS[project_id]["files"][0]
                base_dir = first_f.parent
            if not base_dir:
                base_dir = ROOT
            if not analysis and project_id in PROJECTS:
                meta = PROJECTS[project_id]
                files_data = [{"path": str(ROOT / r), "name": Path(r).name, "content": (ROOT / r).read_text(encoding="utf-8")} for r in meta["files"]]
                analysis = analyze_project(files_data, meta["lang"])
                project_name = meta["name"]
            if not analysis:
                return self._send_json({"ok": False, "error": "No analysis available to export."}, 400)
            out_root, written, total_bytes = write_skeleton_dir(analysis, base_dir=base_dir, project_name=project_name)
            idx_text = (out_root / "index.yaml").read_text(encoding="utf-8")
            return self._send_json({
                "ok": True,
                "path": str(out_root),
                "fileCount": len(written),
                "bytes": total_bytes,
                "indexYaml": idx_text,
            })

        if parsed.path in ("/api/agent/chat", "/api/agent/chat/stream"):
            is_stream = parsed.path.endswith("/stream")
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
            batch_items = body.get("batch") or []
            prompt_raw = (body.get("prompt") or "").strip()
            if not batch_items and not prompt_raw:
                return self._send_json({"ok": False, "error": "Empty prompt and empty batch."}, 400)
            cli_name = (body.get("cli") or "claude").strip().lower()
            req_cwd = (body.get("cwd") or "").strip()
            work_dir = Path(req_cwd) if req_cwd and Path(req_cwd).exists() else ROOT
            if work_dir.is_file():
                work_dir = work_dir.parent
            ctx = body.get("context") or {}
            session_id = (body.get("sessionId") or "").strip()
            allow_edits = bool(body.get("allowEdits", True))
            skills_dir, skill_paths = _find_blockide_skills()
            full_prompt = _build_agent_prompt(batch_items, prompt_raw, ctx, skill_paths)

            cli_bin = shutil.which(cli_name)
            if not cli_bin:
                return self._send_json({
                    "ok": False,
                    "error": f"CLI '{cli_name}' not found on PATH. Install it or pick another installed CLI in the Agent panel.",
                }, 400)

            if cli_name == "claude":
                if is_stream:
                    cmd = [cli_bin, "-p", full_prompt, "--output-format", "stream-json", "--verbose", "--include-partial-messages"]
                else:
                    cmd = [cli_bin, "-p", full_prompt, "--output-format", "json"]
                if allow_edits:
                    cmd.extend(["--permission-mode", "acceptEdits"])
                if skills_dir:
                    cmd.extend(["--add-dir", str(skills_dir)])
                if session_id:
                    cmd.extend(["--resume", session_id])
            elif cli_name == "gemini":
                cmd = [cli_bin, "-p", full_prompt]
                if allow_edits:
                    cmd.append("--yolo")
            elif cli_name == "codex":
                if session_id:
                    cmd = [cli_bin, "exec", "resume"]
                    if allow_edits:
                        cmd.append("--full-auto")
                    cmd.extend([session_id, full_prompt])
                else:
                    cmd = [cli_bin, "exec"]
                    if allow_edits:
                        cmd.append("--full-auto")
                    cmd.append(full_prompt)
            else:
                cmd = [cli_bin, "-p", full_prompt]

            if is_stream:
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self.end_headers()

                    def _emit(ev_obj: dict):
                        chunk = ("data: " + json.dumps(ev_obj) + "\n\n").encode("utf-8")
                        self.wfile.write(chunk)
                        self.wfile.flush()

                    proc = subprocess.Popen(
                        cmd,
                        cwd=str(work_dir),
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        bufsize=1,
                    )
                    accum_text = []
                    final_reply = ""
                    new_sid = session_id
                    if proc.stdout:
                        for raw_line in proc.stdout:
                            line = raw_line.rstrip("\r\n")
                            if not line:
                                continue
                            if cli_name == "claude" and line.startswith("{"):
                                try:
                                    ev = json.loads(line)
                                except Exception:
                                    continue
                                if ev.get("session_id") and ev.get("session_id") != new_sid:
                                    new_sid = ev["session_id"]
                                    _emit({"type": "session", "sessionId": new_sid})
                                etype = ev.get("type")
                                if etype == "stream_event":
                                    inner = ev.get("event") or {}
                                    itype = inner.get("type")
                                    if itype == "content_block_delta":
                                        delta = inner.get("delta") or {}
                                        if delta.get("type") == "text_delta" and delta.get("text"):
                                            accum_text.append(delta["text"])
                                            _emit({"type": "delta", "text": delta["text"]})
                                    elif itype == "content_block_start":
                                        cb = inner.get("content_block") or {}
                                        if cb.get("type") == "tool_use" and cb.get("name"):
                                            _emit({"type": "status", "text": f"Running tool: {cb['name']}..."})
                                elif etype == "result":
                                    final_reply = ev.get("result") or "".join(accum_text)
                                    if ev.get("session_id"):
                                        new_sid = ev["session_id"]
                            else:
                                accum_text.append(line + "\n")
                                _emit({"type": "delta", "text": line + "\n"})

                    stderr_txt = proc.stderr.read().strip() if proc.stderr else ""
                    rc = proc.wait()
                    reply_out = (final_reply or "".join(accum_text)).strip() or stderr_txt or "(no output)"
                    _emit({
                        "type": "done",
                        "ok": rc == 0,
                        "reply": reply_out,
                        "sessionId": new_sid,
                        "cli": cli_name,
                        "shouldReload": rc == 0,
                        "error": "" if rc == 0 else (stderr_txt or f"Exited with code {rc}"),
                    })
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    try:
                        proc.kill()
                    except Exception:
                        pass
                except Exception as exc:
                    try:
                        self.wfile.write(("data: " + json.dumps({"type": "done", "ok": False, "error": str(exc)}) + "\n\n").encode("utf-8"))
                        self.wfile.flush()
                    except Exception:
                        pass
                return

            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(work_dir),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=180,
                )
                raw_out = (proc.stdout or "").strip()
                raw_err = (proc.stderr or "").strip()
                reply_text = raw_out or raw_err or "(no output)"
                new_sid = session_id
                if cli_name == "claude" and raw_out.startswith("{"):
                    try:
                        j = json.loads(raw_out)
                        reply_text = j.get("result") or j.get("text") or raw_out
                        new_sid = j.get("session_id") or session_id
                    except Exception:
                        pass
                return self._send_json({
                    "ok": proc.returncode == 0,
                    "reply": reply_text,
                    "sessionId": new_sid,
                    "cli": cli_name,
                    "shouldReload": proc.returncode == 0,
                    "error": "" if proc.returncode == 0 else (raw_err or f"Exited with code {proc.returncode}"),
                })
            except subprocess.TimeoutExpired:
                return self._send_json({"ok": False, "error": "Agent timed out after 180s."}, 504)
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, 500)

        return self._send_json({"ok": False, "error": "Not found"}, 404)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            self.path = "/ide/index.html"
            return super().do_GET()

        if parsed.path == "/api/read-file":
            qs = urllib.parse.parse_qs(parsed.query)
            fp = Path(qs.get("path", [""])[0])
            if not fp.is_file():
                return self._send_json({"ok": False, "error": "File not found."}, 404)
            return self._send_json({
                "ok": True,
                "path": str(fp),
                "name": fp.name,
                "content": fp.read_text(encoding="utf-8", errors="replace"),
            })

        if parsed.path == "/api/languages":
            return self._send_json({"ok": True, "languages": load_language_packs()})

        if parsed.path == "/api/agent/status":
            available = [c for c in ("claude", "gemini", "codex") if shutil.which(c)]
            return self._send_json({"ok": True, "available": available, "default": available[0] if available else "claude"})

        if parsed.path == "/api/agent/sessions":
            qs = urllib.parse.parse_qs(parsed.query)
            cli_name = (qs.get("cli", ["claude"])[0] or "claude").strip().lower()
            req_cwd = (qs.get("cwd", [""])[0] or "").strip()
            work_dir = Path(req_cwd) if req_cwd and Path(req_cwd).exists() else ROOT
            if work_dir.is_file():
                work_dir = work_dir.parent
            sessions = _discover_cli_sessions(cli_name, work_dir)
            return self._send_json({"ok": True, "cli": cli_name, "cwd": str(work_dir), "sessions": sessions})

        if parsed.path == "/api/agent/session-preview":
            qs = urllib.parse.parse_qs(parsed.query)
            cli_name = (qs.get("cli", ["claude"])[0] or "claude").strip().lower()
            sid = (qs.get("id", [""])[0] or "").strip()
            req_cwd = (qs.get("cwd", [""])[0] or "").strip()
            work_dir = Path(req_cwd) if req_cwd and Path(req_cwd).exists() else ROOT
            if work_dir.is_file():
                work_dir = work_dir.parent
            msgs = _read_cli_session_preview(cli_name, sid, work_dir) if sid else []
            return self._send_json({"ok": True, "sessionId": sid, "messages": msgs})

        if parsed.path == "/api/browse":
            qs = urllib.parse.parse_qs(parsed.query)
            req_dir = qs.get("dir", [""])[0].strip()
            target = Path(req_dir) if req_dir else ROOT
            if not target.exists() or not target.is_dir():
                target = ROOT
            ext_map = _get_ext_map(target)
            entries = []
            try:
                for child in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
                    if child.name in IGNORE_DIRS or child.name.startswith("."):
                        continue
                    if child.is_dir():
                        entries.append({"name": child.name, "path": str(child), "kind": "dir"})
                    elif child.suffix.lower() in ext_map:
                        entries.append({"name": child.name, "path": str(child), "kind": "file"})
            except PermissionError:
                pass
            parent_str = str(target.parent) if target.parent != target else ""
            return self._send_json({
                "ok": True,
                "dir": str(target),
                "parent": parent_str,
                "entries": entries,
            })

        if parsed.path in ("/api/pick-folder", "/api/pick-file"):
            mode = "folder" if parsed.path.endswith("folder") else "file"
            try:
                chosen = _native_pick(mode)
                if not chosen:
                    return self._send_json({"ok": False, "cancelled": True})
                return self._send_json(_analyze_local_paths([Path(p) for p in chosen]))
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, 500)

        if parsed.path == "/api/projects":
            payload = {}
            for pid, meta in PROJECTS.items():
                files_data = []
                for rel in meta["files"]:
                    fp = ROOT / rel
                    files_data.append({
                        "path": str(fp),
                        "name": fp.name,
                        "content": fp.read_text(encoding="utf-8") if fp.exists() else "",
                    })
                analysis = analyze_project(files_data, meta["lang"])
                payload[pid] = {
                    "id": pid,
                    "name": meta["name"],
                    "lang": meta["lang"],
                    "badge": meta["badge"],
                    "desc": meta["desc"],
                    "playable": meta.get("playable", False),
                    "analysis": analysis,
                }
            return self._send_json(payload)

        if parsed.path == "/api/verify-blocks":
            qs = urllib.parse.parse_qs(parsed.query)
            pid = qs.get("project", [""])[0]
            if pid not in PROJECTS:
                return self._send_json({"ok": False, "error": "Unknown project"}, 400)
            meta = PROJECTS[pid]
            file_paths = [ROOT / r for r in meta["files"]]
            files_data = [{"name": fp.name, "path": str(fp), "content": fp.read_text(encoding="utf-8") if fp.exists() else ""} for fp in file_paths]
            analysis = analyze_project(files_data, meta["lang"])
            per_block = verify_project_blocks(meta["lang"], file_paths, analysis["functions"], meta["test_cmd"])
            return self._send_json({"ok": True, "blocks": per_block})

        if parsed.path == "/api/test":
            qs = urllib.parse.parse_qs(parsed.query)
            pid = qs.get("project", [""])[0]
            if pid not in PROJECTS:
                return self._send_json({"ok": False, "output": "Unknown project"}, 400)
            cmd = PROJECTS[pid]["test_cmd"]
            try:
                proc = subprocess.run(
                    cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=30
                )
                out = (proc.stdout or "") + (proc.stderr or "")
                return self._send_json({"ok": proc.returncode == 0, "output": out.strip()})
            except Exception as exc:
                return self._send_json({"ok": False, "output": str(exc)}, 500)

        return super().do_GET()


def main():
    parser = argparse.ArgumentParser(description="Block-Diagram IDE local server")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    parser.add_argument("--open", dest="open_path", default="", help="Optional local folder/file to auto-open")
    parser.add_argument("--browser", action="store_true", help="Open default browser automatically")
    args = parser.parse_args()

    url = f"http://127.0.0.1:{args.port}/"
    if args.open_path:
        url += "?open=" + urllib.parse.quote(str(Path(args.open_path).resolve()))

    server = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), IdeHandler)
    print(f"Block-Diagram IDE running at {url}", flush=True)
    if args.browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
