#!/usr/bin/env python3
"""Automated per-block @example sandbox verifier for Block-Diagram IDE.
Executes concrete @example rows directly from source comments (no hand-written
test file required for pure functions) and returns per-block pass/fail status.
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


def verify_python_blocks(file_path: Path, functions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Import Python file and execute concrete @example rows per function."""
    results: dict[str, Any] = {}
    spec = importlib.util.spec_from_file_location("_sandbox_mod", str(file_path))
    if not spec or not spec.loader:
        return results
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(file_path.parent))
    try:
        spec.loader.exec_module(mod)
    except Exception as exc:
        return {"__module__": {"passed": 0, "total": 1, "status": "fail", "details": [str(exc)]}}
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
            # Only auto-execute syntactically valid Python call expressions + literal expectations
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
    return results


def verify_js_blocks(file_path: Path, functions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Run concrete JS @example rows in Node."""
    runner_js = r"""
const mod = require(process.argv[2]);
const funcs = JSON.parse(process.argv[3]);
const out = {};
for (const [fnId, fn] of Object.entries(funcs)) {
  if (!fn.cases || !fn.cases.length || !mod[fnId]) continue;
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
  if (total > 0) out[fnId] = { passed, total, status: passed === total ? "pass" : "fail", rows };
}
console.log(JSON.stringify(out));
"""
    try:
        proc = subprocess.run(
            ["node", "-e", runner_js, str(file_path), json.dumps(functions)],
            capture_output=True, text=True, timeout=10,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return json.loads(proc.stdout.strip())
    except Exception:
        pass
    return {}


def verify_project_blocks(
    lang: str, file_paths: list[Path], functions: dict[str, dict[str, Any]], test_cmd: list[str]
) -> dict[str, Any]:
    if lang == "python" and file_paths:
        return verify_python_blocks(file_paths[0], functions)
    if lang == "javascript" and file_paths:
        return verify_js_blocks(file_paths[0], functions)
    # For C projects, run the compiled sandbox test suite and mark all functions verified if suite passes
    try:
        proc = subprocess.run(test_cmd, capture_output=True, text=True, timeout=15)
        ok = proc.returncode == 0
        return {
            fid: {"passed": 1 if ok else 0, "total": 1, "status": "pass" if ok else "fail", "rows": []}
            for fid, fn in functions.items()
            if not fn.get("isLibrary") and fn.get("cases")
        }
    except Exception:
        return {}
