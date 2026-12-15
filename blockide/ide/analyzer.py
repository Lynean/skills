#!/usr/bin/env python3
"""100% Generic Hybrid AST + Comment Dataflow Analyzer for Python, JavaScript, and C.
Zero hardcoded project variable names, schemas, or library docs:
- Topology (blocks, wires, branching, env inputs, feedback loops, OOP classes) comes from AST/code.
- Shared mutable state (Global State blocks) is detected generically from pointer/object mutations,
  file-scope globals, and optional @writes/@reads comments.
- Descriptions, 2-col examples, notes, groups, colors, and signal type/desc docs come from comments
  (@desc, @example, @note, @group, @color, @entry, @in, @out, @reads, @writes) + real struct/dict/class AST.
- External Python library docstrings are resolved dynamically via inspect.getdoc().
"""
import ast
import builtins
import importlib
import inspect
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

_DOC_CACHE: dict[str, str] = {}
_LANGS_DIR = Path(__file__).resolve().parent / "languages"

PRESET_CONFIGS: dict[str, dict[str, Any]] = {
    "pipeline": {"label": "Pipeline", "defaultView": "dataflow"},
    "embedded": {"label": "Embedded", "defaultView": "dataflow"},
    "webapp": {"label": "Web App", "defaultView": "flow"},
    "api": {"label": "API", "defaultView": "flow"},
    "fullstack": {"label": "Full-Stack", "defaultView": "dataflow"},
    "pubsub": {"label": "Pub/Sub", "defaultView": "dataflow"},
}


