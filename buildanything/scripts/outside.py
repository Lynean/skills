"""Asks experts from other companies at fixed points of a build, and checks that every case they raised has a passing test.

Owns: copying only the named files into an empty folder, running the tester (Gemini through Antigravity's `agy`) or the
nitpicker (Terra through Codex) there read-only, and writing their answer to a file. Enforces: nothing else from the
computer is sent; each expert works in a session of its own, which is deleted once its answer is saved (kept when it
failed, so the failure can be looked into); a missing tool is reported as "Not checked", never as a clean result; `covered` fails while a case has
neither a passing test with its id nor a written reason. Non-goals: judging whether an expert is right (the request
decides, and the builder settles each point) or getting permission to send files out (ask the person first).

    python outside.py cases   --request REQUEST.md [--out CASES.md]
    python outside.py nitpick --request REQUEST.md --files PLAN.md [--out NITPICK.md]
    python outside.py review  --request REQUEST.md --files page.html more.py ... [--out REVIEW.md]
    python outside.py covered --cases CASES.md [--plan PLAN.md] --tests test_a.py ... -- <test command, verbose>

Choose other models with BUILDANYTHING_TESTER / BUILDANYTHING_NITPICKER, for example "agy:gemini-4-hydrogen-high",
"codex:gpt-6.1-terra", or "claude:sonnet". BUILDANYTHING_KEEP_SESSIONS=1 keeps the experts' sessions. Exit codes: 0 done, 1 not covered or the expert failed, 2 not checked (tool missing).
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

FALLBACK_MODELS = {
    "tester": "agy:gemini-4-hydrogen-high",
    "nitpicker": "codex:gpt-6.1-terra",
    "reviewer": "codex:gpt-6.1-sol",
    "panel": ["codex:gpt-6.1-sol", "claude:opus"],
    "builder_cheap": {"agy": "flash", "claude": "haiku", "codex": "gpt-6-luna"},
}
SKILL_MODELS_PATH = Path(__file__).resolve().parents[1] / "models.json"
USER_MODELS_PATH = Path.home() / ".buildanything" / "models.json"


class ConfigError(ValueError):
    pass


def _validate_models_patch(raw: object, source: Path) -> dict:
    if not isinstance(raw, dict):
        raise ConfigError(f"{source}: expected a JSON object.")
    allowed = set(FALLBACK_MODELS)
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise ConfigError(f"{source}: unknown key(s): {', '.join(unknown)}.")
    out: dict = {}
    for key in ("tester", "nitpicker", "reviewer"):
        if key in raw:
            val = raw[key]
            if not isinstance(val, str) or not val.strip():
                raise ConfigError(f"{source}: '{key}' must be a non-empty string.")
            out[key] = val.strip()
    if "panel" in raw:
        val = raw["panel"]
        if not isinstance(val, list) or not val or not all(isinstance(x, str) and x.strip() for x in val):
            raise ConfigError(f"{source}: 'panel' must be a non-empty list of strings.")
        out["panel"] = [x.strip() for x in val]
    if "builder_cheap" in raw:
        val = raw["builder_cheap"]
        if not isinstance(val, dict) or not val or not all(isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in val.items()):
            raise ConfigError(f"{source}: 'builder_cheap' must be a non-empty object mapping host -> model string.")
        out["builder_cheap"] = {k.strip(): v.strip() for k, v in val.items()}
    return out


def load_models(skill_path: Path | None = None, user_path: Path | None = None) -> dict:
    """Resolve model macros: fallback < skill models.json < ~/.buildanything/models.json < env vars."""
    cfg = {
        **FALLBACK_MODELS,
        "panel": list(FALLBACK_MODELS["panel"]),
        "builder_cheap": dict(FALLBACK_MODELS["builder_cheap"]),
    }
    for path in (skill_path or SKILL_MODELS_PATH, user_path or USER_MODELS_PATH):
        if path and path.is_file():
            try:
                parsed = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ConfigError(f"Failed to read {path}: {exc}") from exc
            patch = _validate_models_patch(parsed, path)
            if "builder_cheap" in patch:
                cfg["builder_cheap"] = {**cfg["builder_cheap"], **patch.pop("builder_cheap")}
            cfg.update(patch)
    for env_key, cfg_key in (
        ("BUILDANYTHING_TESTER", "tester"),
        ("BUILDANYTHING_NITPICKER", "nitpicker"),
        ("BUILDANYTHING_REVIEWER", "reviewer"),
    ):
        val = os.environ.get(env_key, "").strip()
        if val:
            cfg[cfg_key] = val
    # Backward compatibility: BUILDANYTHING_NITPICKER also overrides reviewer unless BUILDANYTHING_REVIEWER is set
    if os.environ.get("BUILDANYTHING_NITPICKER", "").strip() and not os.environ.get("BUILDANYTHING_REVIEWER", "").strip():
        cfg["reviewer"] = cfg["nitpicker"]
    env_panel = os.environ.get("BUILDANYTHING_PANEL", "").strip()
    if env_panel:
        items = [x.strip() for x in env_panel.split(",") if x.strip()]
        if items:
            cfg["panel"] = items
    return cfg


try:
    _INIT_MODELS = load_models()
except ConfigError:
    _INIT_MODELS = dict(FALLBACK_MODELS)
TESTER = _INIT_MODELS["tester"]
NITPICKER = _INIT_MODELS["nitpicker"]
REVIEWER = _INIT_MODELS["reviewer"]
DEFAULT_PANEL = list(_INIT_MODELS["panel"])

CASES = """You are an expert software tester. You make a living from finding the situations that the people who built
something never thought of. REQUEST.md asks for something that has not been built yet. You see only the request, so think
about the people using it, not about code.

