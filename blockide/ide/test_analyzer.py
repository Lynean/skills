"""Call-resolution, call-collection and skeleton contracts for the analyzer. Run: python ide/test_analyzer.py"""
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyzer import analyze_project, export_skeleton_tree, write_skeleton_dir  # noqa: E402


def links(sources: dict[str, str], caller: str) -> set[tuple[str, int]]:
    """(file path, line) of every project function the caller's graph points to."""
    files = [{"name": Path(p).name, "path": p, "content": textwrap.dedent(src)} for p, src in sources.items()]
    res = analyze_project(files, "python")
    funcs = res["functions"]
    nodes = res["graphs"].get(caller, {"nodes": []})["nodes"]
    metas = [funcs[n["fn"]] for n in nodes]
    return {(m["filePath"], m["startLine"]) for m in metas if not m.get("isInline") and not m.get("isLibrary")}


SAME_A = "def same():\n    return 1\n"


class SameNameResolution(unittest.TestCase):
    def test_call_goes_to_the_callers_own_file(self):
        src = {"p/a.py": SAME_A, "p/b.py": "def same():\n    return 2\n\ndef use_b():\n    return same()\n"}
        self.assertEqual(links(src, "use_b"), {("p/b.py", 1)})

    def test_import_picks_the_imported_file(self):
        for stmt, call in [
            ("from p.c import same", "same()"),
            ("from .c import same as other", "other()"),
            ("from . import c", "c.same()"),
            ("import p.c as mod", "mod.same()"),
        ]:
            with self.subTest(stmt):
                src = {"p/a.py": SAME_A, "p/c.py": "X = 1\n" + SAME_A, "p/b.py": f"{stmt}\n\ndef use_b():\n    return {call}\n"}
                self.assertEqual(links(src, "use_b"), {("p/c.py", 2)})

    def test_function_level_import_and_package_reexport(self):
        src = {
            "p/a.py": SAME_A,
            "p/pkg/__init__.py": "from .impl import same\n",
            "p/pkg/impl.py": "X = 1\n" + SAME_A,
            "p/b.py": "def use_b():\n    from p.pkg import same\n    return same()\n",
        }
        self.assertEqual(links(src, "use_b"), {("p/pkg/impl.py", 2)})

    def test_external_import_and_local_variable_are_not_project_calls(self):
        for body in ("from json import same\n\ndef use_b():\n    return same()\n", "def use_b(same):\n    return same()\n"):
            with self.subTest(body):
                self.assertEqual(links({"p/a.py": SAME_A, "p/b.py": body}, "use_b"), set())

    def test_builtin_container_method_is_not_guessed_as_a_project_method(self):
        log = "class Log:\n    def append(self, x):\n        return x\n\n    def replay(self):\n        return 1\n"
        src = {"p/a.py": log, "p/b.py": "def use_b(rows, log):\n    rows.append(1)\n    log.replay()\n"}
        self.assertEqual(links(src, "use_b"), {("p/a.py", 5)})

    def test_self_call_with_same_class_in_two_files(self):
        cls = "class K:\n    def go(self):\n        return self.step()\n\n    def step(self):\n        return 1\n"
        src = {"p/a.py": cls, "p/b.py": "X = 1\n" + cls}
        self.assertEqual(links(src, "K.go"), {("p/a.py", 5)})
        self.assertEqual(links(src, "b_K.go"), {("p/b.py", 6)})


class CallCollection(unittest.TestCase):
    STATEMENTS = [
        "await self.t()",
        "return await self.t()",
        "return {'k': self.t()}",
        "return [self.t()]",
        "if self.t(): pass",
        "if not self.t(): return 1",
        "if x and await self.t(): pass",
        "while self.t(): pass",
        "with self.t() as y: pass",
        "async with self.t() as y: pass",
        "async with x:\n    self.t()",
        "async for i in self.t(): pass",
        "for i in x:\n    pass\nelse:\n    self.t()",
        "try:\n    pass\nfinally:\n    self.t()",
        "try:\n    pass\nexcept E:\n    pass\nelse:\n    self.t()",
        "match x:\n    case 1:\n        self.t()",
        "raise E(self.t())",
        "assert self.t()",
        "x[self.t()] = 1",
        "x += 1 + self.t()",
        "x[self.t()] += 1",
        "try:\n    pass\nexcept self.t():\n    pass",
        "print(self.t())",
        "x.run(lambda: self.t())",
        "self.t().strip()",
        "yield self.t()",
        "x = 1 if self.t() else 2",
        "if (y := self.t()): pass",
    ]

    def test_every_statement_shape_records_the_call(self):
        for stmt in self.STATEMENTS:
            with self.subTest(stmt):
                body = textwrap.indent(stmt, " " * 8)
                src = f"class K:\n    def t(self):\n        return 1\n\n    async def go(self, x):\n{body}\n"
                self.assertEqual(links({"p/a.py": src}, "K.go"), {("p/a.py", 2)})

    def test_keyword_argument_call_is_wired_to_its_consumer(self):
        src = "def g():\n    return 1\n\ndef f(v):\n    return v\n\ndef go():\n    f(v=g())\n"
        res = analyze_project([{"name": "a.py", "path": "p/a.py", "content": src}], "python")
        graph = res["graphs"]["go"]
        fn = {n["id"]: n["fn"] for n in graph["nodes"]}
        self.assertIn(("g", "f"), {(fn.get(e["from"]), fn.get(e["to"])) for e in graph["edges"]})

    def test_call_in_condition_gates_the_branch(self):
        src = "def ok():\n    return 1\n\ndef act():\n    return 2\n\ndef go():\n    if not ok():\n        act()\n"
        res = analyze_project([{"name": "a.py", "path": "p/a.py", "content": src}], "python")
        graph = res["graphs"]["go"]
        fn = {n["id"]: n["fn"] for n in graph["nodes"]}
        self.assertIn(("ok", "act"), {(fn.get(e["from"]), fn.get(e["to"])) for e in graph["edges"] if e.get("enableEdge")})


