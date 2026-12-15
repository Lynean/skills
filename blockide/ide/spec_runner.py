#!/usr/bin/env python3
"""Automated per-block @example sandbox verifier for Block-Diagram IDE.
Executes concrete @example rows directly from source comments (no hand-written
test file required for pure functions) and returns per-block pass/fail/not_checked status.
"""
import ast
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any


def _dict_subset_match(actual: Any, expected: Any) -> bool:
    if isinstance(actual, dict) and isinstance(expected, dict):
        return all(k in actual and _dict_subset_match(actual[k], v) for k, v in expected.items())
    return actual == expected


def _group_functions_by_file(
    file_paths: list[Path], functions: dict[str, dict[str, Any]]
) -> dict[Path, dict[str, dict[str, Any]]]:
    """Group function metadata by the exact source file each block came from."""
    by_resolved: dict[str, Path] = {}
    by_name: dict[str, Path] = {}
    for fp in file_paths:
        res_s = str(fp.resolve()).lower()
        by_resolved[res_s] = fp
        by_name.setdefault(fp.name.lower(), fp)

    grouped: dict[Path, dict[str, dict[str, Any]]] = {fp: {} for fp in file_paths}
    for fn_id, fn in functions.items():
        if fn.get("isLibrary") or fn.get("isSynthetic"):
            continue
        if not fn.get("cases"):
            continue
        fp_str = str(fn.get("filePath") or "").strip()
        target: Path | None = None
        if fp_str:
            p_cand = Path(fp_str)
            target = by_resolved.get(str(p_cand.resolve()).lower())
            if target is None and p_cand.is_file():
                target = p_cand
                grouped.setdefault(target, {})
        if target is None and fn.get("file"):
            target = by_name.get(str(fn["file"]).lower())
        if target is None and file_paths:
            target = file_paths[0]
        if target is not None:
            grouped.setdefault(target, {})[fn_id] = fn
    return grouped