Invent the situations most likely to break it: dates and time, numbers, units and rounding, things done in an unexpected
order, twice, or much later, changing or deleting something other things depend on, undoing, stopping at a bad moment,
damaged or odd input, the device itself, and two rules of the request that meet. Choose ones that are likely in a year of
real use and harmful, not exotic ones.

Give 25 at most, worst first, as a JSON array and nothing else: [{"title": short, "steps": exact steps with concrete
values, "expected": the exact result the request demands, worked out carefully, "request_point": where in the request,
"certain": true if the request settles the result, false if it leaves it open}]. Don't change any files."""

NITPICK = """You are an expert nitpicker: a senior engineer whose specialty is finding what a design leaves out, gets
wrong or says in two ways, before anyone builds it. REQUEST.md is what the person asked for; the other files describe the
design. There is no code yet. Read only; change nothing; look only in this folder.
1. Every sentence of the request: what in the design makes it true? Name what nothing makes true.
2. Follow whole stories through the design (a year of use, long breaks, corrections, deletions, undo, reopening, damaged
   data, the device itself): at each step, is it decided?
3. Rules that contradict the request or each other; words that can be read two ways; every worked number: check it.
4. Things that can be created but not corrected or deleted, or the reverse.
Report only what would make the result wrong, lose something or confuse the people using it; no style, no wishes beyond
the request. Merge points with one cause. Worst first, at most 25, as a numbered list: title; the concrete case where it
goes wrong; the fix. Don't invent problems: "No problems found" is an acceptable answer."""

REVIEW = """Review the work in this folder against its request. REQUEST.md holds the request; the other files are the
work. Read only: change nothing, run nothing, don't look outside this folder. Only the named files were copied into this
flat review folder (other repo files and subdirectories are intentionally omitted); judge the provided files themselves,
not missing sibling folders or whether they execute here.
Look for real faults: concrete steps with concrete values that give a wrong result, lose data, or leave out a point of
the request. Follow the code for each. Give for each: the exact steps, what happens, what the request says, and the file
and line. Rank by how much it would hurt the people using it. Leave out style and anything you could not trace in the
code. At most 15. "No faults found" is an acceptable answer."""

PANEL_PROPOSE = """You are one independent senior engineer on a blind design panel. REQUEST.md is what the person wants.
Read only; change nothing. Propose ONE coherent architecture skeleton (no full code):
1. Module/subsystem boundaries and exact data/interface contracts (types, units, formats).
2. Top 5 concrete failure modes or hidden edge cases in this domain and how your skeleton prevents them.
3. Key trade-offs and any open questions that must be settled before building.
Be concrete and falsifiable; skip generic filler. Do not name your model or vendor."""