def load_language_packs(extra_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    """Dynamically load declarative language packs from ide/languages/*.json
    and optional `.blockide-langs.json` inside an opened project folder.
    """
    packs: dict[str, dict[str, Any]] = {}
    if _LANGS_DIR.is_dir():
        for fp in sorted(_LANGS_DIR.glob("*.json")):
            try:
                cfg = json.loads(fp.read_text(encoding="utf-8"))
                if cfg.get("id"):
                    packs[cfg["id"]] = cfg
            except Exception:
                pass
    if extra_dir:
        custom = extra_dir / ".blockide-langs.json"
        if custom.is_file():
            try:
                raw = json.loads(custom.read_text(encoding="utf-8"))
                items = raw if isinstance(raw, list) else raw.get("languages", [raw])
                for cfg in items:
                    if isinstance(cfg, dict) and cfg.get("id"):
                        packs[cfg["id"]] = cfg
            except Exception:
                pass
    return packs


IGNORE_DIRS: set[str] = {
    "node_modules", ".git", "__pycache__", "venv", ".venv", "site-packages",
    ".pio", "build", "dist", ".cache", "target", ".idea", ".vscode",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".blockide",
}

BUILTIN_EXT_MAP: dict[str, str] = {
    ".py": "python",
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
    ".ts": "javascript", ".tsx": "javascript",
    ".c": "c", ".h": "c", ".cpp": "c", ".cc": "c", ".cxx": "c", ".hpp": "c", ".ino": "c",
}


def get_ext_map(extra_dir: Path | None = None) -> dict[str, str]:
    """Return canonical extension -> language-id mapping combining built-ins and JSON language packs."""
    ext_map = dict(BUILTIN_EXT_MAP)
    for lid, pack in load_language_packs(extra_dir).items():
        for ext in pack.get("extensions", []):
            ext_map[ext.lower()] = lid
    return ext_map


def collect_project_files_by_lang(
    target: Path,
    extra_dir: Path | None = None,
    include_tests: bool = False,
) -> dict[str, list[dict[str, str]]]:
    """Walk target skipping IGNORE_DIRS and hidden directories, grouping source files by language."""
    import os as _os
    ext_map = get_ext_map(extra_dir or (target if target.is_dir() else target.parent))
    by_lang: dict[str, list[dict[str, str]]] = {}
    if target.is_file():
        lid = ext_map.get(target.suffix.lower())
        if lid:
            by_lang[lid] = [{"name": target.name, "path": str(target), "content": target.read_text(encoding="utf-8", errors="replace")}]
        return by_lang
    for root_str, dirs, filenames in _os.walk(target):
        dirs[:] = sorted(d for d in dirs if d not in IGNORE_DIRS and not d.startswith("."))
        root_p = Path(root_str)
        for fn in sorted(filenames):
            if not include_tests and fn.lower().startswith("test"):
                continue
            fp = root_p / fn
            lid = ext_map.get(fp.suffix.lower())
            if lid:
                try:
                    content = fp.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                by_lang.setdefault(lid, []).append({"name": fp.name, "path": str(fp), "content": content})
    return by_lang


def _resolve_lib_doc(pkg: str, attr: str) -> str:
    """Dynamically inspect real Python library docstrings via importlib + inspect.getdoc."""
    key = f"{pkg}.{attr}"
    if key in _DOC_CACHE:
        return _DOC_CACHE[key]
    doc = ""
    try:
        mod = importlib.import_module(pkg)
        obj = getattr(mod, attr, None)
        if obj is not None:
            raw = inspect.getdoc(obj) or ""
            # Take the first concise paragraph
            first_para = raw.split("\n\n")[0].replace("\n", " ").strip()
            doc = first_para[:220] + ("..." if len(first_para) > 220 else "")
    except Exception:
        doc = ""
    if not doc:
        doc = f"External library symbol `{key}`."
    _DOC_CACHE[key] = doc
    return doc


def _parse_case(raw: str, is_edge: bool) -> dict[str, Any]:
    if "=>" in raw:
        lhs, rhs = raw.split("=>", 1)
        return {"call": lhs.strip(), "ret": rhs.strip(), "isEdge": is_edge}
    return {"call": raw.strip(), "ret": "", "isEdge": is_edge}


def _extract_leading_meta(lines: list[str], start_line_1based: int, lang: str, comment_prefix: str = "") -> dict[str, Any]:
    prefix = comment_prefix or ("#" if lang == "python" else "//")
    meta: dict[str, Any] = {
        "desc": "",
        "cases": [],
        "notes": [],
        "outs": [],
        "ioDocs": {},
        "reads": [],
        "writes": [],
        "readLabels": {},
        "writeLabels": {},
        "pubs": [],
        "subs": [],
        "httpCalls": [],
        "triggers": [],
        "group": None,
        "color": None,
        "entry": False,
        "metaStartLine": start_line_1based,
    }
    idx = start_line_1based - 2
    collected: list[str] = []
    first_comment_line = start_line_1based
    while idx >= 0:
        s = lines[idx].strip()
        if s.startswith(prefix):
            collected.append(s[len(prefix):].strip())
            first_comment_line = idx + 1
            idx -= 1
        elif s == "":
            if collected:
                break
            idx -= 1
        else:
            break
    meta["metaStartLine"] = first_comment_line
    collected.reverse()
    for c in collected:
        if c.startswith("@desc "):
            meta["desc"] += (" " if meta["desc"] else "") + c[6:].strip()
        elif c.startswith("@example "):
            meta["cases"].append(_parse_case(c[9:].strip(), False))
        elif c.startswith("@edge "):
            meta["cases"].append(_parse_case(c[6:].strip(), True))
        elif c.startswith("@note "):
            meta["notes"].append(c[6:].strip())
        elif c.startswith("@out "):
            body_out = c[5:].strip()
            m_o = re.match(r"^([^:]+):\s*([^-]+?)(?:\s*-\s*(.*))?$", body_out)
            if m_o:
                oname = m_o.group(1).strip()
                meta["outs"].append(oname)
                meta["ioDocs"][oname] = {
                    "type": m_o.group(2).strip(),
                    "desc": (m_o.group(3) or "").strip(),
                }
            else:
                raw_out = body_out.split("-")[0].strip()
                if raw_out:
                    meta["outs"].append(raw_out)
        elif c.startswith("@in "):
            body_in = c[4:].strip()
            m_i = re.match(r"^([^:]+):\s*([^-]+?)(?:\s*-\s*(.*))?$", body_in)
            if m_i:
                meta["ioDocs"][m_i.group(1).strip()] = {
                    "type": m_i.group(2).strip(),
                    "desc": (m_i.group(3) or "").strip(),
                }
        elif c.startswith("@reads "):
            for part in c[7:].split(","):
                part = part.strip()
                if not part:
                    continue
                if ":" in part:
                    v, lbl = part.split(":", 1)
                    v = v.strip()
                    meta["reads"].append(v)
                    meta["readLabels"][v] = lbl.strip()
                else:
                    meta["reads"].append(part)
        elif c.startswith("@writes "):
            for part in c[8:].split(","):
                part = part.strip()
                if not part:
                    continue
                if ":" in part:
                    v, lbl = part.split(":", 1)
                    v = v.strip()
                    meta["writes"].append(v)
                    meta["writeLabels"][v] = lbl.strip()
                else:
                    meta["writes"].append(part)
        elif c.startswith("@pub "):
            body_p = c[5:].strip()
            topic, mtype = (body_p.split(":", 1) + [""])[:2]
            if topic.strip():
                meta["pubs"].append({"topic": topic.strip(), "type": mtype.strip()})
        elif c.startswith("@sub "):
            body_s = c[5:].strip()
            topic, mtype = (body_s.split(":", 1) + [""])[:2]
            if topic.strip():
                meta["subs"].append({"topic": topic.strip(), "type": mtype.strip()})
        elif c.startswith("@calls "):
            body_c = c[7:].strip()
            parts = body_c.split(None, 1)
            if len(parts) == 2 and parts[0].upper() in ("GET", "POST", "PUT", "DELETE", "PATCH", "ALL"):
                meta["httpCalls"].append({"method": parts[0].upper(), "path": parts[1].strip()})
            elif body_c:
                meta["httpCalls"].append({"method": "GET", "path": body_c})
        elif c.startswith("@trigger "):
            meta["triggers"].append(c[9:].strip())
        elif c.startswith("@group "):
            meta["group"] = c[7:].strip()
        elif c.startswith("@color "):
            meta["color"] = c[7:].strip()
        elif c == "@entry":
            meta["entry"] = True
    return meta


def _find_inline_meta_start(lines: list[str], start_line_1based: int) -> int:
    """Walk upward over contiguous comment lines directly above an inline block so Edit Code & Comments includes its @cell/@if/section comments."""
    if not lines or start_line_1based <= 1:
        return start_line_1based
    meta_ln = start_line_1based
    idx = start_line_1based - 2
    while idx >= 0:
        s = lines[idx].strip()
        if s.startswith(("//", "#", "/*", "*", "--")):
            meta_ln = idx + 1
            idx -= 1
            continue
        break
    return meta_ln


def _extract_inline_comment_title(lines: list[str], start_line_1based: int, comment_prefix: str = "") -> str:
    """Checks up to 2 lines above an auto-grouped inline block for a `@cell` or plain section comment."""
    if not lines or start_line_1based <= 1:
        return ""
    idx = start_line_1based - 2
    checked = 0
    cell_re = re.compile(r"^(?://|#|/\*|--)\s*@cell\b[:\s-]*(.*)$", re.I)
    plain_re = re.compile(r"^(?://|#|/\*|--)\s*(.*)$")
    skipped_ctrl = False
    while idx >= 0 and checked < 4:
        s = lines[idx].strip()
        if not s:
            idx -= 1
            continue
        checked += 1
        cm = cell_re.match(s)
        if cm:
            txt = re.sub(r"\*/\s*$", "", cm.group(1) or "").strip()
            if txt:
                return txt[:72]
        pm = plain_re.match(s)
        if pm:
            txt = re.sub(r"\*/\s*$", "", pm.group(1) or "").strip()
            # Ignore other BlockIDE tags (@if, @desc, @in, etc.) and decorative divider lines
            if txt and not txt.startswith("@") and not re.match(r"^[-=*#/_ ]+$", txt):
                return txt[:72]
            idx -= 1
            continue
        # Look past an enclosing `if (...) {` / `if ...:` line so `@cell` placed BEFORE `if` is picked up
        if not skipped_ctrl and re.match(r"^(?:if\b|else\b|for\b|while\b|}\s*else\b)", s):
            skipped_ctrl = True
            idx -= 1
            continue
        break
    return ""


def _pretty_title(name: str) -> str:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    s = s.replace("_", " ")
    return " ".join(w.capitalize() for w in s.split())


def _root_ident(expr: str) -> str:
    expr = re.sub(r"^(?:[&*\s]+|mut\s+|ref\s+)+", "", expr.strip())
    expr = re.sub(r"^[A-Za-z_]\w*(?:->|\.)", lambda m: "" if m.group(0).startswith("app->") else m.group(0), expr)
    m = re.match(r"([A-Za-z_]\w*)", expr)
    return m.group(1) if m else expr


# =============================================================================
# Python AST Extractor (Pure AST + OOP + Dynamic Library Introspection)
# =============================================================================
def _py_expr_label(node: ast.AST) -> tuple[str, str]:
    if isinstance(node, ast.Name):
        return node.id, node.id
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        key = ""
        if isinstance(node.slice, ast.Constant):
            key = str(node.slice.value)
        return node.value.id, f"{node.value.id}.{key}" if key else node.value.id
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return node.value.id, f"{node.value.id}.{node.attr}"
    if isinstance(node, ast.Constant):
        return "", repr(node.value)
    return "", ast.unparse(node) if hasattr(ast, "unparse") else ""


def _py_call_args(call: ast.Call, callee_params: list[str]) -> list[tuple[str, str, str]]:
    result: list[tuple[str, str, str]] = []
    for idx, a in enumerate(call.args):
        root, label = _py_expr_label(a)
        pname = callee_params[idx] if idx < len(callee_params) else f"arg{idx}"
        if not root and label:
            result.append(("__const__", label, pname))
        elif root:
            result.append((root, label, pname))
    for kw in call.keywords:
        root, label = _py_expr_label(kw.value)
        pname = kw.arg or ""
        if not root and label:
            result.append(("__const__", label, pname))
        elif root:
            result.append((root, label, pname))
    return result


def _py_infer_returns(fnode: ast.FunctionDef) -> list[str]:
    for sub in ast.walk(fnode):
        if isinstance(sub, ast.Return) and sub.value is not None:
            v = sub.value
            if isinstance(v, ast.Name):
                return [v.id]
            if isinstance(v, ast.Tuple):
                return [e.id if isinstance(e, ast.Name) else "return" for e in v.elts]
            if isinstance(v, ast.Dict):
                return ["dict"]
    return ["return"]


def _py_anchor_line(node: ast.AST) -> int:
    decs = getattr(node, "decorator_list", None) or []
    return decs[0].lineno if decs else getattr(node, "lineno", 1)


def _py_first_docline(node: ast.AST) -> str:
    try:
        doc = ast.get_docstring(node) or ""
    except Exception:
        doc = ""
    if not doc:
        return ""
    first = doc.strip().splitlines()[0].strip()
    return first[:180] + ("..." if len(first) > 180 else "")


# `x.append()` on an untyped `x` is far more likely a builtin container, string or file than a project class
_PY_BUILTIN_METHODS = frozenset(
    m for t in (dict, list, set, str, bytes, bytearray, tuple, io.TextIOWrapper, io.BufferedRandom) for m in dir(t)
)
_PY_TRY_NODES = (ast.Try, ast.TryStar) if hasattr(ast, "TryStar") else (ast.Try,)


def _py_scope_bindings(body: list[ast.stmt]) -> tuple[list[ast.AST], set[str]]:
    """Import statements and other names bound directly in one scope (nested scopes excluded)."""
    imports: list[ast.AST] = []
    names: set[str] = set()
    outer_names: set[str] = set()
    stack: list[ast.AST] = list(body)
    while stack:
        n = stack.pop()
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            imports.append(n)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(n.name)
        elif not isinstance(n, ast.Lambda):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                names.add(n.id)
            elif isinstance(n, ast.ExceptHandler) and n.name:
                names.add(n.name)
            elif isinstance(n, (ast.Global, ast.Nonlocal)):
                outer_names.update(n.names)
            stack.extend(ast.iter_child_nodes(n))
    return imports, names - outer_names


class _PySymbols:
    """Resolves a Python name the way the file using it would.

    Block ids are display names and gain a file prefix when two files define the same name,
    so a call is resolved to its defining file first and only then mapped to a block id.
    """

    def __init__(self) -> None:
        self.func_ids: dict[tuple[str, str], str] = {}  # (file, function or class) -> block id
        self.method_ids: dict[tuple[str, str, str], str] = {}  # (file, class, method) -> block id
        self.defs: dict[str, set[str]] = {}  # file -> top-level functions and classes
        self.bound: dict[str, set[str]] = {}  # file -> every name bound at module level, imports excluded
        self.imports: dict[str, dict[str, tuple[int, str, str]]] = {}  # file -> name -> (level, module, attr)
        self.stars: dict[str, list[tuple[int, str]]] = {}
        self._def_files: dict[str, list[str]] = {}
        self._modules: dict[tuple[str, ...], str] = {}
        self._by_leaf: dict[str, list[tuple[str, ...]]] = {}
        self._dirs: dict[str, tuple[str, ...]] = {}
        self._packages: set[tuple[str, ...]] = set()

    def add_file(self, fkey: str, tree: ast.Module) -> None:
        parts = tuple(x for x in re.split(r"[\\/]+", re.sub(r"\.pyi?$", "", fkey)) if x and x != ".")
        self._dirs[fkey] = parts[:-1]
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
            self._packages.add(parts)
        self._modules[parts] = fkey
        if parts:
            self._by_leaf.setdefault(parts[-1], []).append(parts)
        self.defs[fkey] = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
        for name in self.defs[fkey]:
            self._def_files.setdefault(name, []).append(fkey)
        import_nodes, self.bound[fkey] = _py_scope_bindings(tree.body)
        self.imports[fkey], self.stars[fkey] = self.read_imports(import_nodes)

    @staticmethod
    def read_imports(nodes: list[ast.AST]) -> tuple[dict[str, tuple[int, str, str]], list[tuple[int, str]]]:
        named: dict[str, tuple[int, str, str]] = {}
        stars: list[tuple[int, str]] = []
        for n in nodes:
            for a in n.names:
                if isinstance(n, ast.Import):
                    top = a.name.split(".")[0]
                    named[a.asname or top] = (0, a.name if a.asname else top, "")
                elif a.name == "*":
                    stars.append((n.level, n.module or ""))
                else:
                    named[a.asname or a.name] = (n.level, n.module or "", a.name)
        return named, stars

    def find_module(self, fkey: str, level: int, module: str) -> str | None:
        mod = tuple(x for x in module.split(".") if x)
        here = self._dirs.get(fkey, ())
        if level:
            up = level - 1
            return self._modules.get(here[: len(here) - up] + mod) if up <= len(here) else None
        if not mod:
            return None
        best: tuple[str, ...] | None = None
        for parts in self._by_leaf.get(mod[-1], []):
            if len(parts) < len(mod):
                # Paths given relative to the package itself: `pkg.config` arrives as `config.py`
                fits = mod[-len(parts):] == parts
            else:
                root = parts[: len(parts) - len(mod)]
                fits = parts[len(root):] == mod and here[: len(root)] == root
                if fits and root in self._packages:
                    # A package directory is not an import root, except for script-style siblings
                    fits = root == here and mod[0] not in sys.stdlib_module_names
            if fits and (best is None or len(parts) > len(best)):
                best = parts
        return self._modules[best] if best is not None else None

    def _unique(self, name: str) -> tuple[str, str] | None:
        owners = self._def_files.get(name, [])
        return (owners[0], name) if len(owners) == 1 else None

    def follow_import(self, fkey: str, target: tuple[int, str, str], seen: frozenset = frozenset()) -> tuple[str, str] | None:
        """(file, name) for an imported symbol, (file, "") for a module, None when external or unknown."""
        level, module, attr = target
        src = self.find_module(fkey, level, module)
        if not attr:
            return (src, "") if src else None
        if src and (src, attr) not in seen:
            if attr in self.defs[src]:
                return src, attr
            seen = seen | {(src, attr)}
            if attr in self.imports[src]:
                return self.follow_import(src, self.imports[src][attr], seen)
            for star_level, star_module in self.stars[src]:
                hit = self.follow_import(src, (star_level, star_module, attr), seen)
                if hit:
                    return hit
        sub = self.find_module(fkey, level, f"{module}.{attr}" if module else attr)
        if sub:
            return sub, ""
        # Our module, but the name is built dynamically (lazy facade): accept only an unambiguous owner
        return self._unique(attr) if src and attr not in self.bound[src] else None

    def module_attr(self, fkey: str, attr: str) -> tuple[str, str] | None:
        """`module.attr`, following re-exports but never guessing."""
        if attr in self.defs[fkey]:
            return fkey, attr
        target = self.imports[fkey].get(attr)
        return self.follow_import(fkey, target) if target else None

    def resolve(
        self, fkey: str, name: str, local_imports: dict[str, tuple[int, str, str]], local_names: set[str]
    ) -> tuple[str, str] | None:
        if name in local_imports:
            return self.follow_import(fkey, local_imports[name])
        if name in local_names:
            return None
        if name in self.defs.get(fkey, ()):
            return fkey, name
        if name in self.imports.get(fkey, {}):
            return self.follow_import(fkey, self.imports[fkey][name])
        if name in self.bound.get(fkey, ()):
            return None
        for level, module in self.stars.get(fkey, []):
            hit = self.follow_import(fkey, (level, module, name))
            if hit:
                return hit
        return None if hasattr(builtins, name) else self._unique(name)


def _analyze_python(files: list[dict[str, str]]) -> dict[str, Any]:
    funcs: dict[str, dict[str, Any]] = {}
    ast_nodes: dict[str, ast.FunctionDef] = {}
    py_bodies: dict[str, str] = {}
    py_file_lines: dict[str, list[str]] = {}
    py_globals: dict[str, str] = {}
    import_aliases: dict[str, str] = {}
    class_attrs: dict[str, dict[str, str]] = {}
    class_methods: dict[str, str] = {}
    symbols = _PySymbols()
    class_attrs_by_file: dict[tuple[str, str], dict[str, str]] = {}
    var_class_types: dict[str, str] = {}  # var_name -> ClassName (inferred from ClassName() or type hint)

    def _unique_fn_id(base_id: str, fpath: str, fname_short: str) -> str:
        if base_id not in funcs or (funcs[base_id].get("filePath") or funcs[base_id].get("file")) == (fpath or fname_short):
            return base_id
        p = Path(fpath or fname_short)
        stem = p.stem if p.stem != "__init__" else (p.parent.name or "init")
        cand = f"{stem}_{base_id}"
        n = 2
        while cand in funcs:
            cand = f"{stem}_{base_id}_{n}"
            n += 1
        return cand

    for f in files:
        src = f["content"]
        lines = src.splitlines()
        fkey = f.get("path") or f["name"]
        py_file_lines[fkey] = lines
        try:
            tree = ast.parse(src, filename=f["name"])
        except SyntaxError:
            continue
        symbols.add_file(fkey, tree)
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    import_aliases[alias.asname or alias.name] = alias.name
            elif isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    import_aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
            elif (
                isinstance(node, ast.If)
                and isinstance(node.test, ast.Compare)
                and isinstance(node.test.left, ast.Name)
                and node.test.left.id == "__name__"
                and len(node.test.comparators) == 1
                and isinstance(node.test.comparators[0], ast.Constant)
                and node.test.comparators[0].value == "__main__"
            ):
                end_ln = getattr(node, "end_lineno", node.lineno)
                code_str = "\n".join(lines[node.lineno - 1 : end_ln])
                main_id = _unique_fn_id("__main__", f.get("path", ""), f["name"])
                funcs[main_id] = {
                    "id": main_id,
                    "title": "Main (__main__)" if main_id == "__main__" else f"Main ({f['name']})",
                    "file": f["name"],
                    "filePath": f.get("path", ""),
                    "startLine": node.lineno,
                    "endLine": end_ln,
                    "params": [],
                    "code": code_str,
                    "editableSource": code_str,
                    "desc": "Top-level script entry point (if __name__ == '__main__').",
                    "examples": [],
                    "notes": [],
                    "group": None,
                    "color": None,
                    "entry": False,
                    "outs": [],
                    "reads": [],
                    "writes": [],
                    "readLabels": {},
                    "writeLabels": {},
                    "ioDocs": {},
                    "triggers": ["script startup"],
                    "metaStartLine": node.lineno,
                    "isSynthetic": True,
                }
                ast_nodes[main_id] = node
                py_bodies[main_id] = code_str
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name) and t.id.isupper() and len(t.id) > 2:
                        val_src = ast.unparse(node.value) if hasattr(ast, "unparse") else ""
                        py_globals[t.id] = val_src
                    elif isinstance(t, (ast.Tuple, ast.List)) and isinstance(node.value, (ast.Tuple, ast.List)):
                        for elt, val_elt in zip(t.elts, node.value.elts):
                            if isinstance(elt, ast.Name) and elt.id.isupper() and len(elt.id) > 2:
                                py_globals[elt.id] = ast.unparse(val_elt) if hasattr(ast, "unparse") else ""
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if node.target.id.isupper() and len(node.target.id) > 2:
                    val_src = ast.unparse(node.value) if (node.value is not None and hasattr(ast, "unparse")) else ""
                    py_globals[node.target.id] = val_src
            elif isinstance(node, ast.ClassDef):
                cls_name = node.name
                cls_meta = _extract_leading_meta(lines, _py_anchor_line(node), "python")
                if not cls_meta["desc"]:
                    cls_meta["desc"] = _py_first_docline(node)
                class_attrs[cls_name] = class_attrs_by_file[(fkey, cls_name)] = {}
                for item in node.body:
                    if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                        val_s = ast.unparse(item.value) if (item.value is not None and hasattr(ast, "unparse")) else (
                            ast.unparse(item.annotation) if hasattr(ast, "unparse") else ""
                        )
                        class_attrs[cls_name][item.target.id] = val_s
                    elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if item.name == "__init__":
                            for st in ast.walk(item):
                                if isinstance(st, ast.Assign):
                                    for tgt in st.targets:
                                        if (
                                            isinstance(tgt, ast.Attribute)
                                            and isinstance(tgt.value, ast.Name)
                                            and tgt.value.id == "self"
                                        ):
                                            class_attrs[cls_name][tgt.attr] = (
                                                ast.unparse(st.value) if hasattr(ast, "unparse") else ""
                                            )
                                elif (
                                    isinstance(st, ast.AnnAssign)
                                    and isinstance(st.target, ast.Attribute)
                                    and isinstance(st.target.value, ast.Name)
                                    and st.target.value.id == "self"
                                ):
                                    val_s = ast.unparse(st.value) if (st.value is not None and hasattr(ast, "unparse")) else (
                                        ast.unparse(st.annotation) if hasattr(ast, "unparse") else ""
                                    )
                                    class_attrs[cls_name][st.target.attr] = val_s
                            # Also register ClassName as a callable constructor block (inheriting class-level @desc/@group/@color)
                            init_meta = _extract_leading_meta(lines, _py_anchor_line(item), "python")
                            merged_meta = {**cls_meta}
                            for mk in ("desc", "group", "color"):
                                if init_meta.get(mk):
                                    merged_meta[mk] = init_meta[mk]
                            if not merged_meta.get("desc"):
                                merged_meta["desc"] = _py_first_docline(item)
                            if init_meta.get("ioDocs"):
                                merged_meta["ioDocs"] = {**cls_meta.get("ioDocs", {}), **init_meta["ioDocs"]}
                            if not merged_meta["outs"]:
                                merged_meta["outs"] = [cls_name]
                            end_ln = getattr(item, "end_lineno", item.lineno)
                            code_str = "\n".join(lines[item.lineno - 1 : end_ln])
                            m_start = min(cls_meta["metaStartLine"], init_meta["metaStartLine"]) if cls_meta.get("desc") else init_meta["metaStartLine"]
                            full_str = "\n".join(lines[m_start - 1 : end_ln])
                            cid_cls = _unique_fn_id(cls_name, f.get("path", ""), f["name"])
                            funcs[cid_cls] = {
                                "id": cid_cls,
                                "title": cls_name,
                                "file": f["name"],
                                "filePath": f.get("path", ""),
                                "startLine": item.lineno,
                                "endLine": end_ln,
                                "params": [a.arg for a in item.args.args if a.arg != "self"],
                                "code": code_str,
                                "editableSource": full_str,
                                "className": cls_name,
                                "isSynthetic": not bool(merged_meta.get("desc")),
                                **merged_meta,
                            }
                            ast_nodes[cid_cls] = item
                            py_bodies[cid_cls] = code_str
                            class_methods[cid_cls] = cls_name
                            symbols.func_ids[(fkey, cls_name)] = cid_cls
                        else:
                            qname = _unique_fn_id(f"{cls_name}.{item.name}", f.get("path", ""), f["name"])
                            meta = _extract_leading_meta(lines, _py_anchor_line(item), "python")
                            if not meta["desc"]:
                                meta["desc"] = _py_first_docline(item)
                            if isinstance(item, ast.AsyncFunctionDef) and not meta["triggers"]:
                                meta["triggers"].append("async await")
                            if not meta["group"] and cls_meta.get("group"):
                                meta["group"] = cls_meta["group"]
                            if not meta["color"] and cls_meta.get("color"):
                                meta["color"] = cls_meta["color"]
                            if not meta["outs"]:
                                meta["outs"] = _py_infer_returns(item)
                            end_ln = getattr(item, "end_lineno", item.lineno)
                            code_str = "\n".join(lines[item.lineno - 1 : end_ln])
                            full_str = "\n".join(lines[meta["metaStartLine"] - 1 : end_ln])
                            funcs[qname] = {
                                "id": qname,
                                "title": f"{cls_name}.{item.name}",
                                "file": f["name"],
                                "filePath": f.get("path", ""),
                                "startLine": item.lineno,
                                "endLine": end_ln,
                                "params": [a.arg for a in item.args.args if a.arg != "self"],
                                "code": code_str,
                                "editableSource": full_str,
                                "className": cls_name,
                                **meta,
                            }
                            ast_nodes[qname] = item
                            py_bodies[qname] = code_str
                            class_methods[qname] = cls_name
                            symbols.method_ids[(fkey, cls_name, item.name)] = qname
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                meta = _extract_leading_meta(lines, _py_anchor_line(node), "python")
                if not meta["desc"]:
                    meta["desc"] = _py_first_docline(node)
                if isinstance(node, ast.AsyncFunctionDef) and not meta["triggers"]:
                    meta["triggers"].append("async await")
                if not meta["outs"]:
                    meta["outs"] = _py_infer_returns(node)
                end_ln = getattr(node, "end_lineno", node.lineno)
                code_str = "\n".join(lines[node.lineno - 1 : end_ln])
                full_str = "\n".join(lines[meta["metaStartLine"] - 1 : end_ln])
                param_types: dict[str, str] = {}
                for a in node.args.args:
                    if isinstance(a.annotation, ast.Name):
                        param_types[a.arg] = a.annotation.id
                        var_class_types[a.arg] = a.annotation.id
                # Also record local constructor assignments `v = SomeClass(...)` and annotated `v: SomeClass = ...`
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Assign) and isinstance(sub.value, ast.Call):
                        if isinstance(sub.value.func, ast.Name) and sub.value.func.id in class_attrs:
                            for t in sub.targets:
                                if isinstance(t, ast.Name):
                                    var_class_types[t.id] = sub.value.func.id
                    elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name):
                        if isinstance(sub.annotation, ast.Name) and sub.annotation.id in class_attrs:
                            var_class_types[sub.target.id] = sub.annotation.id
                        elif isinstance(sub.value, ast.Call) and isinstance(sub.value.func, ast.Name) and sub.value.func.id in class_attrs:
                            var_class_types[sub.target.id] = sub.value.func.id
                fid = _unique_fn_id(node.name, f.get("path", ""), f["name"])
                funcs[fid] = {
                    "id": fid,
                    "title": _pretty_title(node.name),
                    "file": f["name"],
                    "filePath": f.get("path", ""),
                    "startLine": node.lineno,
                    "endLine": end_ln,
                    "params": [a.arg for a in node.args.args],
                    "paramTypes": param_types,
                    "code": code_str,
                    "editableSource": full_str,
                    **meta,
                }
                ast_nodes[fid] = node
                py_bodies[fid] = code_str
                symbols.func_ids[(fkey, node.name)] = fid

    known = set(funcs.keys())
    methods_by_attr: dict[str, list[str]] = {}
    for k in known:
        if "." in k:
            methods_by_attr.setdefault(k.rsplit(".", 1)[1], []).append(k)
    graphs: dict[str, dict[str, Any]] = {}

    def _register_lib_block(lib_id: str, title: str, pkg: str, attr_name: str, expr_code: str, lineno: int):
        if lib_id not in funcs:
            funcs[lib_id] = {
                "id": lib_id,
                "title": title,
                "file": pkg,
                "startLine": lineno,
                "endLine": lineno,
                "params": ["x"],
                "code": expr_code,
                "desc": _resolve_lib_doc(pkg, attr_name),
                "cases": [],
                "notes": [f"External library block from {pkg}"],
                "outs": [],
                "ioDocs": {},
                "reads": [],
                "writes": [],
                "readLabels": {},
                "writeLabels": {},
                "group": None,
                "color": None,
                "entry": False,
                "isLibrary": True,
                "libPkg": pkg,
            }

    for fname, fnode in ast_nodes.items():
        calls: list[dict[str, Any]] = []
        cur_cls = class_methods.get(fname)
        param_types = funcs[fname].get("paramTypes", {})

        fn_fkey = funcs[fname].get("filePath") or funcs[fname].get("file", "")
        local_import_nodes, local_names = _py_scope_bindings(fnode.body)
        local_imports, _ = symbols.read_imports(local_import_nodes)
        if isinstance(fnode, ast.If):
            local_names = set()  # `if __name__ == "__main__":` runs in module scope
        else:
            local_names |= {a.arg for a in ast.walk(fnode.args) if isinstance(a, ast.arg)}

        def _block_id(hit: tuple[str, str] | None, method: str = "") -> str | None:
            if not hit:
                return None
            bid = symbols.method_ids.get((*hit, method)) if method else symbols.func_ids.get(hit)
            return bid if bid != fname else None

        def _class_of(cls_name: str) -> tuple[str, str] | None:
            return symbols.resolve(fn_fkey, cls_name, local_imports, set())

        def resolve_callee(call_node: ast.Call, exact: bool = False) -> tuple[str | None, list[str]]:
            """Block called by `call_node`. `exact` leaves out library blocks and untyped-receiver guesses."""
            fexpr = call_node.func
            if isinstance(fexpr, ast.Name):
                target = _block_id(symbols.resolve(fn_fkey, fexpr.id, local_imports, local_names))
                if not target and fexpr.id in param_types:
                    target = _block_id(_class_of(param_types[fexpr.id]), "forward")
                if target:
                    return target, funcs[target]["params"]
            elif isinstance(fexpr, ast.Attribute):
                if isinstance(fexpr.value, ast.Name) and fexpr.value.id != "self":
                    vname = fexpr.value.id
                    target = None
                    if cur_cls and vname == "cls":
                        target = _block_id((fn_fkey, cur_cls), fexpr.attr)
                    cls_t = param_types.get(vname) or ("" if exact else var_class_types.get(vname))
                    if not target and cls_t:
                        target = _block_id(_class_of(cls_t), fexpr.attr)
                    if not target:
                        owner = symbols.resolve(fn_fkey, vname, local_imports, local_names)
                        if owner and owner[1]:  # ClassName.method()
                            target = _block_id(owner, fexpr.attr)
                        elif owner:  # module.func()
                            target = _block_id(symbols.module_attr(owner[0], fexpr.attr))
                    if target:
                        return target, funcs[target]["params"]
                    is_import = vname in local_imports or (vname not in local_names and vname in symbols.imports.get(fn_fkey, {}))
                    # Fallback: if attr matches a unique class method in `known` (O(1) lookup via methods_by_attr)
                    cands = None if (exact or is_import or fexpr.attr in _PY_BUILTIN_METHODS) else methods_by_attr.get(fexpr.attr)
                    if cands and len(cands) == 1 and cands[0] != fname:
                        return cands[0], funcs[cands[0]]["params"]
                if cur_cls and isinstance(fexpr.value, ast.Name) and fexpr.value.id == "self":
                    attr = fexpr.attr
                    target = _block_id((fn_fkey, cur_cls), attr)
                    if target:
                        return target, funcs[target]["params"]
                    init_expr = class_attrs_by_file.get((fn_fkey, cur_cls), {}).get(attr, "")
                    if init_expr:
                        # First check if `self.<attr>` is an instance of a local class defined in this project (e.g. `self.encoder = BitConvEncoder(...)`)
                        m_local = re.match(r"^([A-Za-z_]\w*)\s*\(", init_expr)
                        if m_local:
                            hit = symbols.resolve(fn_fkey, m_local.group(1), {}, set())
                            target = _block_id(hit, "forward") or _block_id(hit)
                            if target:
                                return target, funcs[target]["params"]
                        if exact:
                            return None, []
                        m_cls = re.match(r"([A-Za-z_]\w*)\.([A-Za-z_]\w*)", init_expr)
                        pkg_alias = m_cls.group(1) if m_cls else "self"
                        short_type = m_cls.group(2) if m_cls else "Layer"
                        pkg = import_aliases.get(pkg_alias, pkg_alias)
                        lib_id = f"lib_{cur_cls}_{attr}"
                        _register_lib_block(
                            lib_id,
                            f"{attr} ({short_type})",
                            pkg,
                            short_type,
                            f"self.{attr} = {init_expr}",
                            call_node.lineno,
                        )
                        return lib_id, ["x"]
                elif not exact and cur_cls and isinstance(fexpr.value, ast.Name) and fexpr.value.id in import_aliases:
                    alias = fexpr.value.id
                    pkg = import_aliases[alias]
                    full_call = f"{alias}.{fexpr.attr}"
                    lib_id = f"lib_{alias}_{fexpr.attr}"
                    _register_lib_block(
                        lib_id,
                        full_call,
                        pkg,
                        fexpr.attr,
                        ast.unparse(call_node) if hasattr(ast, "unparse") else full_call,
                        call_node.lineno,
                    )
                    return lib_id, ["x"]
            return None, []

        py_aliases: dict[str, tuple[str, str]] = {}

        def _resolve_py_alias(root: str, label: str) -> tuple[str, str]:
            if root in py_aliases:
                orig_root, orig_label = py_aliases[root]
                if label == root:
                    return orig_root, orig_label
                if label.startswith(root + "."):
                    return orig_root, orig_label + label[len(root):]
                return orig_root, orig_label
            return root, label

        def _extract_rhs_source(val: ast.AST) -> tuple[str, str]:
            # Unwrap primitive cast calls like bool(bundle.get('is_vip')), int(x), float(x), str(x)
            if (
                isinstance(val, ast.Call)
                and isinstance(val.func, ast.Name)
                and val.func.id in ("bool", "int", "float", "str", "list", "tuple", "set", "dict")
                and len(val.args) == 1
            ):
                return _extract_rhs_source(val.args[0])
            # Support dict.get("key") as well as dict["key"], obj.attr, and simple name aliases
            if (
                isinstance(val, ast.Call)
                and isinstance(val.func, ast.Attribute)
                and val.func.attr == "get"
                and val.args
                and isinstance(val.args[0], ast.Constant)
                and isinstance(val.args[0].value, str)
            ):
                base_root, base_lbl = _py_expr_label(val.func.value)
                if base_root:
                    return _resolve_py_alias(base_root, f"{base_lbl}.{val.args[0].value}")
            root, lbl = _py_expr_label(val)
            if root:
                return _resolve_py_alias(root, lbl)
            return "", ""

        def _record_py_call(call_node: ast.Call, outs: list[str], inside_loop: bool, guard: str = "", guard_root: str = "", is_err: bool = False, loop_hdr: str = ""):
            # Unfold nested inner calls first (e.g. a(b(x))) so chained calls auto-wire!
            callee, cparams = resolve_callee(call_node)
            if not callee:
                return False
            args: list[tuple[str, str, str]] = []
            # If calling a method on an object instance (e.g. `book.add_order(order)`), include receiver as `self`
            if (
                "." in callee
                and isinstance(call_node.func, ast.Attribute)
                and isinstance(call_node.func.value, ast.Name)
                and call_node.func.value.id != "self"
            ):
                recv_root, recv_lbl = _resolve_py_alias(call_node.func.value.id, call_node.func.value.id)
                args.append((recv_root, recv_lbl, "self"))
            ctx = {"guard": guard, "guard_root": guard_root, "is_err": is_err, "loop_hdr": loop_hdr}
            _record_expr_calls(call_node.func, [], inside_loop, **ctx)  # receiver chain: `self.a().b()`
            passed = [(a, cparams[i] if i < len(cparams) else f"arg{i}") for i, a in enumerate(call_node.args)]
            passed += [(kw.value, kw.arg or "") for kw in call_node.keywords]
            for a, pname in passed:
                tmp_var = f"_chain_{len(calls)}"
                direct = isinstance(a, ast.Call) and bool(resolve_callee(a)[0])
                if _record_expr_calls(a, [tmp_var], inside_loop, allow_lib=direct, **ctx) and any(tmp_var in c["outs"] for c in calls):
                    args.append((tmp_var, tmp_var, pname))
                    continue
                root, label = _py_expr_label(a)
                if root:
                    root, label = _resolve_py_alias(root, label)
                if not root and label:
                    args.append(("__const__", label, pname))
                elif root:
                    args.append((root, label, pname))
            for o in outs:
                py_aliases.pop(o, None)
            calls.append({
                "callee": callee, "args": args, "outs": outs,
                "inLoop": inside_loop, "loopHeader": loop_hdr, "guard": guard, "guardRoot": guard_root, "isError": is_err,
                "lineno": getattr(call_node, "lineno", 0),
            })
            return True

        def _outer_calls(expr: ast.AST, primary: ast.Call | None) -> list[tuple[ast.Call, list[str], bool]]:
            """Outermost project calls in source order, as (call, walrus targets, inside a lambda)."""
            found: list[tuple[ast.Call, list[str], bool]] = []
            stack: list[tuple[ast.AST, list[str], bool]] = [(expr, [], False)]
            while stack:
                n, names, in_lambda = stack.pop()
                if isinstance(n, ast.Call) and (n is primary or resolve_callee(n, exact=True)[0]):
                    found.append((n, names, in_lambda))
                    continue
                if isinstance(n, ast.NamedExpr):
                    names = [n.target.id]
                elif not isinstance(n, ast.Await):
                    names = []
                in_lambda = in_lambda or isinstance(n, ast.Lambda)
                stack.extend((ch, names, in_lambda) for ch in reversed(list(ast.iter_child_nodes(n))))
            return found

        def _record_expr_calls(
            expr: ast.AST | None, outs: list[str], inside_loop: bool, guard: str = "", guard_root: str = "", is_err: bool = False,
            loop_hdr: str = "", inline_buf: list[ast.stmt] | None = None, allow_lib: bool = False,
        ) -> bool:
            """Records every project call in an expression; `outs` goes to the first one that runs right here."""
            if expr is None:
                return False
            primary: ast.Call | None = None
            if allow_lib:
                primary = next((n for n in ast.walk(expr) if isinstance(n, ast.Call) and resolve_callee(n)[0]), None)
            found = _outer_calls(expr, primary)
            if not found:
                return False
            if inline_buf is not None:
                _flush_py_inline(inline_buf, inside_loop, guard, guard_root, is_err, loop_hdr)
            owner = primary or next((c for c, _, in_lambda in found if not in_lambda), None)
            for c, walrus, _ in found:
                c_outs = (list(outs) if c is owner else []) + walrus
                _record_py_call(c, c_outs, inside_loop, guard=guard, guard_root=guard_root, is_err=is_err, loop_hdr=loop_hdr)
            return True

        inline_step_counter = 0
        fn_src_lines = py_file_lines.get(funcs[fname].get("filePath") or funcs[fname].get("file", ""), [])

        def _flush_py_inline(buf: list[ast.stmt], inside_loop: bool, guard: str, guard_root: str, is_err: bool, loop_hdr: str) -> None:
            nonlocal inline_step_counter
            if not buf or not fn_src_lines:
                buf.clear()
                return
            s_ln = getattr(buf[0], "lineno", 0)
            e_ln = getattr(buf[-1], "end_lineno", s_ln)
            span = (e_ln - s_ln) + 1
            # Keep meaningful multi-statement blocks, multi-line expressions, or real single-line mutations/raises/aug-assigns
            is_single_meaningful = len(buf) == 1 and (
                span >= 2
                or isinstance(buf[0], (ast.AugAssign, ast.Raise, ast.Assert))
                or (isinstance(buf[0], ast.Assign) and any(isinstance(t, (ast.Subscript, ast.Attribute)) for t in buf[0].targets))
                or (isinstance(buf[0], ast.Expr) and isinstance(buf[0].value, ast.Call) and isinstance(buf[0].value.func, ast.Attribute))
                or (isinstance(buf[0], ast.Return) and buf[0].value is not None and not isinstance(buf[0].value, (ast.Name, ast.Constant)))
            )
            if len(buf) < 2 and not is_single_meaningful:
                # Preserve dataflow through discarded 1-line derived assignments (e.g. `dt = elapsed_us / 1000000.0`)
                if len(buf) == 1 and isinstance(buf[0], (ast.Assign, ast.AnnAssign)) and buf[0].value is not None:
                    tgs = buf[0].targets if isinstance(buf[0], ast.Assign) else [buf[0].target]
                    dst_names = [t.id for t in tgs if isinstance(t, ast.Name) and t.id != "_"]
                    if dst_names:
                        produced_set = {o for c in calls for o in c.get("outs", [])}
                        rhs_refs = [
                            sub.id for sub in ast.walk(buf[0].value)
                            if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load)
                            and (sub.id in produced_set or sub.id in py_aliases)
                        ]
                        if rhs_refs:
                            r0, l0 = _resolve_py_alias(rhs_refs[0], rhs_refs[0])
                            for dn in dst_names:
                                if dn != r0:
                                    py_aliases[dn] = (r0, l0)
                buf.clear()
                return
            cell_lines = fn_src_lines[s_ln - 1 : min(e_ln, len(fn_src_lines))]
            cell_body = "\n".join(cell_lines)
            out_vars: list[str] = []
            in_vars: list[str] = []
            for st in buf:
                if isinstance(st, ast.Assign):
                    for t in st.targets:
                        if isinstance(t, ast.Name) and t.id not in out_vars and t.id != "_":
                            out_vars.append(t.id)
                elif isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                    if st.target.id not in out_vars and st.target.id != "_":
                        out_vars.append(st.target.id)
                elif isinstance(st, ast.AugAssign) and isinstance(st.target, ast.Name):
                    if st.target.id not in out_vars:
                        out_vars.append(st.target.id)
            out_set = set(out_vars)
            for st in buf:
                for sub in ast.walk(st):
                    if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load):
                        v = sub.id
                        if v not in out_set and v not in in_vars and v not in ("self", "True", "False", "None", "len", "int", "float", "str", "bool", "dict", "list", "range", "sum", "min", "max"):
                            if v in funcs[fname].get("params", []) or any(v in c.get("outs", []) for c in calls) or v in py_aliases:
                                in_vars.append(v)
            in_vars = in_vars[:4]
            out_vars = out_vars[:4]
            inline_step_counter += 1
            cid = f"{fname}__step_{inline_step_counter}"
            cmt_title = _extract_inline_comment_title(fn_src_lines, s_ln, "#")
            meta_ln = _find_inline_meta_start(fn_src_lines, s_ln)
            editable_body = "\n".join(fn_src_lines[meta_ln - 1 : min(e_ln, len(fn_src_lines))]) if fn_src_lines else cell_body
            title = cmt_title or (f"Set {', '.join(out_vars[:2])}" if out_vars else f"Inline Step {inline_step_counter}")
            desc = cmt_title or f"Inline statements (L{s_ln}-L{e_ln}) inside {fname}()."
            funcs[cid] = {
                "id": cid,
                "title": title,
                "file": funcs[fname].get("file", ""),
                "filePath": funcs[fname].get("filePath", ""),
                "startLine": s_ln,
                "endLine": e_ln,
                "params": in_vars,
                "outs": out_vars,
                "code": cell_body,
                "editableSource": editable_body,
                "desc": desc,
                "examples": [],
                "notes": [],
                "group": funcs[fname].get("group"),
                "color": "slate",
                "entry": False,
                "reads": [],
                "writes": [],
                "readLabels": {},
                "writeLabels": {},
                "ioDocs": {},
                "triggers": [],
                "metaStartLine": meta_ln,
                "isSynthetic": True,
                "isInline": True,
            }
            py_bodies[cid] = cell_body
            args = []
            for v in in_vars:
                r, l = _resolve_py_alias(v, v)
                args.append((r, l, v))
            calls.append({
                "callee": cid,
                "args": args,
                "outs": out_vars,
                "inLoop": inside_loop,
                "loopHeader": loop_hdr,
                "guard": guard,
                "guardRoot": guard_root,
                "isError": is_err,
                "lineno": s_ln,
            })
            buf.clear()

        def walk_stmts(stmts: list[ast.stmt], inside_loop: bool = False, guard: str = "", guard_root: str = "", is_err: bool = False, loop_hdr: str = ""):
            inline_buf: list[ast.stmt] = []
            ctx = {"guard": guard, "guard_root": guard_root, "is_err": is_err, "loop_hdr": loop_hdr}
            for st in stmts:
                if isinstance(st, (ast.For, ast.AsyncFor)):
                    _flush_py_inline(inline_buf, inside_loop, guard, guard_root, is_err, loop_hdr)
                    tgt_s = ast.unparse(st.target) if hasattr(ast, "unparse") else "item"
                    iter_s = ast.unparse(st.iter) if hasattr(ast, "unparse") else "items"
                    next_lh = f"for {tgt_s} in {iter_s}"
                    if len(next_lh) > 44:
                        next_lh = next_lh[:42] + "…"
                    # Capture calls in `for x in fn(...):` and alias loop target to iterable root
                    iter_outs = [st.target.id] if isinstance(st.target, ast.Name) else []
                    direct = isinstance(st.iter, ast.Call) and bool(resolve_callee(st.iter)[0])
                    iter_recorded = _record_expr_calls(st.iter, iter_outs, inside_loop, allow_lib=direct, **ctx)
                    if not iter_recorded and not isinstance(st.iter, ast.Call):
                        # Handle `for block in self.blocks:` where `self.blocks = nn.ModuleList([TransformerBlock(...) for ...])`
                        if (
                            cur_cls
                            and isinstance(st.target, ast.Name)
                            and isinstance(st.iter, ast.Attribute)
                            and isinstance(st.iter.value, ast.Name)
                            and st.iter.value.id == "self"
                        ):
                            init_e = class_attrs_by_file.get((fn_fkey, cur_cls), {}).get(st.iter.attr, "")
                            for cname_cand in class_attrs:
                                if re.search(rf"\b{re.escape(cname_cand)}\s*\(", init_e):
                                    param_types[st.target.id] = cname_cand
                                    break
                        it_root, it_lbl = _extract_rhs_source(st.iter)
                        if it_root:
                            if isinstance(st.target, ast.Name) and st.target.id != it_root:
                                py_aliases[st.target.id] = (it_root, it_lbl)
                            elif isinstance(st.target, (ast.Tuple, ast.List)):
                                for elt in st.target.elts:
                                    if isinstance(elt, ast.Name) and elt.id != it_root:
                                        py_aliases[elt.id] = (it_root, it_lbl)
                    walk_stmts(st.body, inside_loop=True, guard=guard, guard_root=guard_root, is_err=is_err, loop_hdr=next_lh)
                    walk_stmts(st.orelse, inside_loop=inside_loop, **ctx)
                elif isinstance(st, ast.While):
                    _flush_py_inline(inline_buf, inside_loop, guard, guard_root, is_err, loop_hdr)
                    test_s = ast.unparse(st.test) if hasattr(ast, "unparse") else "cond"
                    next_lh = f"while {test_s}"
                    if len(next_lh) > 44:
                        next_lh = next_lh[:42] + "…"
                    _record_expr_calls(st.test, [], True, guard=guard, guard_root=guard_root, is_err=is_err, loop_hdr=next_lh)
                    walk_stmts(st.body, inside_loop=True, guard=guard, guard_root=guard_root, is_err=is_err, loop_hdr=next_lh)
                    walk_stmts(st.orelse, inside_loop=inside_loop, **ctx)
                elif isinstance(st, (ast.With, ast.AsyncWith)):
                    _flush_py_inline(inline_buf, inside_loop, guard, guard_root, is_err, loop_hdr)
                    for w_item in st.items:
                        w_outs = [w_item.optional_vars.id] if isinstance(w_item.optional_vars, ast.Name) else []
                        _record_expr_calls(w_item.context_expr, w_outs, inside_loop, **ctx)
                    walk_stmts(st.body, inside_loop=inside_loop, guard=guard, guard_root=guard_root, is_err=is_err, loop_hdr=loop_hdr)
                elif isinstance(st, ast.If):
                    _flush_py_inline(inline_buf, inside_loop, guard, guard_root, is_err, loop_hdr)
                    cond_str = ast.unparse(st.test) if hasattr(ast, "unparse") else "cond"
                    # Check for optional `# @if <natural condition>` comment on the line immediately above
                    py_if_desc = ""
                    src_lines = py_file_lines.get(funcs[fname].get("filePath") or funcs[fname].get("file", ""), [])
                    if src_lines and 1 <= st.lineno - 1 <= len(src_lines):
                        prev_ln = src_lines[st.lineno - 2].strip()
                        im = re.match(r"^#\s*@if\b[:\s-]*(.*)$", prev_ln, re.I)
                        if im and im.group(1).strip():
                            py_if_desc = im.group(1).strip()
                    if py_if_desc:
                        guard_lbl = f"if {py_if_desc}"
                    else:
                        if len(cond_str) > 36:
                            cond_str = cond_str[:34] + "…"
                        guard_lbl = f"if {cond_str}"
                    # Extract root identifier for Enable wire tracing
                    m_gr = re.match(r"^(?:not\s+)?([A-Za-z_]\w*)", cond_str.strip())
                    g_root = m_gr.group(1) if m_gr else ""
                    if g_root in py_aliases:
                        g_root = py_aliases[g_root][0]
                    # A condition that is itself a project call drives the Enable wire of its branches
                    cond = st.test
                    while isinstance(cond, ast.Await) or (isinstance(cond, ast.UnaryOp) and isinstance(cond.op, ast.Not)):
                        cond = cond.value if isinstance(cond, ast.Await) else cond.operand
                    cond_outs: list[str] = []
                    if isinstance(cond, ast.Call) and resolve_callee(cond, exact=True)[0]:
                        g_root = f"_cond_{st.lineno}_{st.col_offset}"
                        cond_outs = [g_root]
                    _record_expr_calls(st.test, cond_outs, inside_loop, **ctx)
                    walk_stmts(st.body, inside_loop=inside_loop, guard=guard_lbl, guard_root=g_root, is_err=is_err, loop_hdr=loop_hdr)
                    if st.orelse:
                        walk_stmts(st.orelse, inside_loop=inside_loop, guard="else", guard_root=g_root, is_err=is_err, loop_hdr=loop_hdr)
                elif isinstance(st, ast.Match):
                    _flush_py_inline(inline_buf, inside_loop, guard, guard_root, is_err, loop_hdr)
                    _record_expr_calls(st.subject, [], inside_loop, **ctx)
                    subj_root = _py_expr_label(st.subject)[0]
                    if subj_root in py_aliases:
                        subj_root = py_aliases[subj_root][0]
                    for case in st.cases:
                        case_lbl = f"case {ast.unparse(case.pattern)}"
                        if len(case_lbl) > 39:
                            case_lbl = case_lbl[:37] + "…"
                        _record_expr_calls(case.guard, [], inside_loop, **ctx)
                        walk_stmts(case.body, inside_loop=inside_loop, guard=case_lbl, guard_root=subj_root, is_err=is_err, loop_hdr=loop_hdr)
                elif isinstance(st, _PY_TRY_NODES):
                    _flush_py_inline(inline_buf, inside_loop, guard, guard_root, is_err, loop_hdr)
                    walk_stmts(st.body, inside_loop=inside_loop, guard=guard, is_err=False, loop_hdr=loop_hdr)
                    for h in st.handlers:
                        exc_name = ast.unparse(h.type) if (h.type and hasattr(ast, "unparse")) else "error"
                        _record_expr_calls(h.type, [], inside_loop, **ctx)
                        walk_stmts(h.body, inside_loop=inside_loop, guard=f"on {exc_name}", is_err=True, loop_hdr=loop_hdr)
                    walk_stmts(st.orelse, inside_loop=inside_loop, **ctx)
                    walk_stmts(st.finalbody, inside_loop=inside_loop, **ctx)
                elif isinstance(st, (ast.Assign, ast.AnnAssign)) and st.value is not None:
                    targets = st.targets if isinstance(st, ast.Assign) else [st.target]
                    outs: list[str] = []
                    for t in targets:
                        if isinstance(t, ast.Name):
                            outs.append(t.id)
                        elif isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self":
                            outs.append(t.attr)
                        elif isinstance(t, (ast.Tuple, ast.List)):
                            outs.extend(e.id for e in t.elts if isinstance(e, ast.Name))
                    for t in targets:
                        _record_expr_calls(t, [], inside_loop, inline_buf=inline_buf, **ctx)
                    # Also catches calls wrapped in containers (e.g. `nn.ModuleList([TransformerBlock(...) for ...])`)
                    recorded = _record_expr_calls(st.value, outs, inside_loop, inline_buf=inline_buf, allow_lib=True, **ctx)
                    if not recorded:
                        # Track simple dict/attr unpacking aliases without creating noisy boxes; buffer real inline work
                        src_root, src_lbl = _extract_rhs_source(st.value)
                        is_simple_alias = bool(src_root and isinstance(st.value, (ast.Name, ast.Subscript, ast.Attribute)) and getattr(st, "end_lineno", st.lineno) == st.lineno)
                        if src_root and outs:
                            for o in outs:
                                if o != src_root:
                                    py_aliases[o] = (src_root, src_lbl)
                                    # Loop-carried state update (e.g. `last_us = now_us` inside `while True`):
                                    # wire feedback back to the loop call that produced `src_root` so it isn't a dangling output
                                    if inside_loop:
                                        for prev_c in reversed(calls):
                                            if prev_c.get("inLoop") and src_root in prev_c.get("outs", []):
                                                if any(a_r == o for a_r, _, _ in prev_c.get("args", [])):
                                                    prev_c.setdefault("loopFeedbacks", []).append((src_root, o))
                                                break
                        if not is_simple_alias:
                            inline_buf.append(st)
                elif isinstance(st, ast.AugAssign):
                    outs = [st.target.id] if isinstance(st.target, ast.Name) else []
                    direct = isinstance(st.value, ast.Call) and bool(resolve_callee(st.value)[0])
                    _record_expr_calls(st.target, [], inside_loop, inline_buf=inline_buf, **ctx)
                    if not _record_expr_calls(st.value, outs, inside_loop, inline_buf=inline_buf, allow_lib=direct, **ctx):
                        inline_buf.append(st)
                elif isinstance(st, (ast.Assert, ast.Raise)):
                    _record_expr_calls(st, [], inside_loop, inline_buf=inline_buf, **ctx)
                    inline_buf.append(st)
                elif isinstance(st, ast.Return) and st.value is not None:
                    direct = isinstance(st.value, ast.Call) and bool(resolve_callee(st.value)[0])
                    if not _record_expr_calls(st.value, ["return"], inside_loop, inline_buf=inline_buf, allow_lib=direct, **ctx):
                        if not isinstance(st.value, (ast.Name, ast.Constant)):
                            inline_buf.append(st)
                elif isinstance(st, ast.Expr):
                    direct = isinstance(st.value, ast.Call) and bool(resolve_callee(st.value)[0])
                    if not _record_expr_calls(st.value, [], inside_loop, inline_buf=inline_buf, allow_lib=direct, **ctx):
                        # Skip docstrings, bare yields and `super().__init__()`
                        if isinstance(st.value, (ast.Call, ast.Await)) and not ast.unparse(st.value).startswith("super()"):
                            inline_buf.append(st)
            _flush_py_inline(inline_buf, inside_loop, guard, guard_root, is_err, loop_hdr)

        walk_stmts(fnode.body, inside_loop=False)

        # Promote pure-inline Python `# @cell` blocks (containing >=2 code lines and no recorded calls) into synthetic blocks
        fn_meta_cur = funcs[fname]
        py_cells = _extract_code_cells(fn_meta_cur.get("code", ""), fn_meta_cur.get("startLine", 1))
        if py_cells:
            src_lines = py_file_lines.get(fn_meta_cur.get("filePath") or fn_meta_cur.get("file", ""), [])
            call_lines = {c.get("lineno", 0) for c in calls}
            avail_vars: set[str] = set(fn_meta_cur.get("params", []))
            for c in calls:
                avail_vars.update(c.get("outs", []))
            promoted: list[dict[str, Any]] = []
            for cell in py_cells:
                s_ln, e_ln = cell["startLine"], cell["endLine"]
                if any(s_ln <= ln <= e_ln for ln in call_lines):
                    continue
                if src_lines and 1 <= s_ln <= len(src_lines):
                    cell_lines = src_lines[s_ln - 1 : min(e_ln, len(src_lines))]
                else:
                    continue
                code_lines = [l for l in cell_lines if l.strip() and not l.strip().startswith("#")]
                if len(code_lines) < 2:
                    continue
                cell_body = "\n".join(cell_lines)
                out_vars: list[str] = []
                # Use the already-parsed Python AST (within cell line span) so keyword args like `sku=...` are never misread as local vars
                for sub_st in ast.walk(fnode):
                    st_ln = getattr(sub_st, "lineno", 0)
                    if not (s_ln <= st_ln <= e_ln):
                        continue
                    if isinstance(sub_st, ast.Assign):
                        for t in sub_st.targets:
                            if isinstance(t, ast.Name) and t.id not in out_vars and t.id not in ("_", "i", "idx"):
                                out_vars.append(t.id)
                    elif isinstance(sub_st, ast.AnnAssign) and isinstance(sub_st.target, ast.Name):
                        if sub_st.target.id not in out_vars and sub_st.target.id not in ("_", "i", "idx"):
                            out_vars.append(sub_st.target.id)
                out_vars = out_vars[:4]
                in_vars = [v for v in sorted(avail_vars) if v not in out_vars and re.search(rf"\b{re.escape(v)}\b", cell_body)][:4]
                cid = f"{fname}__cell_{cell['index']}"
                funcs[cid] = {
                    "id": cid,
                    "title": cell["desc"],
                    "file": fn_meta_cur.get("file", ""),
                    "filePath": fn_meta_cur.get("filePath", ""),
                    "startLine": s_ln,
                    "endLine": e_ln,
                    "params": in_vars,
                    "outs": out_vars,
                    "code": cell_body,
                    "editableSource": cell_body,
                    "desc": f"Inline @cell inside {fname}().",
                    "examples": [],
                    "notes": [],
                    "group": fn_meta_cur.get("group"),
                    "color": "teal",
                    "entry": False,
                    "reads": [],
                    "writes": [],
                    "readLabels": {},
                    "writeLabels": {},
                    "ioDocs": {},
                    "triggers": [],
                    "metaStartLine": s_ln,
                    "isSynthetic": True,
                }
                py_bodies[cid] = cell_body
                promoted.append({
                    "callee": cid,
                    "args": [(v, v, v) for v in in_vars],
                    "outs": out_vars,
                    "inLoop": False,
                    "guard": "",
                    "guardRoot": "",
                    "isError": False,
                    "lineno": s_ln,
                })
                avail_vars.update(out_vars)
            if promoted:
                calls.extend(promoted)
                calls.sort(key=lambda c: c.get("lineno", 0))

        is_top_main = fname in ("__main__", "main") or funcs[fname].get("entry")
        if len(calls) >= 2 or (len(calls) == 1 and (is_top_main or not funcs.get(calls[0]["callee"], {}).get("isLibrary"))):
            g = _build_graph_from_calls(
                fname,
                calls,
                funcs,
                lang="python",
                bodies=py_bodies,
                all_src="",
                py_globals=py_globals,
            )
            if len(g["edges"]) >= 1 or is_top_main or len(g["nodes"]) >= 1:
                graphs[fname] = g

    # Attach read-only module constants in O(total_body_chars) instead of O(globals * functions)
    mutated_py_globals: set[str] = set()
    if py_globals:
        py_mut_pat = re.compile(r"\b([A-Z][A-Z0-9_]{2,})(?:\[[^\]]+\])?\s*(?:=(?!=)|\+=|-=|\.(?:append|extend|update|clear|pop|remove|insert|add|setdefault)\()")
        for fname_k, btxt in py_bodies.items():
            for w in funcs.get(fname_k, {}).get("writes", []):
                if w in py_globals:
                    mutated_py_globals.add(w)
            for mm in py_mut_pat.finditer(btxt):
                if mm.group(1) in py_globals:
                    mutated_py_globals.add(mm.group(1))
    readonly_py_consts = {k: v for k, v in py_globals.items() if k not in mutated_py_globals}
    # If this project exposes 2+ independent HTTP endpoints (Cloudflare onRequest*, Next.js GET/POST, etc.),
    # synthesize a top-level API Router graph so every endpoint is immediately visible and drillable!
    ep_pat = re.compile(r"(?:^|_)(?:onRequest(?:Get|Post|Put|Delete|Patch)?|GET|POST|PUT|DELETE|PATCH|handler)$")
    endpoint_gids = [gid for gid in graphs if ep_pat.search(gid)]
    if len(endpoint_gids) >= 2:
        ep_nodes: list[dict[str, Any]] = []
        ep_envs: list[dict[str, Any]] = []
        ep_outs: list[dict[str, Any]] = []
        for idx, gid in enumerate(endpoint_gids):
            fmeta = funcs[gid]
            nid = f"ep{idx}_{gid}"
            trigs = fmeta.get("triggers") or []
            ep_title = trigs[0].split("·")[0].strip() if trigs else fmeta["title"]
            ep_nodes.append({
                "id": nid,
                "fn": gid,
                "kind": "block",
                "title": ep_title,
                "file": fmeta.get("file", ""),
                "group": fmeta.get("group") or "API Endpoints",
                "color": fmeta.get("color") or "blue",
                "triggers": trigs,
                "guard": "",
                "isError": False,
                "inLoop": False,
            })
            ep_envs.append({"to": nid, "label": "HTTP request → context"})
            ep_outs.append({"from": nid, "label": (fmeta.get("outs") or ["Response"])[0]})
        funcs["__routes__"] = {
            "id": "__routes__",
            "title": "API Router",
            "file": "",
            "filePath": "",
            "startLine": 1,
            "endLine": 1,
            "params": ["HTTP Request"],
            "outs": ["HTTP Response"],
            "code": "",
            "editableSource": "",
            "desc": f"Top-level HTTP API Router exposing {len(endpoint_gids)} endpoints.",
            "examples": [],
            "notes": [],
            "group": None,
            "color": None,
            "entry": False,
            "reads": [],
            "writes": [],
            "readLabels": {},
            "writeLabels": {},
            "ioDocs": {},
            "triggers": ["HTTP"],
            "metaStartLine": 1,
            "isSynthetic": True,
        }
        graphs["__routes__"] = {
            "id": "__routes__",
            "title": "API Router",
            "params": ["HTTP Request"],
            "outs": ["HTTP Response"],
            "desc": f"Top-level HTTP API Router exposing {len(endpoint_gids)} endpoints.",
            "file": "",
            "filePath": "",
            "startLine": 1,
            "endLine": 1,
            "nodes": ep_nodes,
            "stores": [],
            "edges": [],
            "envInputs": ep_envs,
            "finalOutputs": ep_outs,
        }

    _upper_tok_re = re.compile(r"\b[A-Z][A-Z0-9_]{2,}\b")
    for fn in funcs.values():
        fn["isSubsystem"] = fn["id"] in graphs
        if not fn.get("isLibrary") and readonly_py_consts:
            btxt = fn.get("code", "")
            used_c = []
            seen_c: set[str] = set()
            for cname in _upper_tok_re.findall(btxt):
                if cname in readonly_py_consts and cname not in seen_c:
                    seen_c.add(cname)
                    cval = readonly_py_consts[cname]
                    short_v = cval if len(cval) <= 72 else cval[:69] + "..."
                    used_c.append({"name": cname, "value": short_v})
            if used_c:
                fn["constants"] = used_c

    entry = _pick_entry(funcs, graphs)
    return {
        "entry": entry,
        "functions": funcs,
        "graphs": graphs,
        "_classAttrs": class_attrs,
        "_classAttrsByFile": class_attrs_by_file,
        "_varClassTypes": var_class_types,
    }


