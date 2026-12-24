#!/usr/bin/env python3
"""Optional mechanical hook for BuildAnything's 2-tier pasted-error triage.

Enforces the Attempt #2+ circuit-breaker, multi-file escalation, and symptom-masking
guard on disk so agents cannot silently spiral into destructive rewrites after a user
pastes a traceback or failing test output.

Works with Claude Code / Antigravity JSON hook stdin OR direct CLI flags:
  - `python error_guard.py prompt`     (UserPromptSubmit: detects pasted errors, opens incident)
  - `python error_guard.py pre-edit`   (PreToolUse Edit/Write: blocks Tier-2 triggers with exit 2)
  - `python error_guard.py post-run`   (PostToolUse Bash/Run: records reproduction or clears on pass)
  - `python error_guard.py diagnose --root-cause "..." --hypotheses "..."` (unlocks Tier-2 edits)
  - `python error_guard.py status` / `clear`
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

DEFAULT_TTL_SECONDS = 30 * 60  # 30 minutes auto-expiry so stale incidents never wedge normal work

# High-signal traceback / error patterns that indicate a pasted failure
ERROR_PATTERNS = (
    re.compile(r"Traceback \(most recent call last\):", re.IGNORECASE),
    re.compile(r"\b(?:KeyError|TypeError|ValueError|AttributeError|NameError|IndexError|ImportError|ModuleNotFoundError|RuntimeError|AssertionError|ZeroDivisionError|FileNotFoundError|SyntaxError|OSError)\s*:"),
    re.compile(r"^(?:FAIL|ERROR):\s+test_\w+", re.MULTILINE),
    re.compile(r"\b(?:FAILED|ERROR)\b.*(?:\.py|::|test_)"),
    re.compile(r"\b(?:ReferenceError|RangeError|UnhandledPromiseRejection)\b"),
    re.compile(r"\b(?:panicked at|Segmentation fault|SIGSEGV|Bus error|fatal error:|error\[E\d+\])", re.IGNORECASE),
    re.compile(r"\b(?:exit(?:ed)? with code|returncode)\s+[1-9]\d*\b", re.IGNORECASE),
)

# Receivers whose `.get(...)` is an HTTP/router call, not a dict fallback
_HTTP_GET_RECEIVERS = frozenset({
    "requests", "httpx", "session", "client", "http", "axios", "app", "router", "api", "aiohttp",
})

# Symptom-masking patterns that are disallowed in Tier-1 quick fixes without Tier-2 diagnosis
MASKING_PATTERNS = (
    (re.compile(r"\bexcept\s*(?:Exception|BaseException)?\s*(?:as\s+\w+\s*)?:"), "adding a broad `except` block"),
    (re.compile(r"\btry\s*:"), "wrapping code in a new `try:` block"),
    (re.compile(r"\bif\s+[\w.]+\s+is\s+(?:not\s+)?None\b"), "adding a `None` guard"),
)

# Read-only / shell-inspection commands that must neither count as reproduction nor clear an incident
_NON_VERIFY_PREFIXES = (
    "pwd", "ls", "dir", "cat", "type", "head", "tail", "echo", "rg", "grep", "find",
    "findstr", "which", "where", "whoami", "env", "set", "cd", "git status", "git diff",
    "git log", "git branch", "git show", "select-string", "get-content", "get-childitem",
)


def _state_path(explicit: str | None, cwd: str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env_path = os.environ.get("BUILDANYTHING_ERROR_GUARD_STATE", "").strip()
    if env_path:
        return Path(env_path).expanduser().resolve()
    base_dir = Path(cwd or os.getcwd()).resolve()
    key = hashlib.sha256(str(base_dir).lower().encode("utf-8")).hexdigest()[:16]
    return Path.home() / ".buildanything" / "error_guard" / f"{key}.json"


def _load_state(path: Path, ttl_s: int = DEFAULT_TTL_SECONDS) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or not data.get("active"):
        return None
    updated = float(data.get("updated_at") or data.get("opened_at") or 0)
    if ttl_s > 0 and updated > 0 and (time.time() - updated) > ttl_s:
        return None
    return data


def _save_state(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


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
    """Return the first matched error snippet if text looks like a pasted error/traceback, else None."""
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


def _detect_masking(old_text: str, new_text: str) -> str | None:
    """Return reason if new_text introduces a symptom-masking construct not already present in old_text."""
    if not new_text:
        return None
    if _count_dict_gets(new_text) > _count_dict_gets(old_text or ""):
        return "adding a `.get(...)` fallback"
    for pat, label in MASKING_PATTERNS:
        if len(pat.findall(new_text)) > len(pat.findall(old_text or "")):
            return label
    return None


def _is_non_verify_command(command: str) -> bool:
    cmd = " ".join(command.strip().lower().split())
    if not cmd:
        return False
    for prefix in _NON_VERIFY_PREFIXES:
        if cmd == prefix or cmd.startswith(prefix + " "):
            return True
    return False


def _extract_edit_payload(payload: dict[str, Any], args: argparse.Namespace) -> tuple[str, str, str]:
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
    old_text = (
        args.old_text
        if args.old_text is not None
        else (ti.get("old_string") or ti.get("Target") or ti.get("TargetContent") or "")
    )
    new_text = (
        args.new_text
        if args.new_text is not None
        else (ti.get("new_string") or ti.get("Replacement") or ti.get("ReplacementContent") or ti.get("content") or ti.get("Content") or "")
    )
    return str(file_path).strip(), str(old_text), str(new_text)


def cmd_prompt(args: argparse.Namespace) -> int:
    payload = _read_stdin_json()
    cwd = args.cwd or payload.get("cwd")
    text = args.text or payload.get("prompt") or payload.get("user_prompt") or payload.get("text") or ""
    snippet = detect_error_text(str(text))
    if not snippet:
        return 0

    spath = _state_path(args.state, cwd)
    existing = _load_state(spath)
    now = time.time()
    if existing:
        existing["updated_at"] = now
        existing["last_error"] = snippet
        existing["prompt_count"] = int(existing.get("prompt_count", 1)) + 1
        _save_state(spath, existing)
        print(
            "[BuildAnything Error Guard] Unresolved error incident is already active "
            f"(attempts={existing.get('attempts', 0)}, files={len(existing.get('files_touched', []))}). "
            "Follow Tier 2 (references/bringup.md): reproduce safely -> 2-3 competing hypotheses -> "
            "run `error_guard.py diagnose` before editing again."
        )
    else:
        state = {
            "active": True,
            "opened_at": now,
            "updated_at": now,
            "error": snippet,
            "last_error": snippet,
            "prompt_count": 1,
            "reproduced": False,
            "attempts": 0,
            "files_touched": [],
            "diagnosed": False,
            "root_cause": "",
            "hypotheses": "",
        }
        _save_state(spath, state)
        print(
            "[BuildAnything Error Guard] Pasted error detected. Apply 2-tier triage (references/bringup.md): "
            "check side effects -> reproduce first when safe -> Tier 1 (1-file verified mechanical fix, "
            "no .get()/try masking, run full test suite) OR Tier 2 (diagnose first; Attempt #2+ is blocked until diagnosed)."
        )
    return 0


def cmd_pre_edit(args: argparse.Namespace) -> int:
    payload = _read_stdin_json()
    cwd = args.cwd or payload.get("cwd")
    spath = _state_path(args.state, cwd)
    state = _load_state(spath)
    if not state:
        return 0

    file_path, old_text, new_text = _extract_edit_payload(payload, args)
    norm_file = str(Path(file_path).resolve()) if file_path else ""
    files_touched: list[str] = list(state.get("files_touched") or [])
    attempts = int(state.get("attempts") or 0)
    diagnosed = bool(state.get("diagnosed"))

    if not diagnosed:
        # 1. Strict mode: block even Attempt #1 until reproduction has been observed
        if args.strict and not state.get("reproduced"):
            print(
                "[BuildAnything Error Guard] BLOCKED: Reproduce the failing command first (or run "
                "`error_guard.py diagnose` if it is remote/unsafe to reproduce locally).",
                file=sys.stderr,
            )
            return 2

        # 2. Attempt #2+ circuit-breaker (after a post-edit run failed, or repeated edits to unresolved incident)
        if attempts >= 1:
            print(
                f"[BuildAnything Error Guard] BLOCKED (Attempt #{attempts + 1} on unresolved error): "
                "Tier 1 failed to resolve the error. Stop guessing and follow Tier 2 (references/bringup.md): "
                "list 2-3 competing hypotheses, prove the root cause, and run "
                "`python <skill>/scripts/error_guard.py diagnose --root-cause \"...\" --hypotheses \"...\"` to unlock.",
                file=sys.stderr,
            )
            return 2

        # 3. Multi-file escalation
        if norm_file and files_touched and norm_file not in files_touched:
            print(
                "[BuildAnything Error Guard] BLOCKED: Editing a second file during an undiagnosed error incident "
                "exceeds Tier 1 (1-file mechanical fix). Complete Tier 2 diagnosis and run `error_guard.py diagnose` first.",
                file=sys.stderr,
            )
            return 2

        # 4. Anti-masking guard (.get() / broad except / new try:)
        mask_reason = _detect_masking(old_text, new_text)
        if mask_reason:
            print(
                f"[BuildAnything Error Guard] BLOCKED: Tier 1 forbids {mask_reason} without proving the root cause. "
                "Investigate producer/consumer (Tier 2) and run `error_guard.py diagnose` before applying a guard.",
                file=sys.stderr,
            )
            return 2

    # If old_text was supplied and the file exists, don't record a touched file when old_text isn't even present
    if norm_file and old_text and Path(norm_file).is_file():
        try:
            if old_text not in Path(norm_file).read_text(encoding="utf-8", errors="replace"):
                return 0
        except OSError:
            pass

    if norm_file and norm_file not in files_touched:
        files_touched.append(norm_file)
    state["files_touched"] = files_touched
    state["edit_pending_verify"] = True
    state["updated_at"] = time.time()
    _save_state(spath, state)
    return 0


def cmd_post_run(args: argparse.Namespace) -> int:
    payload = _read_stdin_json()
    cwd = args.cwd or payload.get("cwd")
    spath = _state_path(args.state, cwd)
    state = _load_state(spath)
    if not state:
        return 0

    ti = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    command = str(args.command or ti.get("command") or ti.get("CommandLine") or payload.get("command") or "").strip()
    if _is_non_verify_command(command):
        return 0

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
        return 0

    now = time.time()
    if exit_code != 0:
        state["reproduced"] = True
        if state.get("edit_pending_verify"):
            state["attempts"] = int(state.get("attempts") or 0) + 1
            state["edit_pending_verify"] = False
            # A failed edit after Tier-2 diagnosis re-arms the circuit-breaker for the next round
            state["diagnosed"] = False
        state["updated_at"] = now
        _save_state(spath, state)
    else:
        if state.get("edit_pending_verify") or state.get("files_touched"):
            _clear_state(spath)
    return 0


def cmd_diagnose(args: argparse.Namespace) -> int:
    spath = _state_path(args.state, args.cwd)
    state = _load_state(spath)
    if not state:
        print(json.dumps({"ok": True, "note": "No active error incident."}))
        return 0
    if len(args.root_cause.strip()) < 10 or len(args.hypotheses.strip()) < 10:
        print("Provide concrete --root-cause and --hypotheses (>= 10 chars each).", file=sys.stderr)
        return 2
    state["diagnosed"] = True
    state["root_cause"] = args.root_cause.strip()[:500]
    state["hypotheses"] = args.hypotheses.strip()[:500]
    state["updated_at"] = time.time()
    _save_state(spath, state)
    print(json.dumps({"ok": True, "unlocked": True, "attempts": state.get("attempts", 0)}))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    spath = _state_path(args.state, args.cwd)
    state = _load_state(spath)
    print(json.dumps({"active": bool(state), "state_file": str(spath), "incident": state}, indent=2))
    return 0


def cmd_clear(args: argparse.Namespace) -> int:
    spath = _state_path(args.state, args.cwd)
    _clear_state(spath)
    print(json.dumps({"ok": True, "cleared": str(spath)}))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="BuildAnything 2-tier pasted-error mechanical guard.")
    p.add_argument("--state", help="Override path to incident state JSON file.")
    p.add_argument("--cwd", help="Workspace directory used to scope the incident state.")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("prompt", help="UserPromptSubmit hook: detect pasted errors.")
    sp.add_argument("--text", help="Prompt text (otherwise read from stdin JSON).")

    se = sub.add_parser("pre-edit", help="PreToolUse hook: enforce Tier-1 limits & Attempt #2+ circuit-breaker.")
    se.add_argument("--file", help="Target file path being edited.")
    se.add_argument("--old-text", dest="old_text", help="Previous snippet being replaced.")
    se.add_argument("--new-text", dest="new_text", help="New snippet being written.")
    se.add_argument("--strict", action="store_true", help="Also block Attempt #1 until a failing command run is observed.")

    sr = sub.add_parser("post-run", help="PostToolUse hook: record reproduction or clear incident on verified pass.")
    sr.add_argument("--exit-code", type=int, help="Command exit code (otherwise read from stdin JSON).")
    sr.add_argument("--command", help="Command string that ran (inspection commands like pwd/rg are ignored).")

    sd = sub.add_parser("diagnose", help="Record Tier-2 diagnosis (hypotheses + root cause) to unlock edits.")
    sd.add_argument("--root-cause", required=True, help="Proven root cause (or unproven boundary for remote errors).")
    sd.add_argument("--hypotheses", required=True, help="Competing hypotheses considered and ruled out.")

    sub.add_parser("status", help="Show active incident state.")
    sub.add_parser("clear", help="Clear active incident state.")

    args = p.parse_args(argv)
    handlers = {
        "prompt": cmd_prompt,
        "pre-edit": cmd_pre_edit,
        "post-run": cmd_post_run,
        "diagnose": cmd_diagnose,
        "status": cmd_status,
        "clear": cmd_clear,
    }
    return handlers[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