PANEL_CRITIQUE = """You are one independent senior engineer on a blind adversarial review panel. REQUEST.md is the goal;
the other files in this flat folder are the current skeleton/plan or implementation (other repo files are intentionally
omitted). Read only; change nothing; run nothing.
Report ONLY concrete blocking faults or unaddressed failure modes (wrong math/units/contracts, data loss, race/desync,
missing requirement, physical/safety limit). For each: state the exact failing case/input, what breaks, and the fix.
Leave out style and speculation. At most 12, worst first. "No blocking faults found" is an acceptable answer."""

PANEL_REDTEAM = """You are one independent senior engineer on Round 2 of a blind design panel. REQUEST.md is the goal;
PEER_PROPOSAL.md is an anonymized architecture proposed by another engineer in Round 1. Read only; change nothing; run nothing.
Red-team PEER_PROPOSAL.md against REQUEST.md. Do NOT cheerlead or summarize it.
Report ONLY concrete blocking faults, broken assumptions, hidden edge cases, wrong math/units/contracts, or missing
requirements. For each: state the exact failing case/input, what breaks, and the concrete fix (or better alternative).
At most 10, worst first. "No blocking faults found" is an acceptable answer."""

PANEL_RESEARCH = """You are one independent senior researcher on a blind web-verification panel. REQUEST.md is the goal;
any attached files (e.g., ONLINE_RESEARCH.md, PLAN.md) hold current claims, papers, APIs, or part choices. Read only; change nothing; run nothing.
Perform targeted live web searches to verify external facts, papers, library/simulator APIs, datasheets, and SOTA alternatives:
1. Fact-check the key cited papers, benchmarks, API contracts, and hardware specs — report exact live URLs and whether each is Confirmed, Contradicted, Stale, or Not Found.
2. Identify any stronger, simpler, or better-proven alternatives from live documentation or papers (with exact URLs and concrete trade-offs).
3. Flag any unverified assumptions or missing citations.
Never fabricate URLs or cite from memory. Do not name your model or vendor."""

PANEL_WEB_NOTE = (
    "\n\nREQUIRED — External Verification (Live Web): "
    "Use your live web search/fetch tool to run 2-3 targeted lookups on the riskiest external claims, "
    "APIs, simulator/library behaviors, hardware datasheets, or cited papers in the files. "
    "End your response with a `## External Verification (Live Web)` section listing for each item: "
    "`Claim/Paper -> Exact Live URL -> Confirmed / Contradicted / Stale / Not Found` (with key numbers/quotes). "
    "Never fabricate URLs or cite from memory; if the task is 100% self-contained with zero external claims, "
    "write `No external claims required live web lookup.`"
)

# Default panel loaded from models.json (see load_models())


