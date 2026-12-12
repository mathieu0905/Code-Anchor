import ast
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from scripts.apply_annotation_plans import apply, render
from scripts.run_codex import strip_annotations_from_text


class Plans(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "demo.py"
        self.code = ("#!/usr/bin/env python\n# coding: utf-8\nclass A:\n"
                     "    @staticmethod\n    async def f():\n        pass\n")
        self.src.write_text(self.code)
        self.src.chmod(0o755)
        self.llm = {"file_path": "demo.py", "semantic": {
            "file": {"comment": "说明\nnext"}, "functions": [
                {"name": "f", "qualname_hint": "A.f", "comment": "method"}]}}
        self.rel = {"file_path": "demo.py", "module": "demo", "relations": {
            "file": {"imported_by": ["other"]}, "functions": [
                {"qualname": "<module>", "calls": ["demo:A"]},
                {"qualname": "A.f", "called_by": ["other:g"], "calls": []}]}}

    def plan(self, name, *records):
        path = self.root / name
        path.write_text("".join(json.dumps(r) + "\n" for r in records))
        return path

    def test_merge_preview_repeat_replace_and_strip(self):
        inputs = [self.plan("llm_comments.jsonl", self.llm),
                  self.plan("relations_scalpel.jsonl", self.rel, self.rel)]
        with redirect_stdout(io.StringIO()) as preview:
            self.assertEqual(apply(self.root, inputs, True), 1)
        self.assertIn("other:g", preview.getvalue())
        self.assertEqual(self.src.read_text(), self.code)
        self.assertEqual(apply(self.root, inputs), 1)
        result = self.src.read_text()
        self.assertEqual(result.count("called_by: other:g"), 1)
        self.assertIn("calls: demo:A", result)
        self.assertLess(result.index("method"), result.index("@staticmethod"))
        self.assertTrue(result.startswith("#!/usr/bin/env python\n# coding: utf-8\n"))
        self.assertEqual(self.src.stat().st_mode & 0o777, 0o755)
        self.assertEqual(apply(self.root, inputs), 0)
        self.assertEqual(strip_annotations_from_text(result), self.code)
        self.assertEqual(apply(self.root, inputs[:1]), 1)
        self.assertNotIn("other:g", self.src.read_text())

    def test_validation_before_writes(self):
        (self.root / "bad.py").write_text("pass\n")
        (self.root / "link.py").symlink_to(self.src)
        for name in ("bad.py", "../demo.py", "link.py", str(self.src)):
            with self.subTest(name=name), self.assertRaises(ValueError):
                apply(self.root, [self.plan("input", self.llm, dict(self.rel, file_path=name))])
            self.assertEqual(self.src.read_text(), self.code)

    def test_ambiguous(self):
        self.llm["semantic"]["functions"][0].pop("qualname_hint")
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            render((self.code + "def f(): pass\n").encode(), [self.llm])

    def test_bom_crlf_no_final_newline(self):
        raw = b"\xef\xbb\xbfclass A:\r\n    def f(): pass"
        result = render(raw, [self.rel])
        self.assertTrue(result.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", result.replace(b"\r\n", b""))
        self.assertFalse(result.endswith(b"\n"))
        self.assertEqual(ast.dump(ast.parse(raw)), ast.dump(ast.parse(result)))