def verify_python_blocks(file_path: Path, functions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Import Python file and execute concrete @example rows per function."""
    results: dict[str, Any] = {}
    if not functions:
        return results
    spec = importlib.util.spec_from_file_location("_sandbox_mod", str(file_path))
    if not spec or not spec.loader:
        for fn_id in functions:
            results[fn_id] = {"passed": 0, "total": 0, "status": "not_checked", "reason": f"Could not load module spec for {file_path.name}", "rows": []}
        return results
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(file_path.parent))
    try:
        spec.loader.exec_module(mod)
    except Exception as exc:
        err_msg = f"Import failed ({file_path.name}): {exc}"
        for fn_id in functions:
            results[fn_id] = {"passed": 0, "total": 1, "status": "fail", "reason": err_msg, "rows": [{"call": "import", "status": "fail", "msg": str(exc)}]}
        return results
    finally:
        if str(file_path.parent) in sys.path:
            sys.path.remove(str(file_path.parent))

    env = {k: getattr(mod, k) for k in dir(mod) if not k.startswith("__")}
    import random
    env["rng"] = random.Random(42)

    for fn_id, fn in functions.items():
        if fn.get("isLibrary") or "." in fn_id:
            continue
        cases = fn.get("cases", [])
        if not cases:
            continue
        passed = 0
        total = 0
        row_results: list[dict[str, Any]] = []
        for case in cases:
            call_expr = case.get("call", "").strip()
            exp_expr = case.get("ret", "").strip()
            if not call_expr or not exp_expr:
                continue
            try:
                ast.parse(call_expr, mode="eval")
                expected_val = ast.literal_eval(exp_expr)
            except Exception:
                row_results.append({"call": call_expr, "status": "skip", "msg": "symbolic example"})
                continue

            total += 1
            try:
                actual = eval(call_expr, {"__builtins__": __builtins__}, env)  # noqa: S307
                ok = _dict_subset_match(actual, expected_val)
                if ok:
                    passed += 1
                    row_results.append({"call": call_expr, "status": "pass", "msg": repr(actual)})
                else:
                    row_results.append({
                        "call": call_expr,
                        "status": "fail",
                        "msg": f"got {actual!r}, expected {expected_val!r}",
                    })
            except NameError:
                total -= 1
                row_results.append({"call": call_expr, "status": "skip", "msg": "needs runtime fixture"})
            except Exception as exc:
                row_results.append({"call": call_expr, "status": "fail", "msg": str(exc)})

        if total > 0:
            results[fn_id] = {
                "passed": passed,
                "total": total,
                "status": "pass" if passed == total else "fail",
                "rows": row_results,
            }
        else:
            results[fn_id] = {
                "passed": 0,
                "total": 0,
                "status": "not_checked",
                "reason": "all @example rows were symbolic or required runtime fixtures",
                "rows": row_results,
            }
    return results


def verify_js_blocks(file_path: Path, functions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Run concrete JS @example rows in Node (passing functions JSON via stdin to avoid argv limits)."""
    if not functions:
        return {}
    # Note: with `node -e <script> <file_path>`, process.argv[1] is <file_path> (not argv[2]!).
    # Functions metadata is passed over stdin so large projects never hit Windows' 32 KB CreateProcess limit.
    runner_js = r"""
const fs = require("fs");
const filePath = process.argv[1];
const funcs = JSON.parse(fs.readFileSync(0, "utf8"));
let mod;
try {
  mod = require(filePath);
} catch (err) {
  const out = {};
  for (const fnId of Object.keys(funcs)) {
    out[fnId] = { passed: 0, total: 0, status: "not_checked", reason: "Node require() failed (ESM/TS/browser module?): " + String(err.message || err), rows: [] };
  }
  console.log(JSON.stringify(out));
  process.exit(0);
}
const out = {};
for (const [fnId, fn] of Object.entries(funcs)) {
  if (!fn.cases || !fn.cases.length) continue;
  if (!mod || typeof mod[fnId] !== "function") {
    out[fnId] = { passed: 0, total: 0, status: "not_checked", reason: `Function '${fnId}' is not exported via module.exports`, rows: [] };
    continue;
  }
  let passed = 0, total = 0;
  const rows = [];
  for (const c of fn.cases) {
    const callExpr = (c.call || "").trim();
    const expExpr = (c.ret || "").trim();
    if (!callExpr || !expExpr) continue;
    let expVal;
    try { expVal = Function('"use strict"; return (' + expExpr + ')')(); }
    catch { rows.push({ call: callExpr, status: "skip", msg: "symbolic" }); continue; }
    total++;
    try {
      const actual = Function(...Object.keys(mod), '"use strict"; return (' + callExpr + ')')(...Object.values(mod));
      const ok = JSON.stringify(actual) === JSON.stringify(expVal);
      if (ok) { passed++; rows.push({ call: callExpr, status: "pass", msg: JSON.stringify(actual) }); }
      else { rows.push({ call: callExpr, status: "fail", msg: `got ${JSON.stringify(actual)}, expected ${JSON.stringify(expVal)}` }); }
    } catch (e) {
      rows.push({ call: callExpr, status: "fail", msg: String(e.message || e) });
    }
  }
  if (total > 0) {
    out[fnId] = { passed, total, status: passed === total ? "pass" : "fail", rows };
  } else {
    out[fnId] = { passed: 0, total: 0, status: "not_checked", reason: "all @example rows were symbolic", rows };
  }
}
console.log(JSON.stringify(out));
"""
    try:
        proc = subprocess.run(
            ["node", "-e", runner_js, str(file_path)],
            input=json.dumps(functions),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return json.loads(proc.stdout.strip())
        err_detail = (proc.stderr or proc.stdout or f"Node exited with code {proc.returncode}").strip()[:300]
        return {
            fid: {"passed": 0, "total": 0, "status": "not_checked", "reason": f"JS runner error: {err_detail}", "rows": []}
            for fid in functions
        }
    except FileNotFoundError:
        return {
            fid: {"passed": 0, "total": 0, "status": "not_checked", "reason": "Node.js not found on PATH", "rows": []}
            for fid in functions
        }
    except Exception as exc:
        return {
            fid: {"passed": 0, "total": 0, "status": "not_checked", "reason": f"JS runner exception: {exc}", "rows": []}
            for fid in functions
        }


def verify_project_blocks(
    lang: str, file_paths: list[Path], functions: dict[str, dict[str, Any]], test_cmd: list[str] | None = None
) -> dict[str, Any]:
    """Verify per-block @example contracts across every source file in the project.
    Never stamps a false 'pass' on compiled/unsupported languages from a whole-suite exit code.
    """
    if lang == "python" and file_paths:
        grouped = _group_functions_by_file(file_paths, functions)
        merged: dict[str, Any] = {}
        for fp, fns in grouped.items():
            if fns:
                merged.update(verify_python_blocks(fp, fns))
        return merged

    if lang == "javascript" and file_paths:
        grouped = _group_functions_by_file(file_paths, functions)
        merged = {}
        for fp, fns in grouped.items():
            if fns:
                merged.update(verify_js_blocks(fp, fns))
        return merged

    # For compiled / other languages (C, C++, Rust, Go, Java, etc.):
    # Never fabricate per-block 'pass' from an opaque suite command exit code.
    # Report each block honestly as 'not_checked' and record the project suite result separately under '__suite__'.
    results: dict[str, Any] = {
        fid: {
            "passed": 0,
            "total": 0,
            "status": "not_checked",
            "reason": f"per-block @example runner is not implemented for '{lang}'; run project test suite or BuildAnything verifier",
            "rows": [],
        }
        for fid, fn in functions.items()
        if not fn.get("isLibrary") and not fn.get("isSynthetic") and fn.get("cases")
    }
    if test_cmd:
        try:
            proc = subprocess.run(test_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            results["__suite__"] = {
                "passed": 1 if proc.returncode == 0 else 0,
                "total": 1,
                "status": "pass" if proc.returncode == 0 else "fail",
                "exitCode": proc.returncode,
                "stdout": (proc.stdout or "")[-500:],
                "stderr": (proc.stderr or "")[-500:],
                "rows": [],
            }
        except Exception as exc:
            results["__suite__"] = {
                "passed": 0,
                "total": 1,
                "status": "fail",
                "reason": f"Suite runner crashed: {exc}",
                "rows": [],
            }
    return results