def ask(who, prompt, files, out, *, web: bool = False):
    tool, _, model = who.partition(":")
    if not shutil.which(tool):
        brief = Path(out).with_suffix(".brief.txt")
        brief.write_text(prompt, encoding="utf-8")
        print(f"Not checked: {tool} is not installed. Give a fresh agent of your own the brief in {brief} and only these files: "
              + ", ".join(str(f) for f in files), file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        staged = Path(tmp) / "__answer__.txt"
        used_names: set[str] = {"__answer__.txt"}
        for idx, f in enumerate(files):
            src = Path(f)
            if idx == 0:
                dst_name = "REQUEST.md"
            else:
                dst_name = src.name
                if dst_name in used_names:
                    parent_tag = re.sub(r"[^A-Za-z0-9_.-]+", "_", src.parent.name or str(idx))
                    dst_name = f"{parent_tag}__{src.name}"
                n_dup = 2
                while dst_name in used_names:
                    dst_name = f"{n_dup}__{src.name}"
                    n_dup += 1
            used_names.add(dst_name)
            shutil.copy2(src, Path(tmp) / dst_name)
        if tool == "codex":
            cmd = [tool, *(["--search"] if web else []), "exec", "--json", "-m", model, "-s", "read-only", "--skip-git-repo-check", "-C", tmp, "-o", str(staged), prompt]
        elif tool == "claude":
            tools_arg = "Read,Glob,Grep,WebSearch,WebFetch" if web else "Read,Glob,Grep"
            cmd = [tool, "-p", prompt, "--permission-mode", "plan", "--output-format", "json", "--tools", tools_arg]
            if web:
                cmd.extend(["--allowedTools", tools_arg])
            if model:
                cmd.extend(["--model", model])
            if os.environ.get("BUILDANYTHING_KEEP_SESSIONS") != "1":
                cmd.append("--no-session-persistence")
        else:
            cmd = [tool, "-p", prompt, "--model", model, "--mode", "plan", "--sandbox", "--add-dir", tmp, "--output-format", "json"]
        try:
            done = subprocess.run(cmd, cwd=tmp, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200)
        except subprocess.TimeoutExpired:
            print(f"The expert ({who}) did not answer within 20 minutes.", file=sys.stderr)
            return 1
        session = None
        if tool == "codex":
            found = re.search(r'"thread_id"\s*:\s*"([0-9a-fA-F-]{36})"', done.stdout)
            session = found and found.group(1)
        elif tool == "claude":
            try:
                said = json.loads(done.stdout[done.stdout.index("{"):])
                session = said.get("session_id")
                if done.returncode == 0 and not said.get("is_error"):
                    staged.write_text(said.get("result", ""), encoding="utf-8")
            except ValueError:
                pass
        else:
            try:
                said = json.loads(done.stdout[done.stdout.index("{"):])
                session = said.get("conversation_id")
                if done.returncode == 0 and said.get("status") == "SUCCESS":
                    staged.write_text(said.get("response", ""), encoding="utf-8")
            except ValueError:
                pass
        answer_text = staged.read_text(encoding="utf-8") if staged.exists() else ""
        if done.returncode or not answer_text.strip():
            print(f"The expert ({who}) failed" + (f"; its session {session} was kept" if session else "") + f": {(done.stderr or done.stdout)[-600:]}", file=sys.stderr)
            return 1
        Path(out).write_text(answer_text, encoding="utf-8")
    if tool != "claude":
        forget(tool, session)
    return 0


def forget(tool, session):
    """Deletes the expert's saved session once its answer is safely in a file."""
    if not session or os.environ.get("BUILDANYTHING_KEEP_SESSIONS") == "1":
        return
    cmd = [tool, "delete", "--force", session] if tool == "codex" else [tool, "conversations", "clean", "--yes", session]
    try:
        gone = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    except subprocess.TimeoutExpired:
        gone = None
    if gone is None or gone.returncode:
        print(f"Note: the expert's session {session} could not be deleted; delete it with: {' '.join(cmd)}", file=sys.stderr)


def cases(args):
    raw = Path(args.out).with_name(Path(args.out).name + ".raw.json")
    who = args.experts[0] if getattr(args, "experts", None) else TESTER
    code = ask(who, CASES, [args.request], raw)
    if code:
        return code
    text = raw.read_text(encoding="utf-8")
    try:
        found = json.loads(text[text.index("["):text.rindex("]") + 1])
    except ValueError:
        print(f"The tester's answer was not a list; it is in {raw}.", file=sys.stderr)
        return 1
    lines = ["# Situations from an expert tester", "",
             "Invented from the request alone; the tester can be wrong, and the request decides. Each case needs a test with its "
             "id in the test's name, or a line in the plan such as `C07 no test: reason`. \"certain: false\" means the request "
             "leaves the result open and the builder chooses.", ""]
    for i, c in enumerate(found, 1):
        lines += [f"## C{i:02} {c.get('title', '')}", f"- Steps: {c.get('steps', '')}", f"- Expected: {c.get('expected', '')}",
                  f"- Request point {c.get('request_point', '?')}, certain: {str(c.get('certain', '?')).lower()}", ""]
    Path(args.out).write_text("\n".join(lines), encoding="utf-8")
    raw.unlink()
    print(f"{len(found)} cases in {args.out}")
    return 0


def covered(args):
    ids = re.findall(r"^## (C\d\d)\b", Path(args.cases).read_text(encoding="utf-8"), re.M)
    plan = Path(args.plan).read_text(encoding="utf-8") if args.plan and Path(args.plan).exists() else ""
    tests = "\n".join(Path(t).read_text(encoding="utf-8", errors="replace") for t in args.tests)
    if not args.command:
        print("Give the test command after --, with an option that prints each test's name.", file=sys.stderr)
        return 2
    done = subprocess.run(args.command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    output = done.stdout + done.stderr
    has = lambda i, text: re.search(rf"(?<![A-Za-z0-9]){i}(?![0-9])", text)  # also finds test_C07_name
    reason = lambda i: re.search(rf"(?<![A-Za-z0-9]){i}(?![0-9])[^\n]*\bno test\s*:\s*\S", plan)
    missing = [i for i in ids if not reason(i) and not (has(i, tests) and has(i, output))]
    failing = done.returncode != 0
    if failing:
        print("The tests fail:\n" + output[-1500:])
    if missing:
        named = any(has(i, tests) for i in missing) and not any(has(i, output) for i in ids)
        print("Not covered: " + ", ".join(missing) + (". The test run doesn't print test names; use its verbose option." if named else ""))
    if not failing and not missing:
        print(f"Every case is covered ({len(ids)}), and the tests pass.")
    return 1 if failing or missing else 0


def panel(args):
    experts = args.experts or list(dict.fromkeys(DEFAULT_PANEL))
    rounds = int(getattr(args, "rounds", 1) or 1)
    web = bool(getattr(args, "web", True))
    req_mode = str(getattr(args, "mode", "auto") or "auto")
    mode = ("critique" if args.files else "propose") if req_mode == "auto" else req_mode
    if mode == "critique" and not args.files:
        print("--mode critique requires --files.", file=sys.stderr)
        return 1
    if mode == "research" and not web:
        print("--mode research requires live web search (cannot combine with --no-web).", file=sys.stderr)
        return 1
    if rounds == 2 and mode != "propose":
        print("--rounds 2 applies only to propose mode (omit --files).", file=sys.stderr)
        return 1
    if mode == "research":
        prompt = PANEL_RESEARCH
    else:
        prompt = (PANEL_CRITIQUE if mode == "critique" else PANEL_PROPOSE) + (PANEL_WEB_NOTE if web else "")
    redteam_prompt = PANEL_REDTEAM + (PANEL_WEB_NOTE if web else "")
    files = [args.request, *args.files]
    out_path = Path(args.out)

    def _run_one(idx_who):
        idx, who = idx_who
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            part = Path(td) / f"panel_{idx}.md"
            code = ask(who, prompt, files, part, web=web)
            text = part.read_text(encoding="utf-8", errors="replace").strip() if part.is_file() else ""
            return idx, who, code, text

    with ThreadPoolExecutor(max_workers=max(1, len(experts))) as pool:
        results = sorted(pool.map(_run_one, enumerate(experts, 1)), key=lambda r: r[0])

    lines = [
        f"# Blind Expert Panel ({mode}" + (", 2 rounds" if rounds == 2 else "") + ")",
        "",
        f"Panelists ran in parallel, blind to each other, on: {', '.join(Path(f).name for f in files)}.",
        "The Director (main session + human) synthesizes one coherent decision — never average incompatible designs.",
        "",
    ]
    if rounds == 2:
        lines.extend(["## Round 1: Blind Proposals", ""])
    ok_count = 0
    missing_count = 0
    ok_r1: list[tuple[int, str, str]] = []
    for idx, who, code, text in results:
        if code == 0:
            ok_count += 1
            status = "OK"
            body = text or "_(empty response)_"
            if text:
                ok_r1.append((idx, who, text))
        elif code == 2:
            missing_count += 1
            status = "NOT CHECKED (tool missing)"
            body = f"_Skipped: CLI tool for `{who}` is not installed on PATH._"
        else:
            status = f"FAILED (exit {code})"
            body = text or f"_Panelist `{who}` failed._"
        heading = f"### Panelist {idx}: `{who}` — {status}" if rounds == 2 else f"## Panelist {idx}: `{who}` — {status}"
        lines.extend([heading, "", body, ""])

    r2_ok = 0
    if rounds == 2:
        lines.extend(["## Round 2: Cross-Red-Team", ""])
        if len(ok_r1) < 2:
            lines.extend(["_Round 2 skipped: fewer than 2 Round-1 proposals succeeded._", ""])
        else:
            def _run_r2(pos: int):
                idx, who, _ = ok_r1[pos]
                peer_idx, peer_who, peer_text = ok_r1[(pos + 1) % len(ok_r1)]
                with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
                    peer_file = Path(td) / "PEER_PROPOSAL.md"
                    peer_file.write_text(peer_text + "\n", encoding="utf-8")
                    part = Path(td) / f"redteam_{idx}.md"
                    code = ask(who, redteam_prompt, [args.request, str(peer_file)], part, web=web)
                    text = part.read_text(encoding="utf-8", errors="replace").strip() if part.is_file() else ""
                    return idx, who, peer_idx, peer_who, code, text

            with ThreadPoolExecutor(max_workers=len(ok_r1)) as pool:
                r2_results = sorted(pool.map(_run_r2, range(len(ok_r1))), key=lambda r: r[0])
            for idx, who, peer_idx, peer_who, code, text in r2_results:
                if code == 0:
                    r2_ok += 1
                    status = "OK"
                    body = text or "_(empty response)_"
                elif code == 2:
                    status = "NOT CHECKED (tool missing)"
                    body = f"_Skipped: CLI tool for `{who}` is not installed on PATH._"
                else:
                    status = f"FAILED (exit {code})"
                    body = text or f"_Panelist `{who}` failed._"
                lines.extend([
                    f"### Panelist {idx} (`{who}`) red-teaming Panelist {peer_idx} (`{peer_who}`) — {status}",
                    "",
                    body,
                    "",
                ])

    out_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    if rounds == 2:
        print(f"Panel ({mode}, 2 rounds): R1 {ok_count}/{len(experts)}, R2 {r2_ok}/{len(ok_r1) if len(ok_r1) >= 2 else 0} answered in {out_path}")
        if len(ok_r1) >= 2 and r2_ok == 0:
            return 1
    else:
        print(f"Panel ({mode}): {ok_count}/{len(experts)} answered in {out_path}")
    if ok_count > 0:
        return 0
    return 2 if missing_count == len(experts) else 1


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=["cases", "nitpick", "review", "covered", "panel", "models"])
    p.add_argument("--request"); p.add_argument("--files", nargs="+", default=[]); p.add_argument("--out")
    p.add_argument("--cases"); p.add_argument("--plan"); p.add_argument("--tests", nargs="+", default=[])
    p.add_argument("--experts", nargs="+", default=[], help="Panelist specs for `panel` (default from models.json)")
    p.add_argument("--rounds", type=int, choices=[1, 2], default=1, help="Panel rounds: 1 (default) or 2 (propose -> blind cross-red-team for major architectural forks)")
    p.add_argument("--mode", choices=["auto", "propose", "critique", "research"], default="auto", help="Panel mode: auto (default: propose without --files, critique with --files), or explicit propose/critique/research")
    p.add_argument("--no-web", action="store_true", help="Disable live web search/fetch for `panel` experts (enabled by default for `panel`).")
    argv = sys.argv[1:]
    command = argv[argv.index("--") + 1:] if "--" in argv else []
    args = p.parse_args(argv[:argv.index("--")] if "--" in argv else argv)
    args.command = command
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        cfg = load_models()
    except ConfigError as exc:
        print(f"Model config error: {exc}", file=sys.stderr)
        return 1
    if args.what == "models":
        print(json.dumps(cfg, indent=2))
        return 0
    if args.what == "covered":
        if not args.cases or not args.tests:
            p.error("covered needs --cases and --tests")
        return covered(args)
    if not args.request or not Path(args.request).exists():
        p.error("give the request file with --request")
    missing = [f for f in args.files if not Path(f).is_file()]
    if missing:
        p.error("no such file: " + ", ".join(missing))
    if args.what == "cases":
        args.out = args.out or "CASES.md"
        return cases(args)
    if args.what == "panel":
        args.out = args.out or "PANEL.md"
        args.web = not args.no_web
        return panel(args)
    if not args.files:
        p.error(f"{args.what} needs --files")
    args.out = args.out or ("NITPICK.md" if args.what == "nitpick" else "REVIEW.md")
    prompt = NITPICK if args.what == "nitpick" else REVIEW
    who = (args.experts[0] if args.experts else (cfg["nitpicker"] if args.what == "nitpick" else cfg["reviewer"]))
    code = ask(who, prompt, [args.request, *args.files], args.out)
    if not code:
        print(f"Answer in {args.out}")
    return code


if __name__ == "__main__":
    sys.exit(main())
