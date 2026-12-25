#!/usr/bin/env python3
"""Optional mechanical hook for BuildAnything's 2-tier pasted-error triage & tuning breaker.

Enforces:
  1. Attempt #2+ circuit-breaker, 1-file Tier-1 cap, and anti-masking guard on pasted errors.
  2. Per-file no-progress tuning breaker (arms even with 0 user prompts): after 3 non-improving
     edit->eval cycles on the same file, blocks further edits (exit 2) until a batch sweep or
     explicit Tier-2 diagnosis is recorded.

Works with Claude Code / Antigravity JSON hook stdin (both `PostToolUse` and `PostToolUseFailure`)
OR direct CLI flags:
  - `python error_guard.py prompt`
  - `python error_guard.py pre-edit`
  - `python error_guard.py post-run [--hook-event PostToolUse|PostToolUseFailure]`
  - `python error_guard.py record-eval --file <path> --metric <float> [--verdict pass|fail] [--sweep]`
  - `python error_guard.py diagnose --root-cause "..." --hypotheses "..."`
  - `python error_guard.py status` / `clear`
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any, Iterator

DEFAULT_TTL_SECONDS = 30 * 60  # 30 minutes auto-expiry (paused while edit_pending_verify is True)
DEFAULT_TUNING_LIMIT = 3       # max consecutive non-improving edit->eval cycles per file

ERROR_PATTERNS = (
    re.compile(r"Traceback \(most recent call last\):", re.IGNORECASE),
    re.compile(r"\b(?:KeyError|TypeError|ValueError|AttributeError|NameError|IndexError|ImportError|ModuleNotFoundError|RuntimeError|AssertionError|ZeroDivisionError|FileNotFoundError|SyntaxError|OSError)\s*:"),
    re.compile(r"^(?:FAIL|ERROR):\s+test_\w+", re.MULTILINE),
    re.compile(r"\b(?:FAILED|ERROR)\b.*(?:\.py|::|test_)"),
    re.compile(r"\b(?:ReferenceError|RangeError|UnhandledPromiseRejection)\b"),
    re.compile(r"\b(?:panicked at|Segmentation fault|SIGSEGV|Bus error|fatal error:|error\[E\d+\])", re.IGNORECASE),
    re.compile(r"\b(?:exit(?:ed)? with code|returncode)\s+[1-9]\d*\b", re.IGNORECASE),
)

_HTTP_GET_RECEIVERS = frozenset({
    "requests", "httpx", "session", "client", "http", "axios", "app", "router", "api", "aiohttp",
})

MASKING_PATTERNS = (
    (re.compile(r"\bexcept\s*(?:Exception|BaseException)?\s*(?:as\s+\w+\s*)?:"), "adding a broad `except` block"),
    (re.compile(r"\btry\s*:"), "wrapping code in a new `try:` block"),
    (re.compile(r"\bif\s+[\w.]+\s+is\s+(?:not\s+)?None\b"), "adding a `None` guard"),
)

# Read-only / inspection segments (never count as verification or reproduction)
_NON_VERIFY_SEGMENTS = (
    "pwd", "ls", "dir", "cat", "type", "head", "tail", "echo", "rg", "grep", "find",
    "findstr", "which", "where", "whoami", "env", "set", "cd", "git status", "git diff",
    "git log", "git branch", "git show", "select-string", "get-content", "get-childitem",
)

# Non-test operational commands that must NEVER clear an unresolved incident on exit 0
_NON_CLEARING_PREFIXES = (
    "colab upload", "colab new", "colab sessions", "colab usage", "scp ", "rsync ",
    "git add", "git commit", "git push", "git pull", "git fetch", "git checkout",
    "pip install", "pip list", "npm install", "mkdir", "cp ", "copy ", "mv ", "move ",
)

# Commands that look like genuine test / verification / evaluation runs
_VERIFY_HINTS = (
    re.compile(r"\b(?:pytest|unittest|jest|vitest|ctest|mocha|rspec|nose2)\b", re.IGNORECASE),
    re.compile(r"\b(?:npm|pnpm|yarn|cargo|go|make|gradle|mvn)\s+test\b", re.IGNORECASE),
    re.compile(r"\b(?:test_\w+|\w+_test\.py|eval\w*\.py|verify\w*\.py|check\w*\.py)\b", re.IGNORECASE),
    re.compile(r"\bcolab\s+exec\b", re.IGNORECASE),
)

_PROJECT_MARKERS = (".git", "pyproject.toml", "package.json", "Cargo.toml", "go.mod", ".buildanything")


def _find_project_root(cwd: str | None) -> Path:
    cur = Path(cwd or os.getcwd()).resolve()
    if cur.is_file():
        cur = cur.parent
    for parent in (cur, *cur.parents):
        if any((parent / marker).exists() for marker in _PROJECT_MARKERS):
            return parent
    return cur


def _state_path(explicit: str | None, cwd: str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env_path = os.environ.get("BUILDANYTHING_ERROR_GUARD_STATE", "").strip()
    if env_path:
        return Path(env_path).expanduser().resolve()
    proj_root = _find_project_root(cwd)
    key = hashlib.sha256(str(proj_root).lower().encode("utf-8")).hexdigest()[:16]
    return Path.home() / ".buildanything" / "error_guard" / f"{key}.json"


@contextmanager
def _state_lock(state_path: Path, timeout_s: float = 5.0) -> Iterator[None]:
    """Cross-process exclusive advisory lock so concurrent hooks never lose updates."""
    lock_path = state_path.with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
    deadline = time.monotonic() + timeout_s
    acquired = False
    try:
        if os.name == "nt":
            import msvcrt

            while True:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    acquired = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out waiting for error_guard lock: {lock_path}")
                    time.sleep(0.01)
        else:
            import fcntl

            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out waiting for error_guard lock: {lock_path}")
                    time.sleep(0.01)
        yield
    finally:
        if acquired:
            try:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def _load_doc(path: Path, ttl_s: int = DEFAULT_TTL_SECONDS) -> dict[str, Any]:
    """Load the full guard document (incident + tuning tracker). Expires stale idle incidents only."""
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(doc, dict):
        return {}
    # Migrate legacy flat incident format seamlessly
    if "active" in doc and "incident" not in doc:
        doc = {"incident": doc, "tuning": {}}
    inc = doc.get("incident")
    if isinstance(inc, dict) and inc.get("active"):
        updated = float(inc.get("updated_at") or inc.get("opened_at") or 0)
        # Never expire while an edit is awaiting a long-running remote/local verification!
        if not inc.get("edit_pending_verify") and ttl_s > 0 and updated > 0 and (time.time() - updated) > ttl_s:
            doc["incident"] = None
    else:
        doc["incident"] = None
    doc.setdefault("tuning", {})
    return doc


def _save_doc(path: Path, doc: dict[str, Any]) -> None:
    if not doc.get("incident") and not doc.get("tuning"):
        _clear_state(path)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        tmp.write_text(json.dumps(doc, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _clear_state(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _read_stdin_json() -> dict[str, Any]:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    try:
        raw = sys.stdin.read()
    except OSError:
        return {}
    raw = raw.strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {"text": raw}


def detect_error_text(text: str) -> str | None:
    if not text or len(text) < 8:
        return None
    for pat in ERROR_PATTERNS:
        m = pat.search(text)
        if m:
            line_start = text.rfind("\n", 0, m.start()) + 1
            line_end = text.find("\n", m.end())
            if line_end == -1:
                line_end = len(text)
            return text[line_start:line_end].strip()[:240]
    return None


def _count_dict_gets(text: str) -> int:
    count = 0
    for m in re.finditer(r"(\w+)?\s*\.\s*get\s*\(", text or ""):
        receiver = (m.group(1) or "").lower()
        if receiver not in _HTTP_GET_RECEIVERS:
            count += 1
    return count


def _detect_masking_pair(old_text: str, new_text: str) -> str | None:
    if not new_text:
        return None
    if _count_dict_gets(new_text) > _count_dict_gets(old_text or ""):
        return "adding a `.get(...)` fallback"
    for pat, label in MASKING_PATTERNS:
        if len(pat.findall(new_text)) > len(pat.findall(old_text or "")):
            return label
    return None


def _normalize_command(command: str) -> str:
    return " ".join(command.strip().lower().split())


def _split_effective_segments(command: str) -> list[str]:
    """Split compound shell commands on &&, ||, ;, | and strip leading cd / env / VAR= prefixes."""
    parts = re.split(r"\s*(?:&&|\|\||;|\|)\s*", command.strip())
    effective: list[str] = []
    for raw in parts:
        seg = " ".join(raw.strip().split())
        if not seg:
            continue
        low = seg.lower()
        # Strip pure `cd ...` segments
        if low == "cd" or low.startswith("cd "):
            continue
        # Strip leading `env` and `VAR=val` assignments
        tokens = seg.split()
        idx = 0
        while idx < len(tokens):
            tok = tokens[idx]
            if tok.lower() == "env" or re.match(r"^[A-Za-z_]\w*=\S*$", tok):
                idx += 1
            else:
                break
        rem = " ".join(tokens[idx:]).strip()
        if rem:
            effective.append(rem)
    return effective


def _resolve_file_path(file_path: str, cwd: str | None) -> str:
    if not file_path:
        return ""
    p = Path(file_path)
    if not p.is_absolute() and cwd:
        p = Path(cwd) / p
    return str(p.resolve())


def _is_non_verify_command(command: str) -> bool:
    if not command.strip():
        return False
    segs = _split_effective_segments(command)
    if not segs:
        return True
    for seg in segs:
        low = seg.lower()
        is_inspect = any(low == p or low.startswith(p + " ") for p in _NON_VERIFY_SEGMENTS)
        is_non_clear = any(low.startswith(p) for p in _NON_CLEARING_PREFIXES)
        if not (is_inspect or is_non_clear):
            return False
    return True


def _is_clearing_command(command: str, repro_command: str) -> bool:
    """Return True only when `command` matches the recorded repro command or is a genuine test/eval runner
    without error-swallowing fallbacks (`|| true`, `; true`, `--version`, `--help`)."""
    if not command.strip():
        return False
    # Reject shell fallbacks that can mask a failing test with exit 0
    if re.search(r"\|\|\s*(?:true|:|exit\s+0)\b|;\s*(?:true|exit\s+0)\b", command, re.IGNORECASE):
        return False
    if _is_non_verify_command(command):
        return False
    segs = _split_effective_segments(command)
    if not segs:
        return False
    # Reject trivial info flags like `pytest --version`, `python --help`
    for seg in segs:
        if re.search(r"(?:^|\s)(?:--version|-V|--help|-h)(?:\s|$)", seg):
            return False
    norm = _normalize_command(command)
    if repro_command and norm == _normalize_command(repro_command):
        return True
    for seg in segs:
        if any(pat.search(seg) for pat in _VERIFY_HINTS):
            return True
    return False


def _extract_edit_payload(payload: dict[str, Any], args: argparse.Namespace) -> tuple[str, list[tuple[str, str]], bool]:
    """Return (file_path, list_of_(old, new)_pairs, is_whole_file_write)."""
    ti = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    file_path = (
        args.file
        or ti.get("file_path")
        or ti.get("path")
        or ti.get("Path")
        or ti.get("TargetFile")
        or payload.get("file_path")
        or ""
    )
    # 1. Explicit CLI flags
    if args.old_text is not None or args.new_text is not None:
        return str(file_path).strip(), [(str(args.old_text or ""), str(args.new_text or ""))], False
    # 2. Batch edits array (`edits` / `Edits`)
    raw_edits = ti.get("edits") or ti.get("Edits")
    if isinstance(raw_edits, list) and raw_edits:
        pairs: list[tuple[str, str]] = []
        for item in raw_edits:
            if isinstance(item, dict):
                o = str(item.get("old_string") or item.get("Target") or item.get("TargetContent") or "")
                n = str(item.get("new_string") or item.get("Replacement") or item.get("ReplacementContent") or "")
                pairs.append((o, n))
        return str(file_path).strip(), pairs, False
    # 3. Single edit vs whole-file Write
    old_str = ti.get("old_string") or ti.get("Target") or ti.get("TargetContent")
    new_str = ti.get("new_string") or ti.get("Replacement") or ti.get("ReplacementContent")
    if old_str is not None or new_str is not None:
        return str(file_path).strip(), [(str(old_str or ""), str(new_str or ""))], False
    content = ti.get("content") or ti.get("Content")
    if content is not None:
        return str(file_path).strip(), [("", str(content))], True
    return str(file_path).strip(), [], False


def cmd_prompt(args: argparse.Namespace) -> int:
    payload = _read_stdin_json()
    cwd = args.cwd or payload.get("cwd")
    text = args.text or payload.get("prompt") or payload.get("user_prompt") or payload.get("text") or ""
    snippet = detect_error_text(str(text))
    if not snippet:
        return 0

    spath = _state_path(args.state, cwd)
    with _state_lock(spath):
        doc = _load_doc(spath)
        existing = doc.get("incident")
        now = time.time()
        if existing:
            existing["updated_at"] = now
            existing["last_error"] = snippet
            existing["prompt_count"] = int(existing.get("prompt_count", 1)) + 1
            doc["incident"] = existing
            _save_doc(spath, doc)
            print(
                "[BuildAnything Error Guard] Unresolved error incident is already active "
                f"(attempts={existing.get('attempts', 0)}, files={len(existing.get('files_touched', []))}). "
                "Follow Tier 2 (references/bringup.md): reproduce safely -> 2-3 competing hypotheses -> "
                "run `error_guard.py diagnose` before editing again."
            )
        else:
            doc["incident"] = {
                "active": True,
                "opened_at": now,
                "updated_at": now,
                "error": snippet,
                "last_error": snippet,
                "repro_command": "",
                "prompt_count": 1,
                "reproduced": False,
                "attempts": 0,
                "files_touched": [],
                "diagnosed": False,
                "edit_pending_verify": False,
                "root_cause": "",
                "hypotheses": "",
            }
            _save_doc(spath, doc)
            print(
                "[BuildAnything Error Guard] Pasted error detected. Apply 2-tier triage (references/bringup.md): "
                "check side effects -> reproduce first when safe -> Tier 1 (1-file verified mechanical fix, "
                "no .get()/try/None masking, run full test suite) OR Tier 2 (diagnose first; Attempt #2+ is blocked until diagnosed)."
            )
    return 0


def cmd_pre_edit(args: argparse.Namespace) -> int:
    payload = _read_stdin_json()
    cwd = args.cwd or payload.get("cwd")
    spath = _state_path(args.state, cwd)
    file_path, pairs, is_whole_write = _extract_edit_payload(payload, args)
    norm_file = _resolve_file_path(file_path, cwd)

    with _state_lock(spath):
        doc = _load_doc(spath)
        inc = doc.get("incident")
        tuning: dict[str, Any] = doc.get("tuning") or {}

        # A. Per-file no-progress tuning breaker (arms even with ZERO user prompts!)
        if norm_file and norm_file in tuning:
            tentry = tuning[norm_file]
            if int(tentry.get("non_improving", 0)) >= DEFAULT_TUNING_LIMIT and not tentry.get("unlocked"):
                print(
                    f"[BuildAnything Error Guard] BLOCKED (No-progress tuning breaker: {tentry['non_improving']} consecutive "
                    f"non-improving edit->eval cycles on {Path(norm_file).name}). "
                    "Stop hand-tweaking constants: run a local kinematic/unit check or parameterized batch sweep, then unlock with "
                    "`error_guard.py record-eval --file ... --sweep --metric ...` or `error_guard.py diagnose`.",
                    file=sys.stderr,
                )
                return 2

        if not inc:
            return 0

        files_touched: list[str] = list(inc.get("files_touched") or [])
        attempts = int(inc.get("attempts") or 0)
        diagnosed = bool(inc.get("diagnosed"))

        if not diagnosed:
            if args.strict and not inc.get("reproduced"):
                print(
                    "[BuildAnything Error Guard] BLOCKED: Reproduce the failing command first (or run "
                    "`error_guard.py diagnose` if it is remote/unsafe to reproduce locally).",
                    file=sys.stderr,
                )
                return 2

            if attempts >= 1:
                print(
                    f"[BuildAnything Error Guard] BLOCKED (Attempt #{attempts + 1} on unresolved error): "
                    "Tier 1 failed to resolve the error. Stop guessing and follow Tier 2 (references/bringup.md): "
                    "list 2-3 competing hypotheses, prove the root cause, and run "
                    "`python <skill>/scripts/error_guard.py diagnose --root-cause \"...\" --hypotheses \"...\"` to unlock.",
                    file=sys.stderr,
                )
                return 2

            if norm_file and files_touched and norm_file not in files_touched:
                print(
                    "[BuildAnything Error Guard] BLOCKED: Editing a second file during an undiagnosed error incident "
                    "exceeds Tier 1 (1-file mechanical fix). Complete Tier 2 diagnosis and run `error_guard.py diagnose` first.",
                    file=sys.stderr,
                )
                return 2

            # Anti-masking check (handles both batch edits[] and whole-file Write vs existing disk content)
            disk_text = ""
            if is_whole_write and norm_file and Path(norm_file).is_file():
                try:
                    disk_text = Path(norm_file).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    disk_text = ""
            for old_text, new_text in pairs:
                baseline = disk_text if is_whole_write else old_text
                mask_reason = _detect_masking_pair(baseline, new_text)
                if mask_reason:
                    print(
                        f"[BuildAnything Error Guard] BLOCKED: Tier 1 forbids {mask_reason} without proving the root cause. "
                        "Investigate producer/consumer (Tier 2) and run `error_guard.py diagnose` before applying a guard.",
                        file=sys.stderr,
                    )
                    return 2

        # If this is a snippet replacement and old_text isn't even present on disk, don't poison files_touched
        if not is_whole_write and norm_file and pairs and Path(norm_file).is_file():
            non_empty_olds = [o for o, _ in pairs if o]
            if non_empty_olds:
                try:
                    cur_disk = Path(norm_file).read_text(encoding="utf-8", errors="replace")
                    if all(o not in cur_disk for o in non_empty_olds):
                        return 0
                except OSError:
                    pass

        if norm_file and norm_file not in files_touched:
            files_touched.append(norm_file)
        inc["files_touched"] = files_touched
        inc["edit_pending_verify"] = True
        inc["updated_at"] = time.time()
        doc["incident"] = inc
        _save_doc(spath, doc)
    return 0


def cmd_post_run(args: argparse.Namespace) -> int:
    payload = _read_stdin_json()
    cwd = args.cwd or payload.get("cwd")
    spath = _state_path(args.state, cwd)

    ti = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    command = str(args.command or ti.get("command") or ti.get("CommandLine") or payload.get("command") or "").strip()
    if _is_non_verify_command(command):
        return 0

    # Determine exit code from explicit arg, JSON payload, or hook_event_name (Claude Code PostToolUse / PostToolUseFailure)
    hook_event = str(args.hook_event or payload.get("hook_event_name") or "").strip()
    exit_code = args.exit_code
    if exit_code is None:
        tr = payload.get("tool_response") if isinstance(payload.get("tool_response"), dict) else {}
        for key in ("exit_code", "exitCode", "returncode"):
            if key in tr and tr[key] is not None:
                exit_code = int(tr[key])
                break
            if key in payload and payload[key] is not None:
                exit_code = int(payload[key])
                break
    if exit_code is None:
        if hook_event == "PostToolUseFailure":
            if payload.get("is_interrupt"):
                return 0
            exit_code = 1
        elif hook_event == "PostToolUse":
            exit_code = 0
        else:
            return 0

    with _state_lock(spath):
        doc = _load_doc(spath)
        inc = doc.get("incident")
        if not inc:
            return 0

        now = time.time()
        if exit_code != 0:
            inc["reproduced"] = True
            if command and not inc.get("repro_command"):
                inc["repro_command"] = command[:300]
            if inc.get("edit_pending_verify"):
                inc["attempts"] = int(inc.get("attempts") or 0) + 1
                inc["edit_pending_verify"] = False
                inc["diagnosed"] = False
            inc["updated_at"] = now
            doc["incident"] = inc
            _save_doc(spath, doc)
        else:
            # Clear ONLY if an edit was made AND the passing command is the repro command or a real test/eval runner
            if (inc.get("edit_pending_verify") or inc.get("files_touched")) and _is_clearing_command(command, str(inc.get("repro_command") or "")):
                doc["incident"] = None
                _save_doc(spath, doc)
    return 0


def cmd_record_eval(args: argparse.Namespace) -> int:
    """Record a simulation/control evaluation metric for a file to drive the no-progress tuning breaker."""
    spath = _state_path(args.state, args.cwd)
    norm_file = _resolve_file_path(args.file, args.cwd)
    higher = not args.lower_is_better

    with _state_lock(spath):
        doc = _load_doc(spath)
        tuning: dict[str, Any] = doc.get("tuning") or {}
        entry = tuning.get(norm_file) or {
            "runs": 0,
            "non_improving": 0,
            "best_metric": None,
            "last_metric": None,
            "unlocked": False,
        }
        entry["runs"] = int(entry.get("runs", 0)) + 1
        entry["last_metric"] = args.metric
        best = entry.get("best_metric")
        improved = (
            best is None
            or (args.metric > best if higher else args.metric < best)
        )
        if args.verdict == "pass":
            # Target threshold met: clear tuning counter for this file
            tuning.pop(norm_file, None)
            doc["tuning"] = tuning
            _save_doc(spath, doc)
            print(json.dumps({"ok": True, "file": norm_file, "cleared": True, "metric": args.metric}))
            return 0

        if args.sweep:
            entry["non_improving"] = 0
            entry["unlocked"] = True
            if improved:
                entry["best_metric"] = args.metric
        elif improved:
            entry["best_metric"] = args.metric
            entry["non_improving"] = 0
            entry["unlocked"] = False
        else:
            entry["non_improving"] = int(entry.get("non_improving", 0)) + 1
            entry["unlocked"] = False

        entry["updated_at"] = time.time()
        tuning[norm_file] = entry
        doc["tuning"] = tuning
        _save_doc(spath, doc)
        print(json.dumps({
            "ok": True,
            "file": norm_file,
            "metric": args.metric,
            "best_metric": entry["best_metric"],
            "non_improving": entry["non_improving"],
            "blocked": entry["non_improving"] >= DEFAULT_TUNING_LIMIT and not entry["unlocked"],
        }))
    return 0


def cmd_diagnose(args: argparse.Namespace) -> int:
    spath = _state_path(args.state, args.cwd)
    if len(args.root_cause.strip()) < 10 or len(args.hypotheses.strip()) < 10:
        print("Provide concrete --root-cause and --hypotheses (>= 10 chars each).", file=sys.stderr)
        return 2

    with _state_lock(spath):
        doc = _load_doc(spath)
        inc = doc.get("incident")
        tuning: dict[str, Any] = doc.get("tuning") or {}
        locked_files = [f for f, t in tuning.items() if int(t.get("non_improving", 0)) >= DEFAULT_TUNING_LIMIT and not t.get("unlocked")]
        if not inc and not locked_files:
            print("No active error incident or locked tuning file to diagnose.", file=sys.stderr)
            return 2

        now = time.time()
        if inc:
            inc["diagnosed"] = True
            inc["root_cause"] = args.root_cause.strip()[:500]
            inc["hypotheses"] = args.hypotheses.strip()[:500]
            inc["updated_at"] = now
            doc["incident"] = inc
        for f in locked_files:
            tuning[f]["unlocked"] = True
            tuning[f]["non_improving"] = 0
            tuning[f]["updated_at"] = now
        doc["tuning"] = tuning
        _save_doc(spath, doc)
        print(json.dumps({"ok": True, "unlocked": True, "attempts": inc.get("attempts", 0) if inc else 0, "unlocked_tuning": len(locked_files)}))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    spath = _state_path(args.state, args.cwd)
    with _state_lock(spath):
        doc = _load_doc(spath)
    print(json.dumps({"active": bool(doc.get("incident")), "state_file": str(spath), "incident": doc.get("incident"), "tuning": doc.get("tuning") or {}}, indent=2))
    return 0


def cmd_clear(args: argparse.Namespace) -> int:
    spath = _state_path(args.state, args.cwd)
    with _state_lock(spath):
        _clear_state(spath)
    print(json.dumps({"ok": True, "cleared": str(spath)}))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="BuildAnything 2-tier pasted-error & tuning mechanical guard.")
    p.add_argument("--state", help="Override path to incident state JSON file.")
    p.add_argument("--cwd", help="Workspace directory used to scope the incident state (resolved to project root).")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("prompt", help="UserPromptSubmit hook: detect pasted errors.")
    sp.add_argument("--text", help="Prompt text (otherwise read from stdin JSON).")

    se = sub.add_parser("pre-edit", help="PreToolUse hook: enforce Tier-1 limits, Attempt #2+ & tuning breaker.")
    se.add_argument("--file", help="Target file path being edited.")
    se.add_argument("--old-text", dest="old_text", help="Previous snippet being replaced.")
    se.add_argument("--new-text", dest="new_text", help="New snippet being written.")
    se.add_argument("--strict", action="store_true", help="Also block Attempt #1 until a failing command run is observed.")

    sr = sub.add_parser("post-run", help="PostToolUse / PostToolUseFailure hook: record reproduction or clear on verified pass.")
    sr.add_argument("--exit-code", type=int, help="Command exit code (otherwise read from stdin JSON / hook event).")
    sr.add_argument("--command", help="Command string that ran.")
    sr.add_argument("--hook-event", choices=["PostToolUse", "PostToolUseFailure"], help="Host hook event name.")

    sv = sub.add_parser("record-eval", help="Record an evaluation metric/verdict for a file to enforce the 3-cycle no-progress tuning breaker.")
    sv.add_argument("--file", required=True, help="Controller/code file evaluated.")
    sv.add_argument("--metric", type=float, required=True, help="Numeric evaluation score.")
    sv.add_argument("--lower-is-better", action="store_true", help="Treat lower metric values as better (default: higher is better).")
    sv.add_argument("--verdict", choices=["pass", "fail"], default="fail", help="Whether the evaluation met the target threshold.")
    sv.add_argument("--sweep", action="store_true", help="Mark this evaluation as a parameterized batch sweep (resets no-progress lock).")

    sd = sub.add_parser("diagnose", help="Record Tier-2 diagnosis (hypotheses + root cause) to unlock edits.")
    sd.add_argument("--root-cause", required=True, help="Proven root cause (or unproven boundary for remote errors).")
    sd.add_argument("--hypotheses", required=True, help="Competing hypotheses considered and ruled out.")

    sub.add_parser("status", help="Show active incident and tuning state.")
    sub.add_parser("clear", help="Clear active incident and tuning state.")

    args = p.parse_args(argv)
    handlers = {
        "prompt": cmd_prompt,
        "pre-edit": cmd_pre_edit,
        "post-run": cmd_post_run,
        "record-eval": cmd_record_eval,
        "diagnose": cmd_diagnose,
        "status": cmd_status,
        "clear": cmd_clear,
    }
    return handlers[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