# =============================================================================
# JS & C Dataflow Extractor (Generic)
# =============================================================================
def _find_brace_block(src: str, open_brace_pos: int) -> int:
    depth = 0
    in_str = None
    i = open_brace_pos
    n = len(src)
    while i < n:
        ch = src[i]
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_str:
                in_str = None
        else:
            if ch in ('"', "'", "`"):
                in_str = ch
            elif ch == "/" and i + 1 < n and src[i + 1] == "/":
                nl = src.find("\n", i)
                i = n if nl == -1 else nl
            elif ch == "/" and i + 1 < n and src[i + 1] == "*":
                end = src.find("*/", i + 2)
                i = n if end == -1 else end + 1
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return i
        i += 1
    return n - 1


def _split_args(arg_str: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    depth = 0
    in_str = None
    i = 0
    n = len(arg_str)
    while i < n:
        ch = arg_str[i]
        if in_str:
            cur.append(ch)
            if ch == "\\" and i + 1 < n:
                i += 1
                cur.append(arg_str[i])
            elif ch == in_str:
                in_str = None
        else:
            if ch in ('"', "'", "`"):
                in_str = ch
                cur.append(ch)
            elif ch in "([{<":
                depth += 1
                cur.append(ch)
            elif ch in ")]}>":
                depth = max(0, depth - 1)
                cur.append(ch)
            elif ch == "," and depth == 0:
                s = "".join(cur).strip()
                if s:
                    parts.append(s)
                cur = []
            else:
                cur.append(ch)
        i += 1
    s = "".join(cur).strip()
    if s:
        parts.append(s)
    return parts


def _clean_param_name(raw_param: str, lang: str = "") -> str:
    p = raw_param.strip()
    # Handle JS destructured object/array params like `{ title, priority = 'medium' } = {}`
    if p.startswith("{"):
        return "opts"
    if p.startswith("["):
        return "items"
    # Strip default values (`= ...`) at top level
    p = p.split("=")[0].strip()
    if not p:
        return ""
    # Handle Rust/TS typed params ("x: &mut State" or "mut x: u32")
    if ":" in p:
        p = p.split(":", 1)[0].strip()
        p = re.sub(r"^(?:mut\s+)+", "", p).strip()
        m = re.match(r"([A-Za-z_]\w*)", p)
        return m.group(1) if m else p
    parts = p.split()
    # Go style: "name Type", "name *Type", "name []Type" -> first token is always the param name
    if lang == "go" and len(parts) >= 1 and re.match(r"^[A-Za-z_]\w*$", parts[0]):
        return parts[0]
    # Generic pointer-after-name fallback: "name *Type"
    if len(parts) == 2 and parts[1].startswith("*"):
        return parts[0]
    m = re.search(r"([A-Za-z_]\w*)$", p)
    return m.group(1) if m else p


def _extract_brace_args(raw_args: list[str], callee_params: list[str] | None = None, lang: str = "") -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    callee_params = callee_params or []
    for idx, a in enumerate(raw_args):
        a = a.strip()
        pname = _clean_param_name(callee_params[idx], lang=lang) if idx < len(callee_params) else f"arg{idx}"
        if not a or a in ("null", "NULL", "Math.random", "onTrace"):
            continue
        if a == "{" or (a.startswith("{") and not a.endswith("}")):
            out.append(("__const__", "{...}", pname))
            continue
        if a == "[" or (a.startswith("[") and not a.endswith("]")):
            out.append(("__const__", "[...]", pname))
            continue
        if re.match(r"^(?:0x[0-9a-fA-F]+u?|\d+(?:\.\d+)?|true|false|\".*\"|'.*')$", a):
            out.append(("__const__", a, pname))
            continue
        clean = re.sub(r"^&(?:mut\s+)?", "", a)
        clean = re.sub(r"^(?:[A-Za-z_]\w*->)", "", clean)
        clean = clean.replace("[0]", ".head")
        root = _root_ident(a)
        out.append((root, clean, pname))
    return out


def _js_body_mutates_param(body: str, param_name: str) -> bool:
    if not param_name:
        return False
    if re.search(
        rf"\b{re.escape(param_name)}\.[A-Za-z_]\w*(?:\[[^\]]+\])?\s*(?:=(?!=)|\+=|-=|\+\+|--|\.(?:push|pop|unshift|shift|splice|set|delete|add|clear)\()",
        body,
    ):
        return True
    # Detect aliased element mutation: `const t = state.tasks.find(...); t.done = ...`
    for am in re.finditer(rf"\b(?:const|let|var)\s+([A-Za-z_]\w*)\s*=\s*{re.escape(param_name)}\.[A-Za-z_]\w*", body):
        alias = am.group(1)
        if re.search(rf"\b{re.escape(alias)}\.[A-Za-z_]\w*\s*(?:=(?!=)|\+=|-=|\+\+|--)", body):
            return True
    return False


def _extract_if_condition(line: str) -> tuple[bool, str]:
    """Extract condition from both parenthesized (`if (a && fn(b))`) and paren-less (`if err != nil {`, `if let Some(x) = y {`) statements."""
    s = line.strip()
    m_else_if = re.match(r"^(?:}\s*)?else\s+if\b(.*)$", s)
    if m_else_if:
        rest = m_else_if.group(1).strip()
    else:
        m_if = re.match(r"^if\b(.*)$", s)
        if not m_if:
            return False, ""
        rest = m_if.group(1).strip()
    if rest.startswith("("):
        depth = 0
        in_str = None
        for i, ch in enumerate(rest):
            if in_str:
                if ch == in_str and (i == 0 or rest[i - 1] != "\\"):
                    in_str = None
            else:
                if ch in ('"', "'", "`"):
                    in_str = ch
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        return True, rest[1:i].strip()
        return True, rest[1:].rstrip("{").strip()
    if "{" in rest:
        cond = rest[: rest.rfind("{")].strip()
        if ";" in cond:
            cond = cond.rsplit(";", 1)[1].strip()
        if cond:
            return True, cond
    return False, ""


def _find_inline_known_calls(line: str, known: set[str], self_fn: str) -> list[tuple[str, str]]:
    """Finds all calls to known functions on a line, properly balancing nested parentheses
    (e.g. `toBase64Url(new TextEncoder().encode(...))` or `arr.forEach(id => fillSelect(id, ...))`).
    """
    found: list[tuple[str, str]] = []
    for m in re.finditer(r"\b([A-Za-z_]\w*)\s*\(", line):
        callee = m.group(1)
        if callee not in known or callee == self_fn:
            continue
        start_args = m.end()
        depth = 1
        i = start_args
        in_str = None
        while i < len(line) and depth > 0:
            ch = line[i]
            if in_str:
                if ch == "\\" and i + 1 < len(line):
                    i += 2
                    continue
                if ch == in_str:
                    in_str = None
            else:
                if ch in ('"', "'", "`"):
                    in_str = ch
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
            i += 1
        arg_str = line[start_args : i - 1] if depth == 0 else line[start_args:]
        found.append((callee, arg_str))
    return found


def _analyze_brace_lang(files: list[dict[str, str]], lang: str, lang_pack: dict[str, Any] | None = None) -> dict[str, Any]:
    funcs: dict[str, dict[str, Any]] = {}
    bodies: dict[str, str] = {}
    all_src = "\n".join(f["content"] for f in files)
    comment_prefix = (lang_pack or {}).get("commentPrefix", "//")

    if lang_pack and lang_pack.get("fnPattern"):
        fn_pat = re.compile(lang_pack["fnPattern"], re.M)
    elif lang == "javascript":
        fn_pat = re.compile(
            r"^[ \t]*(?:export\s+(?:default\s+)?)?(async\s+)?function\s+([A-Za-z_]\w*)(?:<[^>\n]+>)?\s*\(([^)]*)\)(?:\s*:\s*[^\{=\n]+)?\s*\{",
            re.M,
        )
    else:
        fn_pat = re.compile(
            r"^[ \t]*(?:static\s+|inline\s+|constexpr\s+|virtual\s+|extern\s+)*(?:const\s+)?(?:unsigned\s+|signed\s+|struct\s+)?[A-Za-z_][\w:<>]*(?:\s*[*&]+)?\s+([A-Za-z_]\w*(?:::[A-Za-z_]\w*)?)\s*\(([^)]*)\)\s*(?:const\s*)?(?:noexcept\s*)?(?:override\s*)?\{",
            re.M,
        )

    brace_file_lines: dict[str, list[str]] = {}
    for f in files:
        src = f["content"]
        lines = src.splitlines()
        brace_file_lines[f.get("path") or f["name"]] = lines
        for m in fn_pat.finditer(src):
            is_async = bool(lang == "javascript" and m.group(1)) or ("async " in m.group(0))
            if lang == "javascript" and not lang_pack:
                name = m.group(2)
                raw_p = m.group(3)
            else:
                name = m.group(1)
                raw_p = m.group(2)
            if name in ("if", "while", "for", "switch", "match"):
                continue
            if name in funcs and funcs[name].get("file") != f["name"]:
                stem = Path(f["name"]).stem.replace("[", "").replace("]", "")
                name = f"{stem}_{name}"
            start_pos = m.start()
            brace_pos = m.end() - 1
            end_pos = _find_brace_block(src, brace_pos)
            start_ln = src[:start_pos].count("\n") + 1
            end_ln = src[:end_pos].count("\n") + 1
            meta = _extract_leading_meta(lines, start_ln, lang, comment_prefix=comment_prefix)
            body_text = src[brace_pos + 1 : end_pos]
            if is_async and not meta["triggers"]:
                meta["triggers"].append("async await")
            # Auto-detect timer / target-aware event triggers in JS/C bodies
            if not meta["triggers"]:
                tm = re.search(r"vTaskDelay\s*\(\s*pdMS_TO_TICKS\s*\(\s*(\d+)\s*\)", body_text)
                if tm:
                    meta["triggers"].append(f"{tm.group(1)}ms FreeRTOS tick")
                seen_trigs: list[str] = []
                for ev_m in re.finditer(
                    r"(?:document\.getElementById\s*\(\s*['\"]([^'\"]+)['\"]\s*\)|([A-Za-z_]\w*))\s*\.addEventListener\s*\(\s*['\"]([^'\"]+)['\"]",
                    body_text,
                ):
                    target = f"#{ev_m.group(1)}" if ev_m.group(1) else ev_m.group(2)
                    trig_lbl = f"{target} · {ev_m.group(3)}"
                    if trig_lbl not in seen_trigs:
                        seen_trigs.append(trig_lbl)
                    if len(seen_trigs) >= 2:
                        break
                meta["triggers"].extend(seen_trigs)
            params = [p.strip() for p in _split_args(raw_p) if p.strip() and p.strip() != "void"]
            body_start_ln = src[:brace_pos].count("\n") + 1
            full_str = "\n".join(lines[meta["metaStartLine"] - 1 : end_ln])
            funcs[name] = {
                "id": name,
                "title": _pretty_title(name),
                "file": f["name"],
                "filePath": f.get("path", ""),
                "startLine": start_ln,
                "bodyStartLine": body_start_ln,
                "endLine": end_ln,
                "params": params,
                "code": src[start_pos : end_pos + 1],
                "editableSource": full_str,
                **meta,
            }
            bodies[name] = body_text

        # Also detect top-level (0-indent) JS/TS arrow functions: block-body `=> {` AND concise `=> (...)` / `=> expr;`
        if lang == "javascript":
            arrow_pat = re.compile(
                r"^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_]\w*)\s*=\s*(async\s+)?\(([^)]*)\)\s*(?::\s*[^=]+)?=>\s*\{",
                re.M,
            )
            for am in arrow_pat.finditer(src):
                aname = am.group(1)
                if aname in funcs and funcs[aname].get("file") == f["name"]:
                    continue
                if aname in funcs:
                    stem = Path(f["name"]).stem.replace("[", "").replace("]", "")
                    aname = f"{stem}_{aname}"
                start_pos = am.start()
                brace_pos = am.end() - 1
                end_pos = _find_brace_block(src, brace_pos)
                start_ln = src[:start_pos].count("\n") + 1
                body_start_ln = src[:brace_pos].count("\n") + 1
                end_ln = src[:end_pos].count("\n") + 1
                meta = _extract_leading_meta(lines, start_ln, lang, comment_prefix=comment_prefix)
                body_text = src[brace_pos + 1 : end_pos]
                if am.group(2) and not meta["triggers"]:
                    meta["triggers"].append("async await")
                params = [p.strip() for p in _split_args(am.group(3)) if p.strip()]
                full_str = "\n".join(lines[meta["metaStartLine"] - 1 : end_ln])
                funcs[aname] = {
                    "id": aname,
                    "title": _pretty_title(aname),
                    "file": f["name"],
                    "filePath": f.get("path", ""),
                    "startLine": start_ln,
                    "bodyStartLine": body_start_ln,
                    "endLine": end_ln,
                    "params": params,
                    "code": src[start_pos : end_pos + 1],
                    "editableSource": full_str,
                    **meta,
                }
                bodies[aname] = body_text

            # Concise top-level arrow functions: `export const fn = (a, b) => ({ ... });` or `=> expr;`
            concise_arrow_pat = re.compile(
                r"^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_]\w*)\s*=\s*(async\s+)?\(([^)]*)\)\s*(?::\s*[^=]+)?=>\s*(?!\{)",
                re.M,
            )
            for am in concise_arrow_pat.finditer(src):
                aname = am.group(1)
                if aname in funcs and funcs[aname].get("file") == f["name"]:
                    continue
                if aname in funcs:
                    stem = Path(f["name"]).stem.replace("[", "").replace("]", "")
                    aname = f"{stem}_{aname}"
                start_pos = am.start()
                expr_start = am.end()
                depth = 0
                in_str = None
                i = expr_start
                n_src = len(src)
                while i < n_src:
                    ch = src[i]
                    if in_str:
                        if ch == "\\" and i + 1 < n_src:
                            i += 2
                            continue
                        if ch == in_str:
                            in_str = None
                    else:
                        if ch in ('"', "'", "`"):
                            in_str = ch
                        elif ch in "([{":
                            depth += 1
                        elif ch in ")]}":
                            depth = max(0, depth - 1)
                        elif ch == ";" and depth == 0:
                            break
                        elif ch == "\n" and depth == 0 and i > expr_start:
                            # Stop at newline unless next line continues expression
                            nxt = src[i + 1 : i + 20].lstrip()
                            if not nxt.startswith((".", "?", ":", "&&", "||", "+", "-", "*", "/")):
                                break
                    i += 1
                end_pos = min(i, n_src - 1)
                start_ln = src[:start_pos].count("\n") + 1
                end_ln = src[:end_pos].count("\n") + 1
                meta = _extract_leading_meta(lines, start_ln, lang, comment_prefix=comment_prefix)
                body_text = src[expr_start : end_pos + 1]
                if am.group(2) and not meta["triggers"]:
                    meta["triggers"].append("async await")
                params = [p.strip() for p in _split_args(am.group(3)) if p.strip()]
                full_str = "\n".join(lines[meta["metaStartLine"] - 1 : end_ln])
                funcs[aname] = {
                    "id": aname,
                    "title": _pretty_title(aname),
                    "file": f["name"],
                    "filePath": f.get("path", ""),
                    "startLine": start_ln,
                    "bodyStartLine": start_ln,
                    "endLine": end_ln,
                    "params": params,
                    "code": src[start_pos : end_pos + 1],
                    "editableSource": full_str,
                    **meta,
                }
                bodies[aname] = body_text

        # Also detect JS top-level DOMContentLoaded / window load entry listeners
        if lang == "javascript":
            dom_pat = re.compile(
                r"^[ \t]*(?:document|window)\.addEventListener\s*\(\s*['\"](DOMContentLoaded|load)['\"]\s*,\s*(?:async\s*)?(?:\([^)]*\)\s*=>|function\s*\([^)]*\))\s*\{",
                re.M,
            )
            for dm in dom_pat.finditer(src):
                ev_name = dm.group(1)
                start_pos = dm.start()
                brace_pos = dm.end() - 1
                end_pos = _find_brace_block(src, brace_pos)
                start_ln = src[:start_pos].count("\n") + 1
                end_ln = src[:end_pos].count("\n") + 1
                meta = _extract_leading_meta(lines, start_ln, lang, comment_prefix=comment_prefix)
                if not meta["triggers"]:
                    meta["triggers"].append(f"document · {ev_name}")
                if not meta["desc"]:
                    meta["desc"] = f"Top-level {ev_name} application startup handler."
                body_text = src[brace_pos + 1 : end_pos]
                full_str = "\n".join(lines[meta["metaStartLine"] - 1 : end_ln])
                dname = ev_name if ev_name not in funcs else f"{Path(f['name']).stem}_{ev_name}"
                funcs[dname] = {
                    "id": dname,
                    "title": _pretty_title(dname),
                    "file": f["name"],
                    "filePath": f.get("path", ""),
                    "startLine": start_ln,
                    "endLine": end_ln,
                    "params": [],
                    "code": src[start_pos : end_pos + 1],
                    "editableSource": full_str,
                    **meta,
                }
                bodies[dname] = body_text

    known = set(funcs.keys())
    methods_by_attr: dict[str, list[str]] = {}
    for k in known:
        if "." in k:
            methods_by_attr.setdefault(k.rsplit(".", 1)[1], []).append(k)
    graphs: dict[str, dict[str, Any]] = {}

    call_line_pat = re.compile(
        r"(?:(?:const|let(?:\s+mut)?|var|[A-Za-z_]\w*(?:\s*\*+)?)\s+)?(\{[^}]+\}|\([^)]+\)|[A-Za-z_]\w*(?:(?:->|\.)[A-Za-z_]\w*)*)\s*:?=\s*(?:await\s+)?([A-Za-z_]\w*)\s*\(([^;]*)\)\s*;?"
    )
    bare_call_pat = re.compile(r"^\s*(?:await\s+)?([A-Za-z_]\w*)\s*\(([^;]*)\)\s*;?")

    alias_pat = re.compile(r"^(?:const|let(?:\s+mut)?|var)\s+([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)")

    cell_cmt_pat = re.compile(r"^(?://|#|/\*|--)\s*@cell\b[:\s-]*(.*)$", re.I)
    decl_var_pat = re.compile(
        r"^(?:"
        r"(?:const|let(?:\s+mut)?|var)\s+(?:\{([^}]+)\}|\(([^)]+)\)|([A-Za-z_]\w*))(?:\s*:[^=]+)?\s*=(?!=)"
        r"|([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*:="
        r"|(?:const\s+)?(?:unsigned\s+|signed\s+|struct\s+)?[A-Za-z_]\w*(?:\s*\*+)?\s+([A-Za-z_]\w*)(?:\[[^\]]*\])?\s*=(?!=)"
        r")"
    )

    # Precompute JS/C module globals and JS mutating-param functions ONCE (O(N) instead of O(F * corpus_size))
    pre_globals: dict[str, Any] = {}
    if lang == "javascript":
        js_obj_g: list[str] = []
        for gm in re.finditer(r"^(?:export\s+)?(?:const|let|var)\s+([a-z][A-Za-z0-9_]*)\s*=\s*\{", all_src, re.M):
            if gm.group(1) not in js_obj_g:
                js_obj_g.append(gm.group(1))
        js_let_g: list[str] = []
        for gm in re.finditer(r"^(?:export\s+)?let\s+([a-z][A-Za-z0-9_]*)\s*=\s*(?!\{)([^;\n]+)", all_src, re.M):
            if gm.group(1) not in js_let_g:
                js_let_g.append(gm.group(1))
        js_mut_p0: set[str] = set()
        for sf, sb in bodies.items():
            ps = funcs.get(sf, {}).get("params") or []
            if ps:
                p0 = _clean_param_name(ps[0], lang=lang)
                if p0 and _js_body_mutates_param(sb, p0):
                    js_mut_p0.add(sf)
        pre_globals = {"js_obj": set(js_obj_g), "js_let": set(js_let_g), "js_mut_p0": js_mut_p0}
    elif lang == "c":
        c_g_pat = re.compile(
            r"^(?:static\s+|extern\s+)?(?!const\b|return\b|typedef\b|struct\b|enum\b|class\b|namespace\b|using\b|#|if\b|for\b|while\b|switch\b)"
            r"([A-Za-z_][\w:<> \t]*?(?:\s*\*+\s*|\s+))([a-z_][A-Za-z0-9_]*)(\[[^\]]+\])?\s*(?:=[^;({]+|;)",
            re.M,
        )
        c_globs: dict[str, str] = {}
        for gm in c_g_pat.finditer(all_src):
            gn = gm.group(2).strip()
            if gn not in funcs and gn not in c_globs:
                c_globs[gn] = (gm.group(1).strip() + (gm.group(3) or "")).strip()
        pre_globals = {"c_globs": c_globs}

    for fname, body in list(bodies.items()):
        calls: list[dict[str, Any]] = []
        local_aliases: dict[str, str] = {}
        brace_depth = 0
        loop_depths: list[tuple[int, str]] = []
        guard_stack: list[tuple[str, str, bool, int]] = []  # (guard_lbl, guard_root, is_err, open_depth)
        pending_if_desc = ""
        if_cmt_pat = re.compile(r"^(?://|#|/\*|--)\s*@if\b[:\s-]*(.*)$", re.I)

        parent_meta = funcs[fname]
        parent_body_ln = parent_meta.get("bodyStartLine") or parent_meta.get("startLine", 1)
        available_vars: set[str] = {_clean_param_name(p, lang=lang) for p in parent_meta.get("params", []) if _clean_param_name(p, lang=lang)}
        current_cell: dict[str, Any] | None = None
        cell_counter = 0
        brace_inline_buf: list[tuple[int, str]] = []
        brace_inline_counter = 0

        def _flush_brace_inline(in_loop_flag: bool = False, g_lbl: str = "", g_root: str = "", err_flag: bool = False, loop_hdr_s: str = "") -> None:
            nonlocal brace_inline_counter
            if not brace_inline_buf:
                return
            exec_lines = [
                (ln, rl) for ln, rl in brace_inline_buf
                if rl.strip() and rl.strip() not in ("{", "}", "};", ");", ")", "]", "else {", "} else {", "try {")
            ]
            if not exec_lines:
                brace_inline_buf.clear()
                return
            # Skip single trivial declaration/return lines; keep >=2 lines or single meaningful mutation/throw
            is_single_mut = len(exec_lines) == 1 and bool(re.search(r"(?:[A-Za-z_]\w*(?:\.|->)[A-Za-z_]\w*\s*(?:=(?!=)|\+=|-=|\+\+|--)|\bthrow\b|\.(?:push|splice|delete|clear|set|insert|push_back)\()", exec_lines[0][1]))
            if len(exec_lines) < 2 and not is_single_mut:
                brace_inline_buf.clear()
                return
            s_ln = exec_lines[0][0]
            e_ln = exec_lines[-1][0]
            cell_body = "\n".join(rl for _, rl in brace_inline_buf)
            out_vars: list[str] = []
            for _, rl in exec_lines:
                srl = rl.strip()
                dm = decl_var_pat.match(srl)
                if dm:
                    for gidx in (3, 5):
                        if dm.group(gidx) and dm.group(gidx) not in out_vars and dm.group(gidx) not in ("err", "e", "i", "idx", "_"):
                            out_vars.append(dm.group(gidx))
                # Also capture bare assignments (`targetX = hit.x;`)
                bm_out = re.match(r"^([A-Za-z_]\w*)\s*=(?!=)", srl)
                if bm_out and bm_out.group(1) not in out_vars and bm_out.group(1) not in ("return", "if", "for", "while", "else", "err", "e", "i", "idx", "_"):
                    out_vars.append(bm_out.group(1))
                # Also capture uninitialized C/C++ struct/local declarations (`FilteredTelemetry filtered;`)
                if lang == "c":
                    um = re.match(r"^(?:const\s+)?(?:struct\s+)?[A-Za-z_][\w:<>]*\s+\*?\s*([A-Za-z_]\w*)\s*;", srl)
                    if um and um.group(1) not in out_vars and um.group(1) not in ("return", "break", "continue", "err", "e", "i", "idx", "_"):
                        out_vars.append(um.group(1))
            out_vars = out_vars[:4]
            in_vars = [v for v in sorted(available_vars) if v not in out_vars and re.search(rf"\b{re.escape(v)}\b", cell_body)][:4]
            brace_inline_counter += 1
            cid = f"{fname}__step_{brace_inline_counter}"
            src_lines_b = brace_file_lines.get(parent_meta.get("filePath") or parent_meta.get("file", ""), [])
            cmt_title = _extract_inline_comment_title(src_lines_b, s_ln, comment_prefix)
            meta_ln_b = _find_inline_meta_start(src_lines_b, s_ln)
            editable_body_b = "\n".join(src_lines_b[meta_ln_b - 1 : min(e_ln, len(src_lines_b))]) if src_lines_b else cell_body
            if not cmt_title and current_cell is not None and current_cell.get("desc") and not current_cell.get("used_title"):
                cmt_title = current_cell["desc"][:72]
                current_cell["used_title"] = True
            title = cmt_title or (f"Set {', '.join(out_vars[:2])}" if out_vars else f"Inline Step {brace_inline_counter}")
            desc = cmt_title or f"Inline statements (L{s_ln}-L{e_ln}) inside {fname}()."
            funcs[cid] = {
                "id": cid,
                "title": title,
                "file": parent_meta.get("file", ""),
                "filePath": parent_meta.get("filePath", ""),
                "startLine": s_ln,
                "endLine": e_ln,
                "params": in_vars,
                "outs": out_vars,
                "code": cell_body,
                "editableSource": editable_body_b,
                "desc": desc,
                "examples": [],
                "notes": [],
                "group": parent_meta.get("group"),
                "color": "slate",
                "entry": False,
                "reads": [],
                "writes": [],
                "readLabels": {},
                "writeLabels": {},
                "ioDocs": {},
                "triggers": [],
                "metaStartLine": meta_ln_b,
                "isSynthetic": True,
                "isInline": True,
            }
            bodies[cid] = cell_body
            calls.append({
                "callee": cid,
                "args": [(v, v, v) for v in in_vars],
                "outs": out_vars,
                "inLoop": in_loop_flag,
                "loopHeader": loop_hdr_s,
                "guard": g_lbl,
                "guardRoot": g_root,
                "isError": err_flag,
            })
            available_vars.update(out_vars)
            if current_cell is not None:
                current_cell["had_call"] = True
            brace_inline_buf.clear()

        def _record_brace_call(callee: str, raw_args: list[str], outs: list[str], in_loop_flag: bool, g_lbl: str, g_root: str, err_flag: bool, loop_hdr_s: str = "") -> None:
            # Unfold nested known calls inside arguments (e.g. `createTask(extractTaskPayload(body))`)
            resolved_raw: list[str] = []
            for r_arg in raw_args:
                nested = _find_inline_known_calls(r_arg, known, fname)
                if nested and re.match(rf"^\s*(?:await\s+)?{re.escape(nested[0][0])}\s*\(", r_arg):
                    in_callee, in_arg_str = nested[0]
                    tmp_v = f"_chain_{len(calls)}"
                    _record_brace_call(in_callee, _split_args(in_arg_str), [tmp_v], in_loop_flag, g_lbl, g_root, err_flag, loop_hdr_s=loop_hdr_s)
                    resolved_raw.append(tmp_v)
                else:
                    resolved_raw.append(r_arg)
            args = _extract_brace_args(resolved_raw, funcs[callee].get("params", []), lang=lang)
            # Resolve pointer/reference/local aliases (`State *p = &state; update(p)` -> root `state`)
            resolved_args = []
            for r_root, r_clean, r_pname in args:
                if r_root in local_aliases:
                    canon = local_aliases[r_root].split(".")[0]
                    resolved_args.append((canon, r_clean, r_pname))
                else:
                    resolved_args.append((r_root, r_clean, r_pname))
            calls.append({
                "callee": callee, "args": resolved_args, "outs": outs,
                "inLoop": in_loop_flag, "loopHeader": loop_hdr_s, "guard": g_lbl, "guardRoot": g_root, "isError": err_flag,
            })

        def _flush_inline_cell() -> None:
            nonlocal current_cell
            if not current_cell:
                return
            code_lines = [l for l in current_cell["lines"] if l.strip()]
            if not current_cell["had_call"] and len(code_lines) >= 2:
                brace_inline_buf.clear()
                cell_body = "\n".join(current_cell["lines"])
                cid = f"{fname}__cell_{current_cell['index']}"
                # Inputs: previously available variables referenced in this cell (capped at 4 for clean pins)
                in_vars: list[str] = []
                for v in sorted(available_vars):
                    if v not in current_cell["outs"] and re.search(rf"\b{re.escape(v)}\b", cell_body):
                        in_vars.append(v)
                in_vars = in_vars[:4]
                out_vars = [v for v in current_cell["outs"] if v not in ("err", "e", "i", "idx", "_")][:4]
                funcs[cid] = {
                    "id": cid,
                    "title": current_cell["desc"],
                    "file": parent_meta.get("file", ""),
                    "filePath": parent_meta.get("filePath", ""),
                    "startLine": current_cell["start_ln"],
                    "endLine": current_cell["end_ln"],
                    "params": in_vars,
                    "outs": out_vars,
                    "code": cell_body,
                    "editableSource": cell_body,
                    "desc": f"Inline @cell inside {fname}().",
                    "examples": [],
                    "notes": [],
                    "group": parent_meta.get("group"),
                    "color": "teal",
                    "entry": False,
                    "reads": [],
                    "writes": [],
                    "readLabels": {},
                    "writeLabels": {},
                    "ioDocs": {},
                    "triggers": [],
                    "metaStartLine": current_cell["start_ln"],
                    "isSynthetic": True,
                }
                bodies[cid] = cell_body
                calls.append({
                    "callee": cid,
                    "args": [(v, v, v) for v in in_vars],
                    "outs": out_vars,
                    "inLoop": False,
                    "guard": "",
                    "guardRoot": "",
                    "isError": False,
                })
                available_vars.update(out_vars)
            else:
                available_vars.update(current_cell["outs"])
            current_cell = None

        # Join multi-line parenthesized call statements (e.g. `const hit = intersectMonitorPlane(\n  worldRay,\n  ...);`)
        # so brace-language call & argument extraction captures full LHS outputs and multi-line args.
        raw_body_lines = body.splitlines()
        logical_lines: list[tuple[int, str]] = []
        li = 0
        while li < len(raw_body_lines):
            rl0 = raw_body_lines[li]
            st0 = rl0.strip()
            if (
                st0
                and not st0.startswith(("//", "/*", "#", "--"))
                and not re.match(r"^(?:if|for|while|switch|catch|else|try|function|class|struct|enum|return\s*\{)\b", st0)
                and not re.search(r"=>\s*\{\s*$", st0)
                and "(" in st0
                and st0.count("(") > st0.count(")")
            ):
                p_bal = st0.count("(") - st0.count(")")
                joined_parts = [rl0]
                lj = li + 1
                while lj < len(raw_body_lines) and p_bal > 0 and (lj - li) < 20:
                    nxt = raw_body_lines[lj]
                    nxt_s = nxt.strip()
                    if not nxt_s.startswith("//"):
                        p_bal += nxt_s.count("(") - nxt_s.count(")")
                        joined_parts.append(nxt_s)
                    lj += 1
                if p_bal <= 0:
                    logical_lines.append((li, " ".join(p.strip() for p in joined_parts)))
                    li = lj
                    continue
            logical_lines.append((li, rl0))
            li += 1

        active_decl_lhs = ""
        for line_offset, raw_line in logical_lines:
            abs_ln = parent_body_ln + line_offset
            line = raw_line.strip()
            if not line:
                if current_cell is not None:
                    current_cell["lines"].append(raw_line)
                continue
            if line.startswith("//") or line.startswith("/*") or line.startswith("#") or line.startswith("--"):
                cm = cell_cmt_pat.match(line)
                if cm:
                    _flush_inline_cell()
                    _flush_brace_inline()
                    cell_counter += 1
                    cdesc = re.sub(r"\*/\s*$", "", cm.group(1) or "").strip() or f"Step {cell_counter}"
                    current_cell = {
                        "index": cell_counter,
                        "desc": cdesc,
                        "start_ln": abs_ln,
                        "end_ln": abs_ln,
                        "lines": [raw_line],
                        "had_call": False,
                        "outs": [],
                    }
                    continue
                im = if_cmt_pat.match(line)
                if im:
                    pending_if_desc = re.sub(r"\*/\s*$", "", im.group(1) or "").strip()
                if current_cell is not None:
                    current_cell["lines"].append(raw_line)
                    current_cell["end_ln"] = abs_ln
                continue
            if current_cell is not None:
                current_cell["lines"].append(raw_line)
                current_cell["end_ln"] = abs_ln
            dm_var = decl_var_pat.match(line)
            if dm_var:
                new_vs: list[str] = []
                if dm_var.group(1):
                    new_vs = [x.strip().split(":")[0].strip() for x in dm_var.group(1).split(",") if x.strip()]
                elif dm_var.group(2):
                    new_vs = [x.strip().split(":")[0].strip() for x in dm_var.group(2).split(",") if x.strip()]
                elif dm_var.group(3):
                    new_vs = [dm_var.group(3)]
                elif dm_var.group(4):
                    new_vs = [x.strip() for x in dm_var.group(4).split(",") if x.strip()]
                elif dm_var.group(5):
                    new_vs = [dm_var.group(5)]
                for nv in new_vs:
                    if re.match(r"^[A-Za-z_]\w*$", nv) and nv not in ("return", "if", "for", "while", "else"):
                        if current_cell is not None:
                            if nv not in current_cell["outs"]:
                                current_cell["outs"].append(nv)
                        else:
                            available_vars.add(nv)
            am = alias_pat.match(line)
            if am and am.group(1) != am.group(2):
                local_aliases[am.group(1)] = am.group(2)
            # Track C/C++ pointer & reference aliases (`State *p = &state;`, `State &r = state;`, `int *q = p;`)
            if lang == "c":
                cm_ptr = re.match(
                    r"^(?:const\s+)?(?:struct\s+)?[A-Za-z_][\w:<>]*\s*[*&]+\s*([A-Za-z_]\w*)\s*=\s*&?([A-Za-z_]\w*)\s*;",
                    line,
                )
                if cm_ptr and cm_ptr.group(1) != cm_ptr.group(2):
                    target_v = local_aliases.get(cm_ptr.group(2), cm_ptr.group(2))
                    local_aliases[cm_ptr.group(1)] = target_v
            # Track JS destructuring aliases (`const { request, action } = body`) and bare reassignments (`lastErr = err`)
            dm_destr = re.match(r"^(?:const|let|var)\s+\{([^}]+)\}\s*=\s*([A-Za-z_]\w*)", line)
            if dm_destr:
                src_v = dm_destr.group(2)
                for part in dm_destr.group(1).split(","):
                    vname = part.split(":")[0].split("=")[0].strip()
                    if re.match(r"^[A-Za-z_]\w*$", vname) and vname != src_v:
                        local_aliases[vname] = f"{src_v}.{vname}"
            else:
                bm_ass = re.match(r"^([A-Za-z_]\w*)\s*:?=\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*;?$", line)
                if bm_ass and bm_ass.group(1) != bm_ass.group(2) and bm_ass.group(1) not in ("return", "if", "for", "while", "else"):
                    local_aliases[bm_ass.group(1)] = bm_ass.group(2)
            # Track Rust `for (a, b) in coll` / `for x in coll` and Go `for _, x := range coll` loop-var aliases
            rm_for = re.match(r"^for\s+(?:\(([^)]+)\)|([A-Za-z_]\w*))\s+in\s+(?:&(?:mut\s+)?)?([A-Za-z_]\w*)", line)
            if rm_for:
                coll = rm_for.group(3)
                lvars = [x.strip() for x in rm_for.group(1).split(",")] if rm_for.group(1) else [rm_for.group(2)]
                for lv in lvars:
                    if re.match(r"^[A-Za-z_]\w*$", lv) and lv != "_" and lv != coll:
                        local_aliases[lv] = coll
            gm_for = re.match(r"^for\s+(?:[A-Za-z_]\w*\s*,\s*)?([A-Za-z_]\w*)\s*:?=\s*range\s+([A-Za-z_]\w*)", line)
            if gm_for and gm_for.group(1) != "_" and gm_for.group(1) != gm_for.group(2):
                local_aliases[gm_for.group(1)] = gm_for.group(2)

            # Active outer guard & loop state BEFORE any `if`/`for` opened on this line
            in_loop = bool(loop_depths)
            cur_loop_hdr = loop_depths[-1][1] if loop_depths else ""
            cur_guard, cur_guard_root, cur_is_err = (guard_stack[-1][:3] if guard_stack else ("", "", False))

            # Record calls on this line using the outer guard (so `if (checkFn(x))` does not self-guard `checkFn`)
            matched_call = False
            m = call_line_pat.search(line)
            if m and m.group(2) in known and m.group(2) != fname:
                matched_call = True
                _flush_brace_inline(in_loop, cur_guard, cur_guard_root, cur_is_err, cur_loop_hdr)
                if current_cell is not None:
                    current_cell["had_call"] = True
                lhs = m.group(1).strip()
                callee = m.group(2)
                raw_args = _split_args(m.group(3))
                if (lhs.startswith("{") and lhs.endswith("}")) or (lhs.startswith("(") and lhs.endswith(")")):
                    outs = [x.strip() for x in lhs[1:-1].split(",") if x.strip()]
                else:
                    outs = [lhs]
                _record_brace_call(callee, raw_args, outs, in_loop, cur_guard, cur_guard_root, cur_is_err, loop_hdr_s=cur_loop_hdr)
                available_vars.update(o.split(".")[-1].split("->")[-1] for o in outs)

            if not matched_call:
                mb = bare_call_pat.match(line)
                if mb and mb.group(1) in known and mb.group(1) != fname:
                    matched_call = True
                    _flush_brace_inline(in_loop, cur_guard, cur_guard_root, cur_is_err, cur_loop_hdr)
                    if current_cell is not None:
                        current_cell["had_call"] = True
                    callee = mb.group(1)
                    raw_args = _split_args(mb.group(2))
                    _record_brace_call(callee, raw_args, [], in_loop, cur_guard, cur_guard_root, cur_is_err, loop_hdr_s=cur_loop_hdr)

            # Track multi-line variable assignment LHS (e.g. `const unbiasedFrame = ... { gx: applyDeadzone(...) };`)
            m_open_decl = re.match(r"^(?:const|let|var)\s+([A-Za-z_]\w*)\s*=(?!=)", line)
            if m_open_decl and not line.rstrip().endswith(";"):
                active_decl_lhs = m_open_decl.group(1)

            if not matched_call:
                # Fallback: catch inline/nested calls to known functions with balanced parentheses
                inline_hits = _find_inline_known_calls(line, known, fname)
                if inline_hits:
                    matched_call = True
                    _flush_brace_inline(in_loop, cur_guard, cur_guard_root, cur_is_err, cur_loop_hdr)
                for callee, arg_str in inline_hits:
                    if current_cell is not None:
                        current_cell["had_call"] = True
                    raw_args = _split_args(arg_str)
                    in_outs = [active_decl_lhs] if active_decl_lhs else []
                    _record_brace_call(callee, raw_args, in_outs, in_loop, cur_guard, cur_guard_root, cur_is_err, loop_hdr_s=cur_loop_hdr)
                    if in_outs:
                        available_vars.update(in_outs)
            if active_decl_lhs and line.rstrip().endswith(";"):
                active_decl_lhs = ""

            # Buffer non-call executable lines into compact INLINE blocks (cleared if @cell finishes with no calls)
            if not matched_call:
                is_ctrl_only = bool(re.match(r"^(?:if\b|for\b|while\b|loop\b|else\b|try\b|catch\b|}\s*(?:else|catch)\b|return\s+[A-Za-z0-9_\"']+;?$)", line))
                if not is_ctrl_only and line not in ("{", "}", "};", ");", ")", "]"):
                    brace_inline_buf.append((abs_ln, raw_line))
                elif brace_inline_buf and (is_ctrl_only or line in ("}", "};")):
                    _flush_brace_inline(in_loop, cur_guard, cur_guard_root, cur_is_err, cur_loop_hdr)

            # Update brace depth & push/pop loop and guard stacks
            opens = line.count("{")
            closes = line.count("}")
            last_popped_guard: tuple[str, str, bool, int] | None = None
            # Leading `}` closes previous block before opening `else if` / `else` / `catch`
            if line.startswith("}"):
                brace_depth = max(0, brace_depth - 1)
                closes -= 1
                while loop_depths and brace_depth <= loop_depths[-1][0]:
                    loop_depths.pop()
                while guard_stack and brace_depth <= guard_stack[-1][3]:
                    last_popped_guard = guard_stack.pop()

            is_loop_hdr = bool(re.match(r"^(?:while|for|loop)\b", line)) and ("{" in line or "(" in line)
            if is_loop_hdr and opens > 0:
                lh_str = line[: line.rfind("{")].strip() if "{" in line else line.strip()
                if len(lh_str) > 44:
                    lh_str = lh_str[:42] + "…"
                loop_depths.append((brace_depth, lh_str))

            is_if, cond = _extract_if_condition(line)
            m_else = re.match(r"^(?:}\s*)?else\s*\{", line)
            m_catch = re.match(r"^(?:}\s*)?catch\b", line)
            if is_if and opens > 0:
                # Resolve local aliases and strip leading `!` / `let ... =`
                cond_clean = re.sub(r"^let\s+[^=]+=\s*", "", cond).strip()
                m_ident = re.match(r"^(!?\s*)([A-Za-z_]\w*)(.*)$", cond_clean)
                if m_ident:
                    neg, ident, rest = m_ident.group(1), m_ident.group(2), m_ident.group(3)
                    resolved = local_aliases.get(ident, ident)
                    if resolved in ("Boolean", "Number", "String", "Array", "Object", "Math", "JSON", "Date", "int", "float", "bool", "str"):
                        resolved = ident
                    cond_disp = f"{neg}{resolved}{rest}".strip()
                    g_root = resolved.split(".")[0]
                else:
                    cond_disp = cond_clean
                    g_root = ""
                if pending_if_desc:
                    g_lbl = f"if {pending_if_desc}"
                    pending_if_desc = ""
                else:
                    g_lbl = f"if {cond_disp[:36]}" + ("…" if len(cond_disp) > 36 else "")
                guard_stack.append((g_lbl, g_root, False, brace_depth))
            elif m_else and opens > 0:
                prev_root = last_popped_guard[1] if last_popped_guard else ""
                if pending_if_desc:
                    g_lbl = f"else ({pending_if_desc})"
                    pending_if_desc = ""
                elif last_popped_guard:
                    g_lbl = f"else (not {last_popped_guard[0][3:]})" if last_popped_guard[0].startswith("if ") else "else"
                else:
                    g_lbl = "else"
                guard_stack.append((g_lbl, prev_root, False, brace_depth))
            elif m_catch and opens > 0:
                pending_if_desc = ""
                guard_stack.append(("on error", "", True, brace_depth))
            else:
                pending_if_desc = ""

            brace_depth = max(0, brace_depth + opens - closes)
            while loop_depths and brace_depth <= loop_depths[-1][0]:
                loop_depths.pop()
            while guard_stack and brace_depth <= guard_stack[-1][3]:
                guard_stack.pop()

        _flush_brace_inline()
        _flush_inline_cell()

        is_endpoint = bool(re.search(r"(?:^|_)(?:onRequest(?:Get|Post|Put|Delete|Patch)?|GET|POST|PUT|DELETE|PATCH|handler)$", fname))
        is_top_main = fname in ("main", "app_main", "DOMContentLoaded", "load") or funcs[fname].get("entry") or is_endpoint
        if len(calls) >= 2 or (len(calls) == 1 and (is_top_main or not funcs.get(calls[0]["callee"], {}).get("isSynthetic"))):
            g = _build_graph_from_calls(fname, calls, funcs, lang=lang, bodies=bodies, all_src="", lang_pack=lang_pack, pre_globals=pre_globals)
            if len(g["edges"]) >= 1 or is_top_main or len(g["nodes"]) >= 1:
                graphs[fname] = g

    # Collect read-only constants (#define, top-level const UPPER_CASE, Rust pub const, Go const (...) blocks)
    brace_consts: dict[str, str] = {}
    for cm in re.finditer(r"^\s*#define\s+([A-Z][A-Z0-9_]{2,})\s+([^\n/]+)", all_src, re.M):
        brace_consts[cm.group(1)] = cm.group(2).strip()
    for cm in re.finditer(
        r"^\s*(?:export\s+|pub(?:\([^)]*\))?\s+)?(?:static\s+)?const\s+(?:(?:[A-Za-z_]\w*(?:\s*\*+)?\s+)?([A-Z][A-Z0-9_]{2,})(?:\s*:\s*[^=]+|\s+[A-Za-z_]\w*)?)\s*=\s*([^;\n]+)",
        all_src,
        re.M,
    ):
        brace_consts[cm.group(1)] = cm.group(2).strip().rstrip(";")
    # Go grouped `const ( ... )` blocks
    for cb in re.finditer(r"^\s*const\s*\(([^)]+)\)", all_src, re.M | re.S):
        for cm in re.finditer(r"^\s*([A-Z][A-Z0-9_]{2,})(?:\s+[A-Za-z_]\w*)?\s*=\s*([^\n/]+)", cb.group(1), re.M):
            brace_consts[cm.group(1)] = cm.group(2).strip()

    # If this project exposes 2+ independent HTTP endpoints (Cloudflare onRequest*, Next.js GET/POST, etc.),
    # synthesize a top-level API Router graph so every endpoint is immediately visible and drillable!
    ep_pat = re.compile(r"(?:^|_)(?:onRequest(?:Get|Post|Put|Delete|Patch)?|GET|POST|PUT|DELETE|PATCH|handler)$")
    endpoint_gids = [gid for gid in graphs if ep_pat.search(gid)]
    if len(endpoint_gids) >= 2:
        ep_nodes: list[dict[str, Any]] = []
        ep_envs: list[dict[str, Any]] = []
        ep_outs: list[dict[str, Any]] = []
        for idx, gid in enumerate(endpoint_gids):
            fmeta = funcs[gid]
            nid = f"ep{idx}_{gid}"
            trigs = fmeta.get("triggers") or []
            ep_title = trigs[0].split("·")[0].strip() if trigs else fmeta["title"]
            ep_nodes.append({
                "id": nid,
                "fn": gid,
                "kind": "block",
                "title": ep_title,
                "file": fmeta.get("file", ""),
                "group": fmeta.get("group") or "API Endpoints",
                "color": fmeta.get("color") or "blue",
                "triggers": trigs,
                "guard": "",
                "isError": False,
                "inLoop": False,
            })
            ep_envs.append({"to": nid, "label": "HTTP request → context"})
            ep_outs.append({"from": nid, "label": (fmeta.get("outs") or ["Response"])[0]})
        funcs["__routes__"] = {
            "id": "__routes__",
            "title": "API Router",
            "file": "",
            "filePath": "",
            "startLine": 1,
            "endLine": 1,
            "params": ["HTTP Request"],
            "outs": ["HTTP Response"],
            "code": "",
            "editableSource": "",
            "desc": f"Top-level HTTP API Router exposing {len(endpoint_gids)} endpoints.",
            "examples": [],
            "notes": [],
            "group": None,
            "color": None,
            "entry": False,
            "reads": [],
            "writes": [],
            "readLabels": {},
            "writeLabels": {},
            "ioDocs": {},
            "triggers": ["HTTP"],
            "metaStartLine": 1,
            "isSynthetic": True,
        }
        graphs["__routes__"] = {
            "id": "__routes__",
            "title": "API Router",
            "params": ["HTTP Request"],
            "outs": ["HTTP Response"],
            "desc": f"Top-level HTTP API Router exposing {len(endpoint_gids)} endpoints.",
            "file": "",
            "filePath": "",
            "startLine": 1,
            "endLine": 1,
            "nodes": ep_nodes,
            "stores": [],
            "edges": [],
            "envInputs": ep_envs,
            "finalOutputs": ep_outs,
        }

    _b_upper_re = re.compile(r"\b[A-Z][A-Z0-9_]{2,}\b")
    for fn in funcs.values():
        fn["isSubsystem"] = fn["id"] in graphs
        if not fn.get("isLibrary") and brace_consts:
            btxt = fn.get("code", "")
            used_c = []
            seen_c: set[str] = set()
            for cname in _b_upper_re.findall(btxt):
                if cname in brace_consts and cname not in seen_c:
                    seen_c.add(cname)
                    cval = brace_consts[cname]
                    short_v = cval if len(cval) <= 72 else cval[:69] + "..."
                    used_c.append({"name": cname, "value": short_v})
            if used_c:
                fn["constants"] = used_c

    entry = _pick_entry(funcs, graphs)
    return {"entry": entry, "functions": funcs, "graphs": graphs}


# =============================================================================
# Generic Shared Mutable State (Global State) Detection + Graph Builder
# =============================================================================
def _detect_shared_stores(
    calls: list[dict[str, Any]],
    funcs: dict[str, dict[str, Any]],
    lang: str,
    bodies: dict[str, str],
    all_src: str,
    py_globals: dict[str, str] | None = None,
    lang_pack: dict[str, Any] | None = None,
    pre_globals: dict[str, Any] | None = None,
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    """100% generic shared-state detection (zero hardcoded variable names):
    - C: any pointer parameter passed to >=2 blocks where >=1 block takes a non-const pointer,
      PLUS any file-scope `static ... g_*` global accessed by >=2 blocks.
    - JS: any argument passed to >=2 blocks where >=1 block mutates `<param>.<prop>` or declares @writes.
    - Python: any argument passed to >=2 blocks where >=1 block mutates `<param>` or declares @writes,
      PLUS any module-level uppercase global referenced/mutated by blocks.
    """
    stores: dict[str, dict[str, Any]] = {}
    py_globals = py_globals or {}

    if lang == "python":
        usage: dict[str, list[tuple[int, str, bool, bool]]] = {}
        for idx, c in enumerate(calls):
            callee = c["callee"]
            fmeta = funcs.get(callee, {})
            body = bodies.get(callee, "")
            explicit_w = set(fmeta.get("writes", []))
            explicit_r = set(fmeta.get("reads", []))
            for root, _, dst_param in c["args"]:
                if not root or root == "__const__":
                    continue
                mut_pat = rf"\b{re.escape(dst_param)}(?:\.[A-Za-z_]\w*(?:\[[^\]]+\])?\s*(?:=(?!=)|\+=|-=|\.(?:append|extend|update|clear|pop|remove|insert|add|setdefault)\()|\.(?:step|zero_grad|append|update|clear|load_state_dict)\s*\(|\[[^\]]+\]\s*=(?!=))"
                writes = (root in explicit_w) or (dst_param in explicit_w) or bool(re.search(mut_pat, body))
                reads = (root in explicit_r) or (dst_param in explicit_r) or (not writes) or bool(re.search(rf"\b{re.escape(dst_param)}(?:\s*\(|\.[A-Za-z_])", body))
                usage.setdefault(root, []).append((idx, dst_param, reads, writes))
            for o in c["outs"]:
                if o in explicit_w:
                    usage.setdefault(o, []).append((idx, o, False, True))

        for var, accesses in usage.items():
            distinct_calls = {idx for idx, _, _, _ in accesses}
            if len(distinct_calls) >= 2 and any(w for _, _, _, w in accesses):
                stores[var] = {
                    "id": f"store_{var}",
                    "var": var,
                    "title": f"Global State: {var}",
                    "kind": "store",
                    "accesses": accesses,
                }

        if py_globals:
            _up_re = re.compile(r"\b[A-Z][A-Z0-9_]{2,}\b")
            g_acc_map: dict[str, list[tuple[int, str, bool, bool]]] = {}
            for idx, c in enumerate(calls):
                callee = c["callee"]
                fmeta = funcs.get(callee, {})
                body = bodies.get(callee, "")
                w_set = set(fmeta.get("writes", []))
                r_set = set(fmeta.get("reads", []))
                cand_globals = (set(_up_re.findall(body)) | w_set | r_set) & py_globals.keys()
                for gname in cand_globals:
                    writes = (
                        gname in w_set
                        or bool(re.search(rf"\b{re.escape(gname)}(?:\[[^\]]+\])?\s*(?:=(?!=)|\+=|\.(?:append|update|clear)\()", body))
                    )
                    reads = (gname in r_set) or (not writes)
                    g_acc_map.setdefault(gname, []).append((idx, gname, reads, writes))
            for gname, g_accesses in g_acc_map.items():
                if any(w for _, _, _, w in g_accesses):
                    stores[gname] = {
                        "id": f"store_{gname}",
                        "var": gname,
                        "title": f"Global: {gname}",
                        "kind": "store",
                        "accesses": g_accesses,
                    }
        return stores, set(stores.keys())

    # C and JS generic shared mutable object/pointer detection
    usage = {}
    for idx, c in enumerate(calls):
        callee = c["callee"]
        fmeta = funcs.get(callee, {})
        params = fmeta.get("params", [])
        body = bodies.get(callee, "")
        explicit_w = set(fmeta.get("writes", []))
        explicit_r = set(fmeta.get("reads", []))
        for a_idx, (root, _, dst_param) in enumerate(c["args"]):
            if not root or root == "__const__":
                continue
            p_decl = params[a_idx] if a_idx < len(params) else ""
            if lang_pack and lang_pack.get("mutParamPattern"):
                mut_pat = lang_pack["mutParamPattern"]
                writes = (root in explicit_w) or (dst_param in explicit_w) or bool(re.search(mut_pat, p_decl))
                # Record value-passed reads too (e.g. Go `formatSummary(*state)`); store promotion still requires >=1 write
                reads = (root in explicit_r) or True
            elif lang == "c":
                is_ptr_or_ref = ("*" in p_decl) or ("&" in p_decl) or ("shared_ptr" in p_decl) or ("unique_ptr" in p_decl)
                is_const = bool(re.match(r"^\s*const\b", p_decl))
                # Also detect body-level pointer/ref mutations (essential for inline blocks & synthetic cells without type decls)
                c_body_mut = bool(
                    dst_param and re.search(
                        rf"(?:\*{re.escape(dst_param)}\s*(?:=(?!=)|\+=|-=|\+\+|--)|(?:\+\+|--)\s*\(\s*\*{re.escape(dst_param)}\s*\)|\b{re.escape(dst_param)}(?:->|\.)[A-Za-z_]\w*(?:\[[^\]]+\])?\s*(?:=(?!=)|\+=|-=|\|=|&=|\+\+|--)|\b{re.escape(dst_param)}\[[^\]]+\]\s*(?:=(?!=)|\+=|-=|\+\+|--)|memset\s*\(\s*{re.escape(dst_param)}\b)",
                        body,
                    )
                )
                writes = (root in explicit_w) or (dst_param in explicit_w) or (not is_const and is_ptr_or_ref) or c_body_mut
                is_init = callee.endswith("_init") or "init_game" in callee
                reads = (root in explicit_r) or is_const or (not is_init) or (not writes)
            else:
                writes = (root in explicit_w) or (dst_param in explicit_w) or _js_body_mutates_param(body, dst_param)
                # O(1) lookup for JS wrapper calling a mutating sub-function with dst_param
                if not writes and dst_param and pre_globals and pre_globals.get("js_mut_p0"):
                    mut_set = pre_globals["js_mut_p0"]
                    for called_sub in re.findall(rf"\b([A-Za-z_]\w*)\s*\(\s*{re.escape(dst_param)}\b", body):
                        if called_sub != callee and called_sub in mut_set:
                            writes = True
                            break
                reads = True
            usage.setdefault(root, []).append((idx, dst_param, reads, writes))

    for var, accesses in usage.items():
        distinct_calls = {idx for idx, _, _, _ in accesses}
        if len(distinct_calls) >= 2 and any(w for _, _, _, w in accesses):
            stores[var] = {
                "id": f"store_{var}",
                "var": var,
                "title": f"Global State: {var}",
                "kind": "store",
                "accesses": accesses,
            }

    if lang == "javascript":
        js_obj_set = (pre_globals or {}).get("js_obj") or set()
        js_let_set = (pre_globals or {}).get("js_let") or set()
        _id_re = re.compile(r"\b[a-z][A-Za-z0-9_]*\b")
        if js_obj_set:
            obj_acc: dict[str, list[tuple[int, str, bool, bool]]] = {}
            for idx, c in enumerate(calls):
                body = bodies.get(c["callee"], "")
                cands = set(_id_re.findall(body)) & js_obj_set
                for gname in cands:
                    if gname in stores:
                        continue
                    has_dot = bool(re.search(rf"\b{re.escape(gname)}\.", body))
                    has_destr = bool(re.search(rf"=\s*{re.escape(gname)}\b", body))
                    if has_dot or has_destr:
                        writes = _js_body_mutates_param(body, gname)
                        reads = has_destr or bool(re.search(rf"\b{re.escape(gname)}\.[A-Za-z_]\w*(?!\s*=(?!=))", body)) or not writes
                        obj_acc.setdefault(gname, []).append((idx, gname, reads, writes))
            for gname, g_accesses in obj_acc.items():
                if any(w for _, _, _, w in g_accesses):
                    stores[gname] = {
                        "id": f"store_{gname}",
                        "var": gname,
                        "title": f"Global State: {gname}",
                        "kind": "store",
                        "accesses": g_accesses,
                    }
        if js_let_set:
            let_acc: dict[str, list[tuple[int, str, bool, bool]]] = {}
            for idx, c in enumerate(calls):
                body = bodies.get(c["callee"], "")
                cands = set(_id_re.findall(body)) & js_let_set
                for gname in cands:
                    if gname in stores:
                        continue
                    writes = bool(re.search(rf"\b{re.escape(gname)}\s*(?:=(?!=)|\+=|-=|\+\+|--)", body))
                    reads = bool(re.search(rf"\b{re.escape(gname)}\b(?!\s*=(?!=))", body)) or not writes
                    let_acc.setdefault(gname, []).append((idx, gname, reads, writes))
            for gname, g_accesses in let_acc.items():
                if len(g_accesses) >= 2 and any(w for _, _, _, w in g_accesses):
                    stores[gname] = {
                        "id": f"store_{gname}",
                        "var": gname,
                        "title": f"Global State: {gname}",
                        "kind": "store",
                        "accesses": g_accesses,
                    }

    if lang == "c":
        c_globs = (pre_globals or {}).get("c_globs") or {}
        if c_globs:
            _cid_re = re.compile(r"\b[a-z_][A-Za-z0-9_]*\b")
            c_acc: dict[str, list[tuple[int, str, bool, bool]]] = {}
            for idx, c in enumerate(calls):
                body = bodies.get(c["callee"], "")
                cands = set(_cid_re.findall(body)) & c_globs.keys()
                for gname in cands:
                    if gname in stores:
                        continue
                    writes = bool(re.search(
                        rf"(?:memset\s*\(\s*{re.escape(gname)}|\*{re.escape(gname)}\s*(?:=(?!=)|\+=|-=|\+\+|--)|\b{re.escape(gname)}(?:(?:->|\.)[A-Za-z_]\w*|\[[^\]]+\])?\s*(?:=(?!=)|\+=|-=|\|=|&=|\+\+|--))",
                        body,
                    ))
                    body_no_lhs = re.sub(rf"\b{re.escape(gname)}(?:(?:->|\.)[A-Za-z_]\w*|\[[^\]]+\])?\s*=(?!=)", "", body)
                    reads = bool(re.search(rf"\b{re.escape(gname)}\b", body_no_lhs)) or not writes
                    c_acc.setdefault(gname, []).append((idx, gname, reads, writes))
            for gname, g_accesses in c_acc.items():
                if len(g_accesses) >= 2 and any(w for _, _, _, w in g_accesses):
                    stores[gname] = {
                        "id": f"store_{gname}",
                        "var": gname,
                        "title": f"Global: {gname}",
                        "typeHint": c_globs[gname],
                        "kind": "store",
                        "accesses": g_accesses,
                    }

    return stores, set(stores.keys())


def _smart_store_action(callee: str, var: str, role: str, dst_param: str = "") -> str:
    return f"write {var}" if role == "write" else f"read {var}"


def _build_graph_from_calls(
    parent_fn: str,
    calls: list[dict[str, Any]],
    funcs: dict[str, dict[str, Any]],
    lang: str = "python",
    bodies: dict[str, str] | None = None,
    all_src: str = "",
    py_globals: dict[str, str] | None = None,
    lang_pack: dict[str, Any] | None = None,
    pre_globals: dict[str, Any] | None = None,
) -> dict[str, Any]:
    bodies = bodies or {}
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    env_inputs: list[dict[str, Any]] = []
    final_outputs: list[dict[str, Any]] = []

    stores_map, store_vars = _detect_shared_stores(calls, funcs, lang, bodies, all_src, py_globals=py_globals, lang_pack=lang_pack, pre_globals=pre_globals)

    producers: dict[str, tuple[str, str]] = {}
    loop_producers: dict[str, tuple[str, str]] = {}
    used_outputs: set[tuple[str, str]] = set()
    parent_param_names = {_clean_param_name(p, lang=lang) for p in funcs.get(parent_fn, {}).get("params", [])}

    # Merge repeated non-chained calls to the same function into 1 block (keep separate only if chained: x2 = f(x1))
    callee_to_nid: dict[str, str] = {}
    call_to_nid: dict[int, str] = {}
    seen_edges: set[tuple[str, str, str, bool, bool]] = set()
    seen_env: set[tuple[str, str]] = set()
    seen_final: set[tuple[str, str]] = set()

    # Pre-pass: assign canonical node IDs for loop producers
    sim_producers: dict[str, str] = {}
    for idx, c in enumerate(calls):
        callee = c["callee"]
        prev_nid = callee_to_nid.get(callee)
        chained_from_self = bool(prev_nid and any(sim_producers.get(root) == prev_nid for root, _, _ in c["args"]))
        if prev_nid and not chained_from_self:
            nid = prev_nid
        else:
            nid = f"n{idx}_{callee}"
            callee_to_nid[callee] = nid
        call_to_nid[idx] = nid
        fn_outs = funcs.get(callee, {}).get("outs", [])
        for o_idx, o in enumerate(c["outs"]):
            if o in store_vars:
                continue
            sim_producers[o] = nid
            if c["inLoop"]:
                src_port = fn_outs[o_idx] if o_idx < len(fn_outs) else o
                loop_producers[o] = (nid, src_port)

    created_nids: set[str] = set()
    for idx, c in enumerate(calls):
        callee = c["callee"]
        nid = call_to_nid[idx]
        fn_meta = funcs.get(callee, {})
        fn_outs = fn_meta.get("outs", [])

        # Resolve `if` guard source: Global State -> Enable wire, Upstream Block -> Enable wire, Env param -> labeled badge, trivial local null check -> omit
        raw_guard = c.get("guard", "")
        guard_root = c.get("guardRoot", "")
        is_err = bool(c.get("isError", False))
        node_guard = ""
        if is_err:
            node_guard = raw_guard
        elif raw_guard:
            if guard_root in store_vars:
                ekey = (stores_map[guard_root]["id"], nid, raw_guard, False, True)
                if ekey not in seen_edges:
                    seen_edges.add(ekey)
                    edges.append({
                        "from": stores_map[guard_root]["id"],
                        "to": nid,
                        "label": raw_guard,
                        "enableEdge": True,
                        "sourceLabel": guard_root,
                        "feedback": False,
                    })
            elif guard_root in producers:
                src_id = producers[guard_root][0]
                ekey = (src_id, nid, raw_guard, False, True)
                if src_id != nid and ekey not in seen_edges:
                    seen_edges.add(ekey)
                    edges.append({
                        "from": src_id,
                        "to": nid,
                        "label": raw_guard,
                        "enableEdge": True,
                        "sourceLabel": guard_root,
                        "feedback": False,
                    })
            elif guard_root in callee_to_nid:
                src_id = callee_to_nid[guard_root]
                ekey = (src_id, nid, raw_guard, False, True)
                if src_id != nid and ekey not in seen_edges:
                    seen_edges.add(ekey)
                    edges.append({
                        "from": src_id,
                        "to": nid,
                        "label": raw_guard,
                        "enableEdge": True,
                        "sourceLabel": guard_root,
                        "feedback": False,
                    })
            elif guard_root in parent_param_names:
                node_guard = f"{raw_guard} (env)"
            else:
                node_guard = raw_guard

        if nid not in created_nids:
            created_nids.add(nid)
            nodes.append({
                "id": nid,
                "fn": callee,
                "kind": "block",
                "title": fn_meta.get("title", _pretty_title(callee)),
                "file": fn_meta.get("file", ""),
                "group": fn_meta.get("group"),
                "color": fn_meta.get("color"),
                "triggers": fn_meta.get("triggers", []),
                "guard": node_guard,
                "isError": is_err,
                "inLoop": c["inLoop"],
                "loopHeader": c.get("loopHeader", ""),
                "stepOrder": len(nodes) + 1,
                "isInline": bool(fn_meta.get("isInline")),
            })

        for root, expr_label, dst_param in c["args"]:
            if not root or root in store_vars:
                continue
            if root in producers:
                src, src_port = producers[root]
                src_display = src_port
                if "." in expr_label:
                    field_suffix = expr_label.split(".", 1)[1]
                    src_display = f"{src_port}.{field_suffix}"
                wire_lbl = f"{src_display} → {dst_param}" if dst_param else src_display
                ekey = (src, nid, wire_lbl, False, False)
                if src != nid and ekey not in seen_edges:
                    seen_edges.add(ekey)
                    edges.append({"from": src, "to": nid, "label": wire_lbl, "feedback": False})
                    used_outputs.add((src, root))
            elif c["inLoop"] and root in loop_producers and loop_producers[root][0] != nid:
                src, src_port = loop_producers[root]
                wire_lbl = f"{src_port} → {dst_param} (next tick)" if dst_param else f"{src_port} (next tick)"
                ekey = (src, nid, wire_lbl, True, False)
                if ekey not in seen_edges:
                    seen_edges.add(ekey)
                    edges.append({"from": src, "to": nid, "label": wire_lbl, "feedback": True})
                    used_outputs.add((src, root))
            else:
                # Keep declared subsystem IN parameters (so top-bar IN vars trace into the diagram)
                # and plain numeric literals; drop unresolved local variables/expressions.
                parent_params_raw = funcs.get(parent_fn, {}).get("params", [])
                parent_param_names = {
                    p.split("=")[0].split(":")[0].strip().lstrip("*&")
                    for p in parent_params_raw
                }
                expr_clean = (expr_label or "").strip()
                is_plain_num = bool(re.match(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[fFlLuU]*$|^0[xXbB][0-9a-fA-F]+[uUlL]*$", expr_clean))
                is_scope_in = root in parent_param_names
                if is_plain_num or is_scope_in:
                    env_lbl = f"{expr_clean} → {dst_param}" if (dst_param and dst_param != expr_clean) else expr_clean
                    if (nid, env_lbl) not in seen_env:
                        seen_env.add((nid, env_lbl))
                        env_inputs.append({"to": nid, "label": env_lbl})

        if c["inLoop"]:
            for o_idx, o in enumerate(c["outs"]):
                if o in store_vars:
                    continue
                matching = [dst_p for r, _, dst_p in c["args"] if r == o]
                if matching:
                    src_port = fn_outs[o_idx] if o_idx < len(fn_outs) else o
                    fb_lbl = f"{src_port} → {matching[0]} (feedback)"
                    ekey = (nid, nid, fb_lbl, True, False)
                    if ekey not in seen_edges:
                        seen_edges.add(ekey)
                        edges.append({"from": nid, "to": nid, "label": fb_lbl, "feedback": True})
                        used_outputs.add((nid, o))
            for fb_src, fb_dst in c.get("loopFeedbacks", []):
                if fb_src in store_vars:
                    continue
                fb_lbl = f"{fb_src} → {fb_dst} (next tick)"
                ekey = (nid, nid, fb_lbl, True, False)
                if ekey not in seen_edges:
                    seen_edges.add(ekey)
                    edges.append({"from": nid, "to": nid, "label": fb_lbl, "feedback": True})
                    used_outputs.add((nid, fb_src))

        for o_idx, o in enumerate(c["outs"]):
            if o in store_vars:
                continue
            src_port = fn_outs[o_idx] if o_idx < len(fn_outs) else o
            producers[o] = (nid, src_port)

    # Track which (nid, src_port) outputs are already consumed by downstream forward/feedback/enable wires
    consumed_ports: set[tuple[str, str]] = set()
    for e in edges:
        if e.get("storeRole"):
            continue
        src_part = e["label"].split("→")[0].strip().split(".")[0].strip()
        consumed_ports.add((e["from"], src_part))

    # Also treat variables referenced in early-return/guard checks (`if (!ok) return;`, `if elapsed_us < period_us:`) as consumed locally
    parent_body_txt = funcs.get(parent_fn, {}).get("code", "")
    guard_checked_vars: set[str] = set()
    if parent_body_txt:
        for gm in re.finditer(r"\bif\s*\(([^)\n]{1,80})\)|\bif\s+([^:\n]{1,80}):", parent_body_txt):
            cond_txt = gm.group(1) or gm.group(2) or ""
            for ident in re.findall(r"\b([A-Za-z_]\w*)\b", cond_txt):
                if ident not in ("not", "and", "or", "in", "is", "True", "False", "None", "null", "true", "false"):
                    guard_checked_vars.add(ident)

    # Only emit green finalOutput arrows for values actually returned by parent_fn
    # (matching the top-bar OUT pills — never turn intermediate local variables into bogus exit arrows).
    parent_outs_raw = funcs.get(parent_fn, {}).get("outs", [])
    scope_return_vars: set[str] = {
        o.split(":")[0].strip()
        for o in parent_outs_raw
        if o and o.split(":")[0].strip().lower() not in ("void", "none", "")
    }
    if parent_body_txt:
        for rm in re.finditer(r"\breturn\s+([^;\n}]+)", parent_body_txt):
            ret_expr = rm.group(1).strip()
            if not ret_expr or ret_expr.lower() in ("none", "null", "undefined", "true", "false"):
                continue
            for ident in re.findall(r"\b([A-Za-z_]\w*)\b", ret_expr):
                if ident not in ("return", "new", "await", "True", "False", "None", "null", "true", "false", "const", "let", "var"):
                    scope_return_vars.add(ident)

    if scope_return_vars:
        for idx, c in enumerate(calls):
            nid = call_to_nid[idx]
            fn_outs = funcs.get(c["callee"], {}).get("outs", [])
            for o_idx, o in enumerate(c["outs"]):
                if o in store_vars or o in guard_checked_vars:
                    continue
                src_port = fn_outs[o_idx] if o_idx < len(fn_outs) else o
                if o not in scope_return_vars and src_port not in scope_return_vars:
                    continue
                if (nid, o) not in used_outputs and (nid, src_port) not in consumed_ports:
                    if (nid, src_port) not in seen_final:
                        seen_final.add((nid, src_port))
                        final_outputs.append({"from": nid, "label": src_port})
            for out_name in fn_outs:
                if out_name in store_vars or out_name not in scope_return_vars:
                    continue
                if any(o in guard_checked_vars for o in c["outs"]):
                    continue
                if (nid, out_name) not in consumed_ports and (nid, out_name) not in seen_final:
                    seen_final.add((nid, out_name))
                    final_outputs.append({"from": nid, "label": out_name})

    store_nodes: list[dict[str, Any]] = []
    for var, st in stores_map.items():
        sid = st["id"]
        store_nodes.append({
            "id": sid,
            "var": var,
            "kind": "store",
            "title": st["title"],
            "typeHint": st.get("typeHint", ""),
        })
        seen_store_edges: set[tuple[str, str, str]] = set()
        for call_idx, dst_param, reads, writes in st["accesses"]:
            callee_name = calls[call_idx]["callee"]
            bnid = call_to_nid[call_idx]
            fmeta = funcs.get(callee_name, {})
            if writes and (bnid, sid, "write") not in seen_store_edges:
                w_lbl = f"write {var}"
                edges.append({
                    "from": bnid, "to": sid, "label": w_lbl, "storeVar": var, "storeRole": "write", "feedback": False,
                })
                seen_store_edges.add((bnid, sid, "write"))
            if reads and (sid, bnid, "read") not in seen_store_edges:
                r_lbl = f"read {var}"
                edges.append({
                    "from": sid, "to": bnid, "label": r_lbl, "storeVar": var, "storeRole": "read", "feedback": False,
                })
                seen_store_edges.add((sid, bnid, "read"))

    pmeta = funcs[parent_fn]
    return {
        "id": parent_fn,
        "title": pmeta["title"],
        "params": pmeta.get("params", []),
        "outs": pmeta.get("outs", []),
        "desc": pmeta.get("desc", ""),
        "file": pmeta.get("file", ""),
        "filePath": pmeta.get("filePath", ""),
        "startLine": pmeta.get("startLine", 1),
        "endLine": pmeta.get("endLine", 1),
        "nodes": nodes,
        "stores": store_nodes,
        "edges": edges,
        "envInputs": env_inputs,
        "finalOutputs": final_outputs,
    }


def _pick_entry(funcs: dict[str, dict[str, Any]], graphs: dict[str, dict[str, Any]]) -> str:
    if "__routes__" in graphs:
        return "__routes__"
    # If __main__ / main wraps the @entry function, start from main so the user sees the call-site inputs & outputs into @entry
    entry_ids = {fn["id"] for fn in funcs.values() if fn.get("entry")}
    for m_id in ("__main__", "main", "app_main"):
        if m_id in graphs:
            called = {n["fn"] for n in graphs[m_id].get("nodes", [])}
            if not entry_ids or (called & entry_ids):
                return m_id
    for fn in funcs.values():
        if fn.get("entry") and fn["id"] in graphs:
            return fn["id"]
    if graphs:
        return next(iter(graphs.keys()))
    return next(iter(funcs.keys())) if funcs else ""


# =============================================================================
# 100% Generic Schema Extraction (AST structs, dicts, classes + @in/@out comments)
# =============================================================================
def _extract_schemas(files: list[dict[str, str]], lang: str, res: dict[str, Any], lang_pack: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    schemas: dict[str, dict[str, Any]] = {}
    all_src = "\n".join(f["content"] for f in files)

    if lang_pack and lang_pack.get("structPattern"):
        for sm in re.finditer(lang_pack["structPattern"], all_src, re.S):
            sname = sm.group(1)
            body_txt = sm.group(2) if sm.lastindex and sm.lastindex >= 2 else ""
            fields = []
            for line in body_txt.splitlines():
                line = line.strip().rstrip(",;")
                if not line or line.startswith("//"):
                    continue
                if ":" in line:
                    k, v = line.split(":", 1)
                    fields.append({"name": re.sub(r"^pub\s+", "", k.strip()), "value": v.strip()})
                else:
                    parts = line.split(None, 1)
                    if len(parts) == 2:
                        fields.append({"name": parts[0], "value": parts[1]})
            schemas[sname] = {"type": f"struct {sname}", "fields": fields}
            # Bind variables typed with this struct (e.g. `state: &mut GameState` or `s *GameState`), skipping keywords
            _kw_skip = {
                "struct", "type", "pub", "fn", "func", "return", "new", "const", "let", "mut", "var",
                "if", "for", "while", "else", "match", "impl", "trait", "enum", "class", "interface", "package",
            }
            for vm in re.finditer(rf"\b([A-Za-z_]\w*)\s*(?::\s*|\s+)(?:&mut\s+|&\s*|\*)?{re.escape(sname)}\b", all_src):
                vname = vm.group(1)
                if vname not in _kw_skip and vname not in schemas:
                    schemas[vname] = {**schemas[sname], "isAlias": True}

    if lang == "python":
        # 1. Module-level dict globals (e.g. TRAIN_HISTORY = {...})
        for gm in re.finditer(r"^([A-Z][A-Z0-9_]{2,})\s*=\s*\{([^}]+)\}", all_src, re.M | re.S):
            gname = gm.group(1)
            fields = [{"name": fm.group(1), "value": fm.group(2).strip()} for fm in re.finditer(r'"([A-Za-z_]\w*)"\s*:\s*([^,\n]+)', gm.group(2))]
            schemas[gname] = {"type": f"global dict ({gname})", "fields": fields}

        # 2. Class definitions (self.<attr> = ...) mapped to any var of that class type
        class_attrs = res.get("_classAttrs", {})
        var_cls = res.get("_varClassTypes", {})
        for cls_name, attrs in class_attrs.items():
            info = {
                "type": f"class {cls_name}",
                "fields": [{"name": k, "value": v} for k, v in attrs.items()],
            }
            schemas[cls_name] = info
            for vname, vcls in var_cls.items():
                if vcls == cls_name and vname not in schemas:
                    schemas[vname] = {**info, "isAlias": True}

        # 3. Any named dict assigned right before return (`var = { ... }; return var`)
        for dm in re.finditer(r"([A-Za-z_]\w*)\s*=\s*\{([^}]+)\}\s*\n\s*return\s+\1\b", all_src, re.S):
            vname = dm.group(1)
            fields = [{"name": fm.group(1), "value": fm.group(2).strip()} for fm in re.finditer(r'"([A-Za-z_]\w*)"\s*:\s*([^,\n]+)', dm.group(2))]
            if fields:
                schemas[vname] = {"type": f"dict ({vname})", "fields": fields}

    elif lang == "javascript":
        # Extract fields from JS object literals: both single-line `{ a: 1, b: 2 }` and multi-line `{ ... }`
        def _parse_js_obj_fields(obj_body: str) -> list[dict[str, str]]:
            fields: list[dict[str, str]] = []
            # Strip single-line comments first
            cleaned = re.sub(r"//[^\n]*", "", obj_body)
            for item in _split_args(cleaned):
                clean = item.strip().rstrip(",")
                if not clean:
                    continue
                if ":" in clean:
                    k, v = clean.split(":", 1)
                    k = k.strip()
                    if re.match(r"^[A-Za-z_$]\w*$", k):
                        fields.append({"name": k, "value": v.strip()})
                elif re.match(r"^[A-Za-z_$]\w*$", clean):
                    fields.append({"name": clean, "value": clean})
            return fields

        # Top-level JS state objects (e.g. `const state = { ... }`)
        for gm in re.finditer(r"^(?:export\s+)?(?:const|let|var)\s+([a-z][A-Za-z0-9_]*)\s*=\s*\{", all_src, re.M):
            gname = gm.group(1)
            open_pos = gm.end() - 1
            close_pos = _find_brace_block(all_src, open_pos)
            if close_pos > open_pos:
                fields = _parse_js_obj_fields(all_src[open_pos + 1 : close_pos])
                if len(fields) >= 2 and gname not in schemas:
                    schemas[gname] = {"type": f"Object ({gname})", "fields": fields}

        for fn_name, fn_meta in res.get("functions", {}).items():
            if fn_meta.get("isSynthetic"):
                continue
            code = fn_meta.get("code", "")
            for om in re.finditer(r"(?:(?:const|let|var)\s+([A-Za-z_]\w*)\s*=\s*|(return)\s*)\{", code):
                vname = om.group(1) or ""
                is_ret = bool(om.group(2))
                open_pos = om.end() - 1
                close_pos = _find_brace_block(code, open_pos)
                if close_pos <= open_pos:
                    continue
                fields = _parse_js_obj_fields(code[open_pos + 1 : close_pos])
                if len(fields) >= 3:
                    label_type = f"Object ({vname})" if vname else f"Object (from {fn_name})"
                    info = {"type": label_type, "fields": fields}
                    if vname:
                        schemas[vname] = info
                    is_returned_var = bool(vname and re.search(rf"\breturn\s+{re.escape(vname)}\b", code))
                    if is_ret or is_returned_var:
                        schemas[fn_name] = info
                        for out_name in fn_meta.get("outs", []):
                            schemas[out_name] = info

    else:  # C: auto-parse every typedef struct / struct / typedef enum and bind to matching variable types
        type_schemas: dict[str, dict[str, Any]] = {}
        for sm in re.finditer(r"typedef\s+struct(?:\s+[A-Za-z_]\w*)?\s*\{([^}]+)\}\s*([A-Za-z_]\w*)\s*;", all_src, re.S):
            sname = sm.group(2)
            body_clean = re.sub(r"/\*.*?\*/", "", sm.group(1), flags=re.S)
            body_clean = re.sub(r"//[^\n]*", "", body_clean)
            fields = []
            for decl in body_clean.split(";"):
                decl = decl.strip()
                if not decl:
                    continue
                parts = decl.rsplit(None, 1)
                if len(parts) == 2:
                    fields.append({"name": parts[1].lstrip("*"), "value": parts[0]})
            type_schemas[sname] = {"type": f"struct {sname}", "fields": fields}
            schemas[sname] = type_schemas[sname]

        for em in re.finditer(r"typedef\s+enum(?:\s+[A-Za-z_]\w*)?\s*\{([^}]+)\}\s*([A-Za-z_]\w*)\s*;", all_src, re.S):
            ename = em.group(2)
            vals = [v.strip() for v in em.group(1).split(",") if v.strip()]
            enum_fields = [{"name": v.split("=")[0].strip(), "value": v.strip()} for v in vals]
            type_schemas[ename] = {"type": f"enum {ename}", "fields": enum_fields}
            schemas[ename] = type_schemas[ename]

        # Automatically bind any variable/param declared with a known typedef type (`SnakeGame *g`, `SnakeState game`)
        for tname, tinfo in type_schemas.items():
            for vm in re.finditer(rf"\b(?:const\s+)?{re.escape(tname)}\s*\*?\s*([A-Za-z_]\w*)\b", all_src):
                vname = vm.group(1)
                if vname not in schemas:
                    schemas[vname] = {**tinfo, "isAlias": True}

        # Bind static mutable C globals (e.g. static uint8_t g_oled_fb[OLED_FB_SIZE])
        for gm in re.finditer(r"^\s*static\s+(?!const\b)([A-Za-z0-9_ \t\*]+?)\s+([a-z_][A-Za-z0-9_]*)(\[[^\]]+\])?\s*(?:=|;)", all_src, re.M):
            gtype = (gm.group(1).strip() + (gm.group(3) or "")).strip()
            gname = gm.group(2).strip()
            if gname not in schemas:
                schemas[gname] = {"type": gtype, "fields": [{"name": gname, "value": f"file-scope static global ({gtype})"}]}

    # Merge @in / @out type & description comments (highest priority for documented signals)
    for fn in res.get("functions", {}).values():
        for sig_name, info in fn.get("ioDocs", {}).items():
            if sig_name not in schemas:
                schemas[sig_name] = {
                    "type": info["type"],
                    "fields": [{"value": info["desc"]}] if info.get("desc") else [],
                }
            elif info.get("desc") and not schemas[sig_name].get("fields"):
                schemas[sig_name]["fields"] = [{"value": info["desc"]}]

    return schemas


def _schemas_by_file(
    files: list[dict[str, str]], lang: str, res: dict[str, Any], lang_pack: dict[str, Any] | None = None
) -> dict[str, dict[str, dict[str, Any]]]:
    """Named-field schemas of each file on its own, so same-named types in two files both survive."""
    funcs_by_file: dict[str, dict[str, Any]] = {}
    for fid, fn in res.get("functions", {}).items():
        funcs_by_file.setdefault(fn.get("filePath") or fn.get("file", ""), {})[fid] = fn
    attrs_by_file: dict[str, dict[str, Any]] = {}
    for (fkey, cls_name), attrs in res.get("_classAttrsByFile", {}).items():
        attrs_by_file.setdefault(fkey, {})[cls_name] = attrs
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for f in files:
        fkey = f.get("path") or f["name"]
        own = {"functions": funcs_by_file.get(fkey, {}), "_classAttrs": attrs_by_file.get(fkey, {})}
        seen: set[int] = set()
        for sname, info in _rich_schemas(_extract_schemas([f], lang, own, lang_pack=lang_pack)).items():
            # A JS object is registered under its variable, function and output names: list it once
            if id(info) not in seen:
                seen.add(id(info))
                out.setdefault(fkey, {})[sname] = info
    return out


def _rich_schemas(schemas: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Schemas worth listing in the skeleton: real definitions with named fields."""
    return {
        k: v for k, v in schemas.items()
        if not v.get("isAlias") and v.get("fields") and any(f.get("name") for f in v["fields"])
    }


def _synthesize_pubsub_graph(files: list[dict[str, str]], res: dict[str, Any]) -> bool:
    """Synthesizes a top-level `__pubsub__` (ROS / EventBus Node-Topic Graph) connecting
    publishers to subscribers via named topics (from ROS 1/2 Python/C++, EventBus emit/on, or @pub/@sub tags).
    """
    funcs = res.get("functions", {})
    graphs = res.get("graphs", {})
    pubs_by_topic: dict[str, list[tuple[str, str]]] = {}   # topic -> [(fn_id, msg_type)]
    subs_by_topic: dict[str, list[tuple[str, str]]] = {}   # topic -> [(fn_id, msg_type)]

    # 1. Explicit @pub / @sub comments
    for fid, fm in funcs.items():
        if fm.get("isSynthetic") or fm.get("isLibrary"):
            continue
        for p in fm.get("pubs", []):
            pubs_by_topic.setdefault(p["topic"], []).append((fid, p.get("type", "")))
        for s in fm.get("subs", []):
            subs_by_topic.setdefault(s["topic"], []).append((fid, s.get("type", "")))

    # 2. Auto-detect ROS 2 / ROS 1 / EventBus publishers, subscribers, and timers in code
    # Map class-level `self.pub_var = create_publisher(Msg, '/topic', ...)` -> (cls, pub_var) -> (topic, msg)
    pub_vars: dict[tuple[str, str], tuple[str, str]] = {}
    for fid, fm in funcs.items():
        if fm.get("isSynthetic") or fm.get("isLibrary"):
            continue
        code = fm.get("code", "")
        cls_name = fm.get("className") or ""
        # ROS 2 Python: `self.foo = self.create_publisher(MsgType, '/topic', 10)`
        for m in re.finditer(r"self\.([A-Za-z_]\w*)\s*=\s*self\.create_publisher\s*\(\s*([A-Za-z_][\w.]*)\s*,\s*['\"]([^'\"]+)['\"]", code):
            pub_vars[(cls_name, m.group(1))] = (m.group(3), m.group(2))
        # ROS 2 C++: `foo_ = this->create_publisher<MsgType>("/topic", 10)`
        for m in re.finditer(r"([A-Za-z_]\w*)\s*=\s*(?:this->)?create_publisher\s*<\s*([^>]+)\s*>\s*\(\s*\"([^\"]+)\"", code):
            pub_vars[(cls_name, m.group(1))] = (m.group(3), m.group(2).split("::")[-1])
        # ROS 1 Python: `self.foo = rospy.Publisher('/topic', MsgType, ...)`
        for m in re.finditer(r"(?:self\.)?([A-Za-z_]\w*)\s*=\s*rospy\.Publisher\s*\(\s*['\"]([^'\"]+)['\"]\s*,\s*([A-Za-z_][\w.]*)", code):
            pub_vars[(cls_name, m.group(1))] = (m.group(2), m.group(3))
        # ROS 2 Python subscription: `self.create_subscription(MsgType, '/topic', self.cb, 10)`
        for m in re.finditer(r"create_subscription\s*\(\s*([A-Za-z_][\w.]*)\s*,\s*['\"]([^'\"]+)['\"]\s*,\s*(?:self\.)?([A-Za-z_]\w*)", code):
            cb_id = f"{cls_name}.{m.group(3)}" if (cls_name and f"{cls_name}.{m.group(3)}" in funcs) else m.group(3)
            if cb_id in funcs:
                subs_by_topic.setdefault(m.group(2), []).append((cb_id, m.group(1)))
        # ROS 2 C++ subscription: `create_subscription<MsgType>("/topic", 10, std::bind(&Cls::cb, ...))` or callback name
        for m in re.finditer(r"create_subscription\s*<\s*([^>]+)\s*>\s*\(\s*\"([^\"]+)\"[^;]*?(?:&[A-Za-z_]\w*::([A-Za-z_]\w*)|,\s*([A-Za-z_]\w*)\s*\))", code):
            cb_raw = m.group(3) or m.group(4) or ""
            cb_id = next((k for k in funcs if k == cb_raw or k.endswith(f"::{cb_raw}") or k.endswith(f".{cb_raw}")), "")
            if cb_id:
                subs_by_topic.setdefault(m.group(2), []).append((cb_id, m.group(1).split("::")[-1]))
        # ROS 1 Python subscriber: `rospy.Subscriber('/topic', MsgType, callback)`
        for m in re.finditer(r"rospy\.Subscriber\s*\(\s*['\"]([^'\"]+)['\"]\s*,\s*([A-Za-z_][\w.]*)\s*,\s*(?:self\.)?([A-Za-z_]\w*)", code):
            cb_id = f"{cls_name}.{m.group(3)}" if (cls_name and f"{cls_name}.{m.group(3)}" in funcs) else m.group(3)
            if cb_id in funcs:
                subs_by_topic.setdefault(m.group(1), []).append((cb_id, m.group(2)))
        # ROS 2 timer: `create_timer(0.05, self.cb)` -> add trigger badge to callback
        for m in re.finditer(r"create_timer\s*\(\s*([0-9.]+)\s*,\s*(?:self\.)?([A-Za-z_]\w*)", code):
            cb_id = f"{cls_name}.{m.group(2)}" if (cls_name and f"{cls_name}.{m.group(2)}" in funcs) else m.group(2)
            if cb_id in funcs:
                try:
                    ms = int(round(float(m.group(1)) * 1000))
                    trig = f"{ms}ms ROS timer"
                except Exception:
                    trig = f"{m.group(1)}s ROS timer"
                if trig not in funcs[cb_id].get("triggers", []):
                    funcs[cb_id].setdefault("triggers", []).append(trig)
        # Generic EventBus / MQTT: `.emit("topic", ...)` / `.publish("topic", ...)` / `.on("topic", cb)`
        for m in re.finditer(r"\.(?:emit|publish)\s*\(\s*['\"]([^'\"]+)['\"]", code):
            pubs_by_topic.setdefault(m.group(1), []).append((fid, ""))
        for m in re.finditer(r"\.(?:on|subscribe)\s*\(\s*['\"]([^'\"]+)['\"]\s*,\s*(?:this\.)?([A-Za-z_]\w*)", code):
            if m.group(2) in funcs:
                subs_by_topic.setdefault(m.group(1), []).append((m.group(2), ""))

    # Resolve `self.<pub_var>.publish(...)` or `<pub_var>->publish(...)` calls inside methods/functions
    for fid, fm in funcs.items():
        if fm.get("isSynthetic") or fm.get("isLibrary"):
            continue
        code = fm.get("code", "")
        cls_name = fm.get("className") or ""
        for (p_cls, p_var), (topic, mtype) in pub_vars.items():
            if p_cls and cls_name and p_cls != cls_name:
                continue
            if re.search(rf"\b{re.escape(p_var)}(?:\.|->)publish\s*\(", code):
                pubs_by_topic.setdefault(topic, []).append((fid, mtype))

    all_topics = set(pubs_by_topic.keys()) | set(subs_by_topic.keys())
    if not all_topics:
        return False

    # Build top-level `__pubsub__` Node/Topic graph
    involved_fns: list[str] = []
    for t in sorted(all_topics):
        for fid, _ in pubs_by_topic.get(t, []) + subs_by_topic.get(t, []):
            if fid in funcs and fid not in involved_fns:
                involved_fns.append(fid)
    if len(involved_fns) < 2:
        return False

    ps_nodes: list[dict[str, Any]] = []
    fn_to_nid: dict[str, str] = {}
    for idx, fid in enumerate(involved_fns):
        fmeta = funcs[fid]
        nid = f"ps{idx}_{fid}"
        fn_to_nid[fid] = nid
        ps_nodes.append({
            "id": nid,
            "fn": fid,
            "kind": "block",
            "title": fmeta.get("title", _pretty_title(fid)),
            "file": fmeta.get("file", ""),
            "group": fmeta.get("group") or (fmeta.get("className") or fmeta.get("file", "")),
            "color": fmeta.get("color") or "teal",
            "triggers": fmeta.get("triggers", []),
            "guard": "",
            "isError": False,
            "inLoop": False,
            "stepOrder": idx + 1,
        })

    ps_edges: list[dict[str, Any]] = []
    ps_envs: list[dict[str, Any]] = []
    ps_outs: list[dict[str, Any]] = []
    seen_e: set[tuple[str, str, str]] = set()
    for t in sorted(all_topics):
        pubs = pubs_by_topic.get(t, [])
        subs = subs_by_topic.get(t, [])
        if pubs and subs:
            for pfid, pmtype in pubs:
                for sfid, smtype in subs:
                    if pfid == sfid or pfid not in fn_to_nid or sfid not in fn_to_nid:
                        continue
                    lbl = f"{t} ({pmtype or smtype})" if (pmtype or smtype) else t
                    key = (fn_to_nid[pfid], fn_to_nid[sfid], lbl)
                    if key not in seen_e:
                        seen_e.add(key)
                        ps_edges.append({"from": fn_to_nid[pfid], "to": fn_to_nid[sfid], "label": lbl, "feedback": False})
        elif subs:
            for sfid, smtype in subs:
                if sfid in fn_to_nid:
                    lbl = f"{t} ({smtype})" if smtype else t
                    ps_envs.append({"to": fn_to_nid[sfid], "label": lbl})
        elif pubs:
            for pfid, pmtype in pubs:
                if pfid in fn_to_nid:
                    lbl = f"{t} ({pmtype})" if pmtype else t
                    ps_outs.append({"from": fn_to_nid[pfid], "label": lbl})

    if not ps_edges and len(all_topics) < 2:
        return False

    funcs["__pubsub__"] = {
        "id": "__pubsub__",
        "title": "Pub/Sub Topic Graph",
        "file": "",
        "filePath": "",
        "startLine": 1,
        "endLine": 1,
        "params": ["External Topics"],
        "outs": ["Published Topics"],
        "code": "",
        "editableSource": "",
        "desc": f"Top-level Pub/Sub graph wiring {len(involved_fns)} nodes across {len(all_topics)} topics.",
        "examples": [],
        "notes": [],
        "group": None,
        "color": None,
        "entry": False,
        "reads": [],
        "writes": [],
        "readLabels": {},
        "writeLabels": {},
        "ioDocs": {},
        "triggers": ["Pub/Sub"],
        "metaStartLine": 1,
        "isSynthetic": True,
    }
    graphs["__pubsub__"] = {
        "id": "__pubsub__",
        "title": "Pub/Sub Topic Graph",
        "params": ["External Topics"],
        "outs": ["Published Topics"],
        "desc": f"Top-level Pub/Sub graph wiring {len(involved_fns)} nodes across {len(all_topics)} topics.",
        "file": "",
        "filePath": "",
        "startLine": 1,
        "endLine": 1,
        "nodes": ps_nodes,
        "stores": [],
        "edges": ps_edges,
        "envInputs": ps_envs,
        "finalOutputs": ps_outs,
    }
    return True


def _synthesize_fullstack_graph(files: list[dict[str, str]], res: dict[str, Any]) -> bool:
    """Synthesizes a top-level `__fullstack__` graph wiring Frontend HTTP callers (`fetch`, `axios`, `@calls`)
    directly to Backend API endpoints (`onRequest*`, Express/FastAPI routes, `@trigger METHOD /path`).
    """
    funcs = res.get("functions", {})
    graphs = res.get("graphs", {})

    def _norm_path(p: str) -> str:
        p = p.split("?")[0].strip().rstrip("/")
        return p or "/"

    # 1. Discover Backend API endpoints: (method, path) -> fn_id
    backend_eps: list[tuple[str, str, str]] = []  # (method, norm_path, fid)
    for fid, fm in funcs.items():
        if fm.get("isSynthetic") or fm.get("isLibrary"):
            continue
        for trig in fm.get("triggers", []):
            tm = re.match(r"^(GET|POST|PUT|DELETE|PATCH|ALL)\s+(/[^·\s]+)", trig.strip(), re.I)
            if tm:
                backend_eps.append((tm.group(1).upper(), _norm_path(tm.group(2)), fid))
        # Also infer from Cloudflare file path if no explicit @trigger
        fpath = (fm.get("filePath") or fm.get("file") or "").replace("\\", "/")
        if "/api/" in fpath and re.search(r"onRequest(?:Get|Post|Put|Delete|Patch)?$", fid):
            rel_api = "/api/" + fpath.split("/api/", 1)[1]
            rel_api = re.sub(r"\.[a-zA-Z0-9]+$", "", rel_api)
            rel_api = re.sub(r"/\[\[[^\]]+\]\]$", "/*", rel_api)
            rel_api = re.sub(r"/\[[^\]]+\]$", "/*", rel_api)
            meth = "ALL"
            for m_k in ("Get", "Post", "Put", "Delete", "Patch"):
                if fid.endswith(m_k):
                    meth = m_k.upper()
            if not any(ep_fid == fid for _, _, ep_fid in backend_eps):
                backend_eps.append((meth, _norm_path(rel_api), fid))

    if not backend_eps:
        return False

    # 2. Discover Frontend HTTP callers
    frontend_calls: list[tuple[str, str, str]] = []  # (fid, method, norm_path)
    backend_fids = {fid for _, _, fid in backend_eps}
    for fid, fm in funcs.items():
        if fm.get("isSynthetic") or fm.get("isLibrary") or fid in backend_fids:
            continue
        for hc in fm.get("httpCalls", []):
            frontend_calls.append((fid, hc["method"], _norm_path(hc["path"])))
        code = fm.get("code", "")
        for m in re.finditer(r"\bfetch\s*\(\s*['\"`]([^'\"`]+)['\"`](?:\s*,\s*\{([^}]{0,220})\})?", code):
            url = m.group(1)
            if not url.startswith("/api"):
                continue
            opts = m.group(2) or ""
            mm = re.search(r"method\s*:\s*['\"]([A-Za-z]+)['\"]", opts)
            meth = mm.group(1).upper() if mm else "GET"
            frontend_calls.append((fid, meth, _norm_path(url)))
        for m in re.finditer(r"\baxios\.(get|post|put|delete|patch)\s*\(\s*['\"`]([^'\"`]+)['\"`]", code, re.I):
            if m.group(2).startswith("/api"):
                frontend_calls.append((fid, m.group(1).upper(), _norm_path(m.group(2))))

    # Match frontend calls to backend endpoints
    matched_edges: list[tuple[str, str, str]] = []  # (fe_fid, be_fid, label)
    for fe_fid, f_meth, f_path in frontend_calls:
        for b_meth, b_path, be_fid in backend_eps:
            path_match = (f_path == b_path) or (b_path.endswith("/*") and f_path.startswith(b_path[:-1]))
            meth_match = (b_meth == "ALL") or (f_meth == b_meth)
            if path_match and meth_match:
                lbl = f"{f_meth} {f_path}"
                if (fe_fid, be_fid, lbl) not in matched_edges:
                    matched_edges.append((fe_fid, be_fid, lbl))

    if not matched_edges:
        return False

    fs_nodes: list[dict[str, Any]] = []
    fn_to_nid: dict[str, str] = {}
    ordered_fids: list[tuple[str, str]] = []
    for fe_fid, _, _ in matched_edges:
        if all(x[0] != fe_fid for x in ordered_fids):
            ordered_fids.append((fe_fid, "Frontend"))
    for _, be_fid, _ in matched_edges:
        if all(x[0] != be_fid for x in ordered_fids):
            ordered_fids.append((be_fid, "Backend API"))

    for idx, (fid, side) in enumerate(ordered_fids):
        fmeta = funcs[fid]
        nid = f"fs{idx}_{fid}"
        fn_to_nid[fid] = nid
        fs_nodes.append({
            "id": nid,
            "fn": fid,
            "kind": "block",
            "title": fmeta.get("title", _pretty_title(fid)),
            "file": fmeta.get("file", ""),
            "group": side,
            "color": "teal" if side == "Frontend" else "blue",
            "triggers": fmeta.get("triggers", []),
            "guard": "",
            "isError": False,
            "inLoop": False,
            "stepOrder": idx + 1,
        })

    fs_edges = [
        {"from": fn_to_nid[fe], "to": fn_to_nid[be], "label": lbl, "feedback": False}
        for fe, be, lbl in matched_edges
    ]
    funcs["__fullstack__"] = {
        "id": "__fullstack__",
        "title": "Full-Stack Architecture",
        "file": "",
        "filePath": "",
        "startLine": 1,
        "endLine": 1,
        "params": ["User / Browser"],
        "outs": ["API Responses"],
        "code": "",
        "editableSource": "",
        "desc": f"Top-level Full-Stack graph connecting {len(fs_edges)} Frontend -> Backend HTTP routes.",
        "examples": [],
        "notes": [],
        "group": None,
        "color": None,
        "entry": False,
        "reads": [],
        "writes": [],
        "readLabels": {},
        "writeLabels": {},
        "ioDocs": {},
        "triggers": ["HTTP"],
        "metaStartLine": 1,
        "isSynthetic": True,
    }
    graphs["__fullstack__"] = {
        "id": "__fullstack__",
        "title": "Full-Stack Architecture",
        "params": ["User / Browser"],
        "outs": ["API Responses"],
        "desc": f"Top-level Full-Stack graph connecting {len(fs_edges)} Frontend -> Backend HTTP routes.",
        "file": "",
        "filePath": "",
        "startLine": 1,
        "endLine": 1,
        "nodes": fs_nodes,
        "stores": [],
        "edges": fs_edges,
        "envInputs": [],
        "finalOutputs": [],
    }
    return True


def _detect_preset(files: list[dict[str, str]], lang: str, res: dict[str, Any], requested: str = "") -> str:
    req = (requested or "").strip().lower()
    if req in PRESET_CONFIGS:
        return req
    graphs = res.get("graphs", {})
    if "__fullstack__" in graphs:
        return "fullstack"
    if "__pubsub__" in graphs:
        return "pubsub"
    if "__routes__" in graphs:
        return "api"
    if lang in ("c", "rust"):
        return "embedded"
    if lang == "javascript":
        all_src = "\n".join(f.get("content", "") for f in files)
        if "document." in all_src or "window." in all_src or "DOMContentLoaded" in graphs:
            return "webapp"
        return "api"
    return "pipeline"


# Above this many graphs the skeleton index lists files only, with the details in files/<module>.yaml
_COMPACT_INDEX_GRAPHS = 40


def analyze_project(files: list[dict[str, str]], lang: str, extra_dir: Path | None = None, preset: str = "") -> dict[str, Any]:
    packs = load_language_packs(extra_dir)
    lang_pack = packs.get(lang)
    res = _analyze_python(files) if lang == "python" else _analyze_brace_lang(files, lang, lang_pack=lang_pack)
    res["schemas"] = _extract_schemas(files, lang, res, lang_pack=lang_pack)
    res.pop("_classAttrs", None)
    res.pop("_varClassTypes", None)

    # Synthesize architectural bridge graphs when applicable (Full-Stack HTTP or ROS/EventBus Pub/Sub)
    has_fs = _synthesize_fullstack_graph(files, res)
    has_ps = _synthesize_pubsub_graph(files, res)
    # After the bridge graphs, which can be what takes a project over the limit
    if len(res.get("graphs", {})) > _COMPACT_INDEX_GRAPHS:
        res["schemasByFile"] = _schemas_by_file(files, lang, res, lang_pack=lang_pack)
    res.pop("_classAttrsByFile", None)
    active_preset = _detect_preset(files, lang, res, requested=preset)
    res["preset"] = active_preset
    res["presetConfig"] = PRESET_CONFIGS[active_preset]

    # Prefer synthesized top-level architecture graph as entry when matching preset
    if active_preset == "fullstack" and has_fs:
        res["entry"] = "__fullstack__"
    elif active_preset == "pubsub" and has_ps:
        res["entry"] = "__pubsub__"
    elif has_fs and res.get("entry") not in ("__routes__", "__fullstack__"):
        res["entry"] = "__fullstack__"
    elif has_ps and res.get("entry") not in ("__routes__", "__fullstack__", "__pubsub__"):
        res["entry"] = "__pubsub__"

    # Refresh isSubsystem flags for any newly synthesized graphs
    for fn in res.get("functions", {}).values():
        fn["isSubsystem"] = fn["id"] in res.get("graphs", {})
    return res


# =============================================================================
# Hierarchical AI Skeleton Generator (.blockide.map.md)
# =============================================================================
def _extract_code_cells(code: str, start_line: int = 1) -> list[dict[str, Any]]:
    raw_lines = str(code or "").splitlines()
    cell_pat = re.compile(r"^\s*(?://|#|/\*|--)\s*@cell\b[:\s-]*(.*)$", re.I)
    cells: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    idx = 0
    for i, text in enumerate(raw_lines):
        ln = start_line + i
        m = cell_pat.match(text)
        if m:
            idx += 1
            desc = re.sub(r"\*/\s*$", "", m.group(1) or "").strip() or f"Step {idx}"
            current = {"index": idx, "desc": desc, "startLine": ln, "endLine": ln}
            cells.append(current)
        elif current is not None and text.strip():
            # Avoid extending the final @cell onto the function's standalone closing brace `}`
            if not (i == len(raw_lines) - 1 and text.strip() == "}"):
                current["endLine"] = ln
    return cells


def _rel_file(fpath: str, base_dir: Path | None = None) -> str:
    if base_dir and fpath:
        try:
            return Path(fpath).resolve().relative_to(base_dir.resolve()).as_posix()
        except Exception:
            pass
    return Path(fpath).name if fpath else ""


def _rel_loc(fn_meta: dict[str, Any], base_dir: Path | None = None) -> str:
    fpath = _rel_file(fn_meta.get("filePath") or fn_meta.get("file") or "", base_dir)
    s_ln = fn_meta.get("startLine", 1)
    e_ln = fn_meta.get("endLine", s_ln)
    return f"{fpath}:L{s_ln}-L{e_ln}" if fpath else f"L{s_ln}-L{e_ln}"


def _yaml_scalar(val: str) -> str:
    s = str(val or "").replace("\r", " ").replace("\n", " ").strip()
    if not s:
        return '""'
    if any(ch in s for ch in (":", "#", "[", "]", "{", "}", ",", "&", "*", "!", "|", ">", "'", '"', "%", "@", "`")) or s[0] in ("-", "?", " "):
        escaped = s.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return s


def export_skeleton_tree(
    analysis: dict[str, Any],
    project_name: str = "Project",
    base_dir: Path | None = None,
) -> dict[str, str]:
    """Generates a progressive-disclosure `.blockide/` YAML skeleton tree:
    - `index.yaml`: top-level entry, subsystem directory, standalone blocks, and shared data schemas
    - `files/<module>.yaml` (large projects only): the same three lists for one source file; `index.yaml` then lists files
    - `subsystems/<name>.yaml`: focused per-subsystem blocks, @cells, wires, enable gates, and Global State ops
    """
    entry = analysis.get("entry", "")
    funcs = analysis.get("functions", {})
    graphs = analysis.get("graphs", {})
    schemas = analysis.get("schemas", {})

    files_out: dict[str, str] = {}

    # Assign case-insensitively unique, Windows-safe filenames for every subsystem (`_Pool` vs `_pool` never collide)
    sub_file_map: dict[str, str] = {}
    used_sub_lower: set[str] = set()
    for gid in graphs:
        safe = re.sub(r'[<>:"/\\|?*]+', "_", gid).strip(".") or "sub"
        cand = safe
        n = 2
        while cand.lower() in used_sub_lower:
            cand = f"{safe}__{n}"
            n += 1
        used_sub_lower.add(cand.lower())
        sub_file_map[gid] = f"subsystems/{cand}.yaml"

    # 1. index.yaml (compact file-grouped directory for large repos >40 subsystems; full listing for <=40)
    preset_name = analysis.get("preset", "pipeline")
    is_large = len(graphs) > _COMPACT_INDEX_GRAPHS

    # Leaf functions not already inside a subsystem graph, listed separately so 100% of functions are indexed
    in_any_graph = set(graphs) | {n["fn"] for g in graphs.values() for n in g.get("nodes", [])}
    standalone = {
        fid: m for fid, m in funcs.items()
        if fid not in in_any_graph and not m.get("isLibrary") and not m.get("isSynthetic")
    }

    def _standalone_lines(blocks: dict[str, dict[str, Any]]) -> list[str]:
        out = ["standalone_blocks:"] if blocks else []
        for fid, m in blocks.items():
            out.append(f"  {fid}:")
            out.append(f"    loc: {_yaml_scalar(_rel_loc(m, base_dir))}")
            if m.get("group"):
                out.append(f"    group: {_yaml_scalar(m['group'])}")
            if m.get("desc"):
                out.append(f"    desc: {_yaml_scalar(m['desc'])}")
        return out

    def _schema_lines(rich: dict[str, dict[str, Any]]) -> list[str]:
        out = ["schemas:"] if rich else []
        for sname, info in rich.items():
            fnames = [f["name"] for f in info["fields"] if f.get("name")]
            out.append(f"  {sname}:")
            out.append(f"    type: {_yaml_scalar(info.get('type', 'Object'))}")
            out.append(f"    fields: [{', '.join(_yaml_scalar(x) for x in fnames)}]")
        return out

    idx_lines: list[str] = [
        f"project: {_yaml_scalar(project_name)}",
        f"preset: {_yaml_scalar(preset_name)}",
        f"entry: {_yaml_scalar(entry)}",
    ]

    def _source_of(fn_meta: dict[str, Any]) -> str:
        return _rel_file(fn_meta.get("filePath") or fn_meta.get("file") or "", base_dir) or "(virtual)"

    if is_large:
        idx_lines.append('nav: "Large project: read files/<module>.yaml to pick a subsystem, standalone block or schema, then subsystems/<name>.yaml, then file:Lstart-Lend."')
        idx_lines.append(f"total_subsystems: {len(graphs)}")
        # Group everything by relative source file; a file with no subsystem still needs its page
        by_file: dict[str, list[str]] = {}
        for gid in graphs:
            by_file.setdefault(_source_of(funcs.get(gid, {})), []).append(gid)
        alone_by_file: dict[str, dict[str, dict[str, Any]]] = {}
        for fid, m in standalone.items():
            alone_by_file.setdefault(_source_of(m), {})[fid] = m
        schemas_by_file: dict[str, dict[str, dict[str, Any]]] = {}
        for fkey, rich in analysis.get("schemasByFile", {}).items():
            schemas_by_file.setdefault(_rel_file(fkey, base_dir), {}).update(rich)
        idx_lines.append("files:")
        used_mod_lower: set[str] = set()
        for rel_f in sorted({*by_file, *alone_by_file, *schemas_by_file}):
            gids = by_file.get(rel_f, [])
            alone = alone_by_file.get(rel_f, {})
            rich = schemas_by_file.get(rel_f, {})
            safe_m = re.sub(r'[^A-Za-z0-9._-]+', "_", rel_f.replace("/", "__")).strip("._") or "root"
            cand_m = safe_m
            n = 2
            while cand_m.lower() in used_mod_lower:
                cand_m = f"{safe_m}__{n}"
                n += 1
            used_mod_lower.add(cand_m.lower())
            mod_rel = f"files/{cand_m}.yaml"
            idx_lines.append(f"  {_yaml_scalar(rel_f)}:")
            for label, count in (("subsystems", len(gids)), ("standalone_blocks", len(alone)), ("schemas", len(rich))):
                if count:
                    idx_lines.append(f"    {label}: {count}")
            idx_lines.append(f"    file: {mod_rel}")
            # Emit per-file directory YAML
            mlines = [f"source_file: {_yaml_scalar(rel_f)}"] + (["subsystems:"] if gids else [])
            for gid in gids:
                fn_m = funcs.get(gid, {})
                mlines.append(f"  {gid}:")
                mlines.append(f"    loc: {_yaml_scalar(_rel_loc(fn_m, base_dir))}")
                if fn_m.get("desc"):
                    mlines.append(f"    desc: {_yaml_scalar(fn_m['desc'])}")
                mlines.append(f"    file: {sub_file_map[gid]}")
            mlines += _standalone_lines(alone) + _schema_lines(rich)
            files_out[mod_rel] = "\n".join(mlines).rstrip() + "\n"
    else:
        idx_lines.append('nav: "Read subsystems/<name>.yaml to drill down, then read only the exact file:Lstart-Lend range."')
        idx_lines.append("subsystems:")
        for gid, g in graphs.items():
            fn_m = funcs.get(gid, {})
            loc = _rel_loc(fn_m, base_dir)
            desc = fn_m.get("desc") or ""
            child_subs: list[str] = []
            for n in g.get("nodes", []):
                cfn = n["fn"]
                if cfn in graphs and cfn != gid and cfn not in child_subs:
                    child_subs.append(cfn)
            idx_lines.append(f"  {gid}:")
            idx_lines.append(f"    loc: {_yaml_scalar(loc)}")
            if desc:
                idx_lines.append(f"    desc: {_yaml_scalar(desc)}")
            if child_subs:
                idx_lines.append(f"    children: [{', '.join(_yaml_scalar(c) for c in child_subs)}]")
            idx_lines.append(f"    file: {sub_file_map[gid]}")
        idx_lines += _standalone_lines(standalone) + _schema_lines(_rich_schemas(schemas))

    files_out["index.yaml"] = "\n".join(idx_lines).rstrip() + "\n"

    # 2. subsystems/<gid>.yaml
    for gid, g in graphs.items():
        fn_m = funcs.get(gid, {})
        node_fn = {n["id"]: n["fn"] for n in g.get("nodes", [])}
        store_var = {s["id"]: s["var"] for s in g.get("stores", [])}
        slines: list[str] = [
            f"subsystem: {_yaml_scalar(gid)}",
            f"loc: {_yaml_scalar(_rel_loc(fn_m, base_dir))}",
        ]
        if fn_m.get("desc"):
            slines.append(f"desc: {_yaml_scalar(fn_m['desc'])}")
        if fn_m.get("constants"):
            sc_items = [f"{c['name']}={c['value']}" for c in fn_m["constants"]]
            slines.append(f"constants: [{', '.join(_yaml_scalar(x) for x in sc_items)}]")
        own_cells = _extract_code_cells(fn_m.get("code", ""), fn_m.get("startLine", 1))
        if own_cells:
            slines.append("cells:")
            for cell in own_cells:
                c_lbl = f"{cell['index']} [L{cell['startLine']}-L{cell['endLine']}]: {cell['desc']}"
                slines.append(f"  - {_yaml_scalar(c_lbl)}")

        slines.append("blocks:")
        seen_blocks: set[str] = set()
        for n in g.get("nodes", []):
            cfn = n["fn"]
            if cfn in seen_blocks:
                continue
            seen_blocks.add(cfn)
            cmeta = funcs.get(cfn, {})
            slines.append(f"  {cfn}:")
            slines.append(f"    loc: {_yaml_scalar(_rel_loc(cmeta, base_dir))}")
            if cfn in graphs:
                slines.append(f"    subsystem: {sub_file_map[cfn]}")
            if n.get("group"):
                slines.append(f"    group: {_yaml_scalar(n['group'])}")
            if cmeta.get("triggers"):
                slines.append(f"    triggers: [{', '.join(_yaml_scalar(t) for t in cmeta['triggers'])}]")
            if cmeta.get("desc"):
                slines.append(f"    desc: {_yaml_scalar(cmeta['desc'])}")
            if cmeta.get("constants"):
                c_items = [f"{c['name']}={c['value']}" for c in cmeta["constants"]]
                slines.append(f"    constants: [{', '.join(_yaml_scalar(x) for x in c_items)}]")
            if not cmeta.get("isSynthetic"):
                cells = _extract_code_cells(cmeta.get("code", ""), cmeta.get("startLine", 1))
                if cells:
                    slines.append("    cells:")
                    for cell in cells:
                        c_lbl = f"{cell['index']} [L{cell['startLine']}-L{cell['endLine']}]: {cell['desc']}"
                        slines.append(f"      - {_yaml_scalar(c_lbl)}")

        fwd = [e for e in g.get("edges", []) if not e.get("storeRole") and not e.get("enableEdge")]
        if fwd:
            slines.append("wires:")
            seen_w: set[str] = set()
            for e in fwd:
                fb = " (feedback)" if e.get("feedback") else ""
                w_str = f"{node_fn.get(e['from'], e['from'])} --({e['label']})--> {node_fn.get(e['to'], e['to'])}{fb}"
                if w_str not in seen_w:
                    seen_w.add(w_str)
                    slines.append(f"  - {_yaml_scalar(w_str)}")

        enables = [e for e in g.get("edges", []) if e.get("enableEdge")]
        if enables:
            slines.append("enable_gates:")
            seen_en: set[str] = set()
            for e in enables:
                src = store_var.get(e["from"]) or node_fn.get(e["from"], e["from"])
                en_str = f"{node_fn.get(e['to'], e['to'])} <- {e['label']} (from {src})"
                if en_str not in seen_en:
                    seen_en.add(en_str)
                    slines.append(f"  - {_yaml_scalar(en_str)}")

        store_e = [e for e in g.get("edges", []) if e.get("storeRole")]
        if store_e:
            by_store: dict[str, dict[str, list[str]]] = {}
            for e in store_e:
                v = e.get("storeVar") or store_var.get(e["to"] if e["storeRole"] == "write" else e["from"], "state")
                by_store.setdefault(v, {"writes": [], "reads": []})
                if e["storeRole"] == "write":
                    entry_s = f"{node_fn.get(e['from'], e['from'])}: {e['label']}"
                    if entry_s not in by_store[v]["writes"]:
                        by_store[v]["writes"].append(entry_s)
                else:
                    entry_s = f"{node_fn.get(e['to'], e['to'])}: {e['label']}"
                    if entry_s not in by_store[v]["reads"]:
                        by_store[v]["reads"].append(entry_s)
            slines.append("global_state:")
            for v, ops in by_store.items():
                slines.append(f"  {v}:")
                if ops["writes"]:
                    slines.append("    writes:")
                    for w in ops["writes"]:
                        slines.append(f"      - {_yaml_scalar(w)}")
                if ops["reads"]:
                    slines.append("    reads:")
                    for r in ops["reads"]:
                        slines.append(f"      - {_yaml_scalar(r)}")

        files_out[sub_file_map[gid]] = "\n".join(slines).rstrip() + "\n"

    return files_out


def write_skeleton_dir(
    analysis: dict[str, Any],
    base_dir: Path,
    project_name: str = "Project",
) -> tuple[Path, list[str], int]:
    """Writes `.blockide/index.yaml` and `.blockide/subsystems/*.yaml` inside `base_dir`."""
    tree = export_skeleton_tree(analysis, project_name=project_name, base_dir=base_dir)
    out_root = base_dir / ".blockide"
    subs_dir = out_root / "subsystems"
    subs_dir.mkdir(parents=True, exist_ok=True)
    # Remove stale subsystem/module YAML files no longer present (case-insensitive on Windows)
    expected_subs = {Path(rel).name.lower() for rel in tree if rel.startswith("subsystems/")}
    for old in subs_dir.glob("*.yaml"):
        if old.name.lower() not in expected_subs:
            old.unlink(missing_ok=True)
    files_dir = out_root / "files"
    if files_dir.is_dir():
        expected_mods = {Path(rel).name.lower() for rel in tree if rel.startswith("files/")}
        for old in files_dir.glob("*.yaml"):
            if old.name.lower() not in expected_mods:
                old.unlink(missing_ok=True)
    written: list[str] = []
    total_bytes = 0
    for rel, content in tree.items():
        fp = out_root / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
        written.append(rel)
        total_bytes += len(content.encode("utf-8"))
    return out_root, written, total_bytes


def check_annotation_coverage(
    analysis: dict[str, Any],
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Audits every discovered function/method for BlockIDE @desc coverage
    and flags long functions (>80 lines) without @cell markers.
    """
    funcs = analysis.get("functions", {})
    total = 0
    annotated = 0
    missing_desc: list[str] = []
    missing_cells: list[str] = []

    for fn_id, meta in funcs.items():
        if meta.get("isLibrary") or meta.get("isSynthetic"):
            continue
        total += 1
        loc = _rel_loc(meta, base_dir)
        if (meta.get("desc") or "").strip():
            annotated += 1
        else:
            missing_desc.append(f"{loc} {fn_id}() — missing @desc")
        line_span = (meta.get("endLine", 1) - meta.get("startLine", 1)) + 1
        if line_span > 80 and not _extract_code_cells(meta.get("code", ""), meta.get("startLine", 1)):
            missing_cells.append(f"{loc} {fn_id}() ({line_span} lines) — consider adding @cell markers")

    graphs = analysis.get("graphs", {})
    graph_count = len(graphs)
    missing_entry_graphs = [
        f"{_rel_loc(m, base_dir)} {fid}() — marked @entry but produced no graph"
        for fid, m in funcs.items()
        if m.get("entry") and fid not in graphs
    ]
    pct = (annotated / total * 100.0) if total else 100.0
    ok = (len(missing_desc) == 0) and (graph_count > 0) and (len(missing_entry_graphs) == 0)
    return {
        "ok": ok,
        "total": total,
        "annotated": annotated,
        "percent": round(pct, 1),
        "graphCount": graph_count,
        "missingDesc": missing_desc,
        "missingEntryGraphs": missing_entry_graphs,
        "missingCells": missing_cells,
    }


def analyze_multi_language(
    files_by_lang: dict[str, list[dict[str, str]]],
    extra_dir: Path | None = None,
    preset: str = "",
) -> dict[str, Any]:
    """Analyze every language present in a project and merge into a unified multi-language analysis."""
    if not files_by_lang:
        return analyze_project([], "python", extra_dir=extra_dir, preset=preset)
    if len(files_by_lang) == 1:
        only_lang, only_files = next(iter(files_by_lang.items()))
        res = analyze_project(only_files, only_lang, extra_dir=extra_dir, preset=preset)
        for fn in res.get("functions", {}).values():
            fn.setdefault("lang", only_lang)
        res["languages"] = [only_lang]
        res["languageCounts"] = {only_lang: len(only_files)}
        return res

    ordered = sorted(files_by_lang.items(), key=lambda kv: -len(kv[1]))
    primary_lang = ordered[0][0]
    merged_funcs: dict[str, dict[str, Any]] = {}
    merged_graphs: dict[str, dict[str, Any]] = {}
    merged_schemas: dict[str, Any] = {}
    primary_res: dict[str, Any] | None = None
    lang_counts: dict[str, int] = {}

    for lid, flist in ordered:
        lang_counts[lid] = len(flist)
        sub = analyze_project(flist, lid, extra_dir=extra_dir, preset=preset)
        if primary_res is None:
            primary_res = sub
        rename_map: dict[str, str] = {}
        for fid, fn in sub.get("functions", {}).items():
            fn_copy = dict(fn)
            fn_copy["lang"] = lid
            new_fid = fid if fid not in merged_funcs else f"{lid}__{fid}"
            rename_map[fid] = new_fid
            fn_copy["id"] = new_fid
            merged_funcs[new_fid] = fn_copy
        for gid, g in sub.get("graphs", {}).items():
            new_gid = rename_map.get(gid, gid if gid not in merged_graphs else f"{lid}__{gid}")
            g_copy = dict(g)
            g_copy["id"] = new_gid
            g_copy["lang"] = lid
            if rename_map:
                new_nodes = []
                for n in g_copy.get("nodes", []):
                    nc = dict(n)
                    if nc.get("fn") in rename_map:
                        nc["fn"] = rename_map[nc["fn"]]
                    new_nodes.append(nc)
                g_copy["nodes"] = new_nodes
            merged_graphs[new_gid] = g_copy
        for sk, sv in sub.get("schemas", {}).items():
            merged_schemas[sk if sk not in merged_schemas else f"{lid}__{sk}"] = sv

    assert primary_res is not None
    return {
        **primary_res,
        "lang": primary_lang,
        "languages": [l for l, _ in ordered],
        "languageCounts": lang_counts,
        "functions": merged_funcs,
        "graphs": merged_graphs,
        "schemas": merged_schemas,
    }


def find_blocks(analysis: dict[str, Any], query: str, top_k: int = 5) -> list[dict[str, Any]]:
    """Zero-dependency keyword/token block finder for terminal AI agents."""
    raw_q = (query or "").strip()
    if not raw_q:
        return []

    def _toks(s: str) -> list[str]:
        s2 = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", s)
        return [t for t in re.findall(r"[a-z0-9]+", s2.lower()) if len(t) >= 2]

    q_lower = raw_q.lower()
    q_toks = _toks(raw_q)
    if not q_toks:
        q_toks = [q_lower]

    # Build caller map across all graphs
    callers_of: dict[str, list[str]] = {}
    for gid, g in analysis.get("graphs", {}).items():
        for n in g.get("nodes", []):
            fn_id = n.get("fn")
            if fn_id and fn_id != gid:
                lst = callers_of.setdefault(fn_id, [])
                if gid not in lst:
                    lst.append(gid)

    scored: list[tuple[float, dict[str, Any]]] = []
    for fid, fn in analysis.get("functions", {}).items():
        if fn.get("isLibrary") or fn.get("isSynthetic"):
            continue
        name_s = f"{fid} {fn.get('title', '')}".lower()
        desc_s = str(fn.get("desc", "")).lower()
        meta_s = " ".join([
            str(fn.get("group") or ""),
            " ".join(str(p) for p in fn.get("params", [])),
            " ".join(str(o) for o in fn.get("outs", [])),
            " ".join(f"{k} {v.get('type', '')} {v.get('desc', '')}" for k, v in (fn.get("ioDocs") or {}).items() if isinstance(v, dict)),
        ]).lower()
        file_s = str(fn.get("filePath") or fn.get("file") or "").lower()
        code_s = str(fn.get("code", "")).lower()

        score = 0.0
        if q_lower in name_s:
            score += 12.0
        if q_lower in desc_s:
            score += 9.0
        if q_lower in code_s:
            score += 4.0

        name_toks = set(_toks(name_s))
        desc_toks = set(_toks(desc_s))
        meta_toks = set(_toks(meta_s))
        file_toks = set(_toks(file_s))
        code_toks = set(_toks(code_s))

        matched_tokens = 0
        for qt in q_toks:
            hit = False
            if qt in name_toks or any(qt in t for t in name_toks):
                score += 6.0
                hit = True
            if qt in desc_toks or any(qt in t for t in desc_toks):
                score += 5.0
                hit = True
            if qt in meta_toks or any(qt in t for t in meta_toks):
                score += 3.0
                hit = True
            if qt in file_toks:
                score += 2.0
                hit = True
            if qt in code_toks or qt in code_s:
                score += 1.5
                hit = True
            if hit:
                matched_tokens += 1

        if score <= 0:
            continue
        if len(q_toks) > 1 and matched_tokens == len(q_toks):
            score *= 1.35

        scored.append((score, {
            "id": fid,
            "title": fn.get("title", fid),
            "lang": fn.get("lang") or analysis.get("lang", ""),
            "file": fn.get("file", ""),
            "filePath": fn.get("filePath", ""),
            "startLine": fn.get("startLine", 0),
            "endLine": fn.get("endLine", 0),
            "desc": fn.get("desc", ""),
            "params": fn.get("params", []),
            "outs": fn.get("outs", []),
            "callers": callers_of.get(fid, [])[:8],
            "score": round(score, 2),
        }))

    scored.sort(key=lambda item: (-item[0], item[1]["id"]))
    return [item[1] for item in scored[:top_k]]


def export_work_order(analysis: dict[str, Any], fn_id: str) -> dict[str, Any]:
    """Export a public JSON work order for a single leaf block (zero hidden tests)."""
    funcs = analysis.get("functions", {})
    fn = funcs.get(fn_id)
    if not fn:
        # Case-insensitive or suffix match fallback
        low = fn_id.lower()
        for k, v in funcs.items():
            if k.lower() == low or k.lower().endswith("." + low) or k.lower().endswith("__" + low):
                fn_id, fn = k, v
                break
    if not fn:
        return {"ok": False, "error": f"Block '{fn_id}' not found."}

    lang = fn.get("lang") or analysis.get("lang", "")
    callers = []
    for gid, g in analysis.get("graphs", {}).items():
        if any(n.get("fn") == fn_id for n in g.get("nodes", [])) and gid != fn_id:
            callers.append(gid)

    allowed_symbols = []
    if fn_id in analysis.get("graphs", {}):
        for n in analysis["graphs"][fn_id].get("nodes", []):
            cfn = n.get("fn")
            if cfn and cfn != fn_id and cfn not in allowed_symbols and not funcs.get(cfn, {}).get("isSynthetic"):
                allowed_symbols.append(cfn)

    code_lines = (fn.get("code") or "").splitlines()
    signature = code_lines[0].strip() if code_lines else f"{fn_id}({', '.join(fn.get('params', []))})"
    check_hint = (
        f"python -c \"from pathlib import Path; import sys; sys.path.insert(0, 'ide'); "
        f"import analyzer, spec_runner; ...\" (per-block @example supported for python/javascript; "
        f"for {lang}, verify with BuildAnything run_verify / project test suite)"
    )

    return {
        "ok": True,
        "id": fn_id,
        "name": fn.get("title", fn_id),
        "lang": lang,
        "file": fn.get("file", ""),
        "filePath": fn.get("filePath", ""),
        "startLine": fn.get("startLine", 0),
        "endLine": fn.get("endLine", 0),
        "signature": signature,
        "desc": fn.get("desc", ""),
        "group": fn.get("group") or "",
        "params": fn.get("params", []),
        "outs": fn.get("outs", []),
        "ioDocs": fn.get("ioDocs", {}),
        "visible_examples": fn.get("cases", []),
        "allowed_symbols": allowed_symbols,
        "constants": fn.get("constants", []),
        "callers": callers,
        "limits": {
            "notes": fn.get("notes", []),
            "hidden_tests_excluded": True,
        },
        "check_hint": check_hint,
    }


def _cli_main() -> None:
    import argparse
    import json as _json
    import sys as _sys

    parser = argparse.ArgumentParser(description="Analyze a BlockIDE codebase and export its hierarchical .blockide/ YAML skeleton.")
    parser.add_argument("target", help="Folder or source file to analyze")
    parser.add_argument("--lang", default="", help="Language override (python, javascript, c, rust, go, java, ...)")
    parser.add_argument("--preset", default="", choices=["", "pipeline", "embedded", "webapp", "api", "fullstack", "pubsub"], help="Architecture preset (auto-detected if omitted)")
    parser.add_argument("--format", choices=["yaml", "json"], default="yaml", help="Output format")
    parser.add_argument("--write-skeleton", action="store_true", help="Write .blockide/index.yaml and .blockide/subsystems/*.yaml into target folder")
    parser.add_argument("--check-coverage", action="store_true", help="Verify 100%% of functions have BlockIDE @desc annotations (exits 1 if incomplete)")
    parser.add_argument("--find", default="", help="Search blocks by keyword/phrase and return top matches (for terminal AI agents)")
    parser.add_argument("--top-k", type=int, default=5, help="Max results for --find (default 5)")
    parser.add_argument("--work-order", default="", help="Export a public JSON work order for a single leaf block ID")
    args = parser.parse_args()

    target = Path(args.target).resolve()
    base_dir = target.parent if target.is_file() else target
    ext_map = get_ext_map(base_dir)

    if target.is_file():
        files = [{"name": target.name, "path": str(target), "content": target.read_text(encoding="utf-8", errors="replace")}]
        lang = args.lang or ext_map.get(target.suffix.lower(), "javascript")
        res = analyze_project(files, lang, extra_dir=base_dir, preset=args.preset)
        res["languages"] = [lang]
        res["languageCounts"] = {lang: 1}
    else:
        by_lang = collect_project_files_by_lang(target, extra_dir=base_dir, include_tests=False)
        if args.lang:
            files = by_lang.get(args.lang, [])
            res = analyze_project(files, args.lang, extra_dir=base_dir, preset=args.preset)
            res["languages"] = [args.lang]
            res["languageCounts"] = {args.lang: len(files)}
        else:
            res = analyze_multi_language(by_lang, extra_dir=base_dir, preset=args.preset)

    if args.find:
        hits = find_blocks(res, args.find, top_k=max(1, args.top_k))
        if args.format == "json":
            print(_json.dumps({"query": args.find, "results": hits}, indent=2))
        else:
            if not hits:
                print(f"No blocks matched '{args.find}'.")
            for idx, h in enumerate(hits, 1):
                loc = f"{h['filePath'] or h['file']}:L{h['startLine']}-L{h['endLine']}"
                print(f"{idx}. {h['id']} [{h['lang']}] ({loc}) score={h['score']}")
                if h["desc"]:
                    print(f"   desc: {h['desc']}")
                print(f"   in: {h['params']} | out: {h['outs']} | callers: {h['callers']}")
        return

    if args.work_order:
        wo = export_work_order(res, args.work_order)
        print(_json.dumps(wo, indent=2))
        if not wo.get("ok"):
            _sys.exit(1)
        return
    if args.check_coverage:
        cov = check_annotation_coverage(res, base_dir=base_dir)
        status = "PASS" if cov["ok"] else "INCOMPLETE"
        print(f"[{status}] BlockIDE Coverage: {cov['annotated']}/{cov['total']} functions annotated ({cov['percent']}%), {cov['graphCount']} dataflow graphs extracted")
        if cov["graphCount"] == 0:
            print("  - ERROR: 0 multi-block dataflow graphs extracted (check @entry or function syntax)")
        if cov["missingEntryGraphs"]:
            print("Entry functions without extracted graphs:")
            for item in cov["missingEntryGraphs"]:
                print(f"  - {item}")
        if cov["missingDesc"]:
            print("Missing @desc annotations:")
            for item in cov["missingDesc"]:
                print(f"  - {item}")
        if cov["missingCells"]:
            print("Advisory (long functions without @cell):")
            for item in cov["missingCells"]:
                print(f"  - {item}")
        if not cov["ok"]:
            _sys.exit(1)
        if not args.write_skeleton:
            return

    if args.format == "json":
        print(_json.dumps(res, indent=2))
        return

    if args.write_skeleton:
        out_root, written, total_bytes = write_skeleton_dir(res, base_dir=base_dir, project_name=target.name)
        print(f"Wrote {out_root} ({len(written)} YAML files, {total_bytes} bytes total)")
    else:
        tree = export_skeleton_tree(res, project_name=target.name, base_dir=base_dir)
        print(tree["index.yaml"])


if __name__ == "__main__":
    _cli_main()
