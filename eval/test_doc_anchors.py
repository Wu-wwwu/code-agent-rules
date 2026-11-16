"""项目文档锚点检查脚本的临时目录回归测试。"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("doc_anchor_checker", ROOT / "tools" / "check_doc_anchors.py")
assert SPEC and SPEC.loader
CHECKER = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = CHECKER
SPEC.loader.exec_module(CHECKER)


class DocAnchorCheckerTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def write(self, relative: str, content: str, encoding: str = "utf-8") -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode(encoding))

    def run_checker(self, *arguments: str, root: Path | None = None) -> tuple:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            code = CHECKER.main(["--root", str(root or self.root), "--json", *arguments])
        text = output.getvalue()
        return code, json.loads(text) if text else {}

    def run_plain(self, *arguments: str) -> tuple:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            code = CHECKER.main(["--root", str(self.root), *arguments])
        return code, output.getvalue()

    @staticmethod
    def anchors(entries: list) -> list:
        return sorted(entry["anchor"] for entry in entries)

    def test_identifiers_match_whole_tokens_and_every_stale_occurrence_is_reported(self) -> None:
        self.write("src/records.py", "class RecordStore:\n    def merge_items_v2(self):\n        return '已关闭'\n")
        self.write("src/legacy.py", "STATUS = '已归档'\n", encoding="gb18030")
        self.write(
            "documents/glossary.md",
            "| 实体 | 代码 |\n|---|---|\n| DE-001 | `RecordStore` |\n| DE-002 | `merge_items` |\n"
            "状态值 `已关闭`、`已归档`；再次引用 `merge_items`。\n",
        )
        code, report = self.run_checker()
        self.assertEqual(1, code)
        self.assertEqual("failed", report["status"])
        self.assertEqual(["merge_items", "merge_items"], self.anchors(report["stale"]))
        self.assertEqual([4, 5], sorted(entry["line"] for entry in report["stale"]))
        self.assertEqual(sorted(["RecordStore", "已关闭", "已归档"]), self.anchors(report["live"]))
        self.assertEqual(4, report["unique_anchors"])
        self.assertEqual(5, report["anchor_occurrences"])

    def test_templates_examples_fences_markers_and_non_anchor_spans_are_skipped(self) -> None:
        self.write("src/app.py", "present_symbol = 1\n")
        self.write(
            "documents/template.md",
            "---\ndocument_status: template\nproject_facts: none\n---\n`missing_in_template`\n",
        )
        self.write(
            "documents/active.md",
            "\n".join((
                "---",
                "document_status: active",
                "project_facts: verified",
                "---",
                "`missing_example`（示例）",
                "```text",
                "`missing_in_fence`",
                "```",
                "`missing_ignored` <!-- anchor-check: ignore -->",
                "<!-- anchor-check: off -->",
                "`missing_off`",
                "<!-- anchor-check: on -->",
                "<!-- `missing_in_comment` -->",
                "`glossary.md` `npm run build` `R-<领域>-<序号>` `--`",
                "`present_symbol`",
            )) + "\n",
        )
        code, report = self.run_checker()
        self.assertEqual(0, code, report["stale"])
        self.assertEqual(["documents/template.md"], report["skipped_templates"])
        self.assertEqual(["documents/active.md"], report["documents"])
        self.assertEqual(["present_symbol"], self.anchors(report["live"]))
        self.assertEqual(
            sorted(["missing_example", "glossary.md", "npm run build", "R-<领域>-<序号>", "--"]),
            self.anchors(report["skipped"]),
        )

    def test_paths_routes_path_symbols_and_globs(self) -> None:
        self.write("src/api/routes.ts", "router.post('/api/jobs/export', exportHandler)\nconst MIME = 'text/csv'\n")
        self.write("tests/test_export.py", "class TestExport:\n    def test_csv(self):\n        pass\n")
        self.write("install.py", "print('ok')\n")
        self.write(
            "documents/data-flow.md",
            "- 入口：`POST /api/jobs/export`，代码范围：`src/api`，入口文件：`src/api/routes.ts`、`install.py`\n"
            "- 格式：`text/csv`；验证：`tests/test_export.py::TestExport::test_csv`、`src/**/*.ts`、`exportHandler()`\n"
            "- 旧入口：`GET /api/v1/export`、`src/legacy/export.ts`、`tests/test_export.py::TestExport::test_pdf`\n"
            "- 缺失：`tests/missing.py::test_x`、`docs/**/*.rst`、`/api/jobs/export-all`\n",
        )
        code, report = self.run_checker()
        self.assertEqual(1, code)
        self.assertEqual(
            sorted([
                "GET /api/v1/export", "src/legacy/export.ts", "tests/test_export.py::TestExport::test_pdf",
                "tests/missing.py::test_x", "docs/**/*.rst", "/api/jobs/export-all",
            ]),
            self.anchors(report["stale"]),
        )
        reasons = {entry["anchor"]: entry["reason"] for entry in report["stale"]}
        self.assertIn("test_pdf", reasons["tests/test_export.py::TestExport::test_pdf"])
        self.assertIn("路径不存在", reasons["src/legacy/export.ts"])
        self.assertIn("文件不存在", reasons["tests/missing.py::test_x"])
        self.assertIn("通配路径", reasons["docs/**/*.rst"])
        self.assertEqual(8, len(report["live"]))

    def test_search_scope_excludes_documents_markdown_dependencies_secrets_and_binaries(self) -> None:
        self.write(
            "documents/glossary.md",
            "`OnlyInDocs` `OnlyInReadme` `OnlyInNodeModules` `OnlyInGenerated` `OnlyInEnv` `OnlyInBinary`\n",
        )
        self.write("documents/notes.md", "OnlyInDocs\n")
        self.write("README.md", "OnlyInReadme\n")
        self.write("node_modules/pkg/index.js", "OnlyInNodeModules\n")
        self.write("generated/models.py", "OnlyInGenerated = 1\n")
        self.write(".env", "OnlyInEnv=1\n")
        (self.root / "data.bin").write_bytes(b"\0\0OnlyInBinary")
        code, report = self.run_checker()
        self.assertEqual(1, code)
        self.assertEqual(
            ["OnlyInBinary", "OnlyInDocs", "OnlyInEnv", "OnlyInNodeModules", "OnlyInReadme"],
            self.anchors(report["stale"]),
        )
        _, excluded = self.run_checker("--exclude", "generated")
        self.assertIn("OnlyInGenerated", self.anchors(excluded["stale"]))
        _, with_markdown = self.run_checker("--search-markdown")
        self.assertNotIn("OnlyInReadme", self.anchors(with_markdown["stale"]))
        self.assertIn("OnlyInDocs", self.anchors(with_markdown["stale"]))

    def test_exit_codes_and_human_readable_output(self) -> None:
        self.assertEqual(2, self.run_plain()[0])
        self.assertEqual(2, self.run_plain("--docs", "../outside")[0])
        self.write("src/app.py", "kept = 1\n")
        self.write("documents/glossary.md", "| DE-001 | `kept` |\n| DE-002 | `removed` |\n")
        code, output = self.run_plain()
        self.assertEqual(1, code)
        self.assertIn("documents/glossary.md:2 `removed`", output)
        self.assertIn("锚点检查未通过", output)
        self.write("src/app.py", "kept = 1\nremoved = 2\n")
        code, output = self.run_plain("--verbose")
        self.assertEqual(0, code)
        self.assertIn("锚点检查通过", output)
        self.assertIn("`removed` → src/app.py", output)

    def test_rule_repository_templates_are_not_treated_as_project_facts(self) -> None:
        code, report = self.run_checker(root=ROOT)
        self.assertEqual(0, code)
        self.assertEqual([], report["documents"])
        for template in ("documents/glossary.md", "documents/data-flow.md", "documents/business-rules.md"):
            self.assertIn(template, report["skipped_templates"])


if __name__ == "__main__":
    unittest.main()