class SkeletonContents(unittest.TestCase):
    CONFIG = "class Config:\n    def __init__(self):\n        self.{field} = 1\n\n"

    def build(self, pairs: int, lang: str = "python") -> tuple[dict, dict[str, str]]:
        """A project with `pairs` caller graphs plus standalone functions and a same-named class in two files."""
        if lang == "python":
            calls = "".join(f"def leaf{i}():\n    return {i}\n\ndef go{i}():\n    return leaf{i}()\n\n" for i in range(pairs))
            sources = {
                "p/main.py": calls + self.CONFIG.format(field="alpha"),
                "p/only_leaf.py": "def lonely():\n    \"\"\"Nobody calls me.\"\"\"\n    return 1\n",
                "p/only_schema.py": self.CONFIG.format(field="beta"),
            }
        else:
            calls = "".join(f"function leaf{i}() {{\n  return {i};\n}}\nfunction go{i}() {{\n  return leaf{i}();\n}}\n" for i in range(pairs))
            sources = {
                "p/main.js": calls,
                "p/only_leaf.js": "function lonely() {\n  return 1;\n}\n",
                "p/only_schema.js": "const state = {\n  alpha: 1,\n  beta: 2,\n};\n",
            }
        files = [{"name": Path(p).name, "path": p, "content": src} for p, src in sources.items()]
        res = analyze_project(files, lang)
        return res, export_skeleton_tree(res)

    def test_every_function_and_schema_is_listed_at_both_sizes(self):
        for pairs in (3, 60):
            for lang, schema_fields in (("python", ["alpha"]), ("javascript", ["alpha, beta"])):
                with self.subTest(pairs=pairs, lang=lang):
                    res, tree = self.build(pairs, lang)
                    self.assertEqual("files:" in tree["index.yaml"], pairs == 60)
                    text = "\n".join(tree.values())
                    for fid, meta in res["functions"].items():
                        if not meta.get("isSynthetic"):
                            self.assertIn(f"  {fid}:\n", text)
                    if pairs == 60:
                        for fields in schema_fields:
                            self.assertIn(f"fields: [{fields}]", text)

    def test_large_project_keeps_same_named_schemas_apart(self):
        _, tree = self.build(60)
        self.assertIn("fields: [alpha]", tree["files/main.py.yaml"])
        self.assertIn("fields: [beta]", tree["files/only_schema.py.yaml"])

    def test_schemas_survive_when_a_bridge_graph_crosses_the_limit(self):
        calls = "".join(f"def leaf{i}():\n    return {i}\n\ndef go{i}():\n    return leaf{i}()\n\n" for i in range(39))  # + Config = 40, + __pubsub__ = 41
        nodes = "# @pub /t: Msg\ndef talk():\n    return 1\n\n# @sub /t: Msg\ndef hear():\n    return 2\n\n"
        src = calls + nodes + self.CONFIG.format(field="alpha")
        res = analyze_project([{"name": "a.py", "path": "p/a.py", "content": src}], "python")
        self.assertIn("__pubsub__", res["graphs"])
        self.assertEqual(len(res["graphs"]), 41)
        self.assertIn("fields: [alpha]", export_skeleton_tree(res)["files/a.py.yaml"])

    def test_large_index_links_to_every_page(self):
        _, tree = self.build(60)
        for rel in tree:
            if rel.startswith("files/"):
                self.assertIn(f"file: {rel}\n", tree["index.yaml"])

    def test_names_differing_only_by_case_get_their_own_file(self):
        src = "def leaf():\n    return 1\n\ndef _pool():\n    return leaf()\n\ndef _Pool():\n    return leaf()\n"
        res = analyze_project([{"name": "a.py", "path": "p/a.py", "content": src}], "python")
        with tempfile.TemporaryDirectory() as tmp:
            out, written, _ = write_skeleton_dir(res, Path(tmp))
            on_disk = [p for p in out.rglob("*.yaml")]
            self.assertEqual(len(on_disk), len(written))
            first_lines = {p.read_text(encoding="utf-8").splitlines()[0] for p in (out / "subsystems").iterdir()}
        self.assertEqual(first_lines, {"subsystem: _pool", "subsystem: _Pool"})

    def test_shrinking_below_the_limit_removes_stale_pages(self):
        with tempfile.TemporaryDirectory() as tmp:
            for pairs in (60, 3):
                res, _ = self.build(pairs)
                out, written, _ = write_skeleton_dir(res, Path(tmp))
                on_disk = {p.relative_to(out).as_posix() for p in out.rglob("*.yaml")}
                self.assertEqual(on_disk, set(written))


if __name__ == "__main__":
    unittest.main()
