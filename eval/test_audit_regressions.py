"""审核修订的跨版本文本契约；不替代独立 Agent 行为评测。"""

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
EDITIONS = ("mini", "lite", "rules", "self")
CORE = ("mini/agent.md", "lite/agent.md", "rules/agent.md", "self/core.md")
SECURITY = CORE + (
    "mini/methods/security.md", "lite/methods/security.md",
    "rules/coding-principles.md", "self/security.md",
)
RECORD_CONDITIONS = (
    "mini/methods/decision-recall.md", "lite/methods/decision-recall.md",
    "rules/business-analysis.md",
)


def read_rule(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def edition_rule_files():
    for edition in EDITIONS:
        for path in sorted((ROOT / edition).rglob("*.md")):
            yield path.relative_to(ROOT).as_posix()


class AuditRegressionTests(unittest.TestCase):
    def assert_contracts(self, paths, required, forbidden=()) -> None:
        for path in paths:
            policy = read_rule(path)
            for text in required:
                with self.subTest(path=path, required=text):
                    self.assertIn(text, policy)
            for text in forbidden:
                with self.subTest(path=path, forbidden=text):
                    self.assertNotIn(text, policy)

    def test_connections_distinguish_public_config_without_weakening_secrets(self) -> None:
        self.assert_contracts(SECURITY, (
            "含秘密或敏感端点的连接配置不得硬编码、提交或写入日志",
            "非敏感连接配置可以提交", "生产环境连接配置默认按敏感信息处理",
            "测试与生产的配置、凭据和端点必须分离",
            "测试不得使用生产凭据或访问生产资源", "日志仍须脱敏",
        ), ("或连接信息写入代码", "和连接信息不得", "和连接字符串不得"))

    def test_core_and_methods_respect_document_write_authorization(self) -> None:
        self.assert_contracts(CORE + (
            "mini/methods/project-documents.md", "lite/methods/project-documents.md",
            "rules/data-flow-methodology.md", "rules/destructive-analysis.md",
            "mini/methods/destructive-analysis.md", "lite/methods/destructive-analysis.md",
            "self/change.md", "self/context.md", "rules/document-init.md",
        ), ("未获授权时不写入", "建议更新内容和未同步状态"))

    def test_every_document_write_point_carries_authorization(self) -> None:
        write_point = re.compile(r"写入.{0,40}变更审计记录|按已验证事实更新")
        for path in edition_rule_files():
            for line in read_rule(path).splitlines():
                if write_point.search(line):
                    with self.subTest(path=path, line=line[:30]):
                        self.assertRegex(line, "授权范围内|未获授权时不写入")


    def test_irreversible_actions_have_explicit_exception_path(self) -> None:
        self.assert_contracts(CORE[:3], (
            "默认选择可撤销路径", "确需不可逆动作时", "覆盖不可逆部分的明确授权",
        ), ("最小、可撤销、可验证",))

    def test_isolation_is_for_testing_not_prohibiting_approved_real_changes(self) -> None:
        self.assert_contracts(("mini/methods/security.md", "lite/methods/security.md"), (
            "迁移/备份/权限变化的预演", "不执行这些测试或预演",
            "真实迁移、备份和权限变化", "获批目标、范围、复原方式和停止条件",
            "取得明确授权",
        ))


    def test_performance_separates_relative_absolute_and_collection_goals(self) -> None:
        self.assert_contracts((
            "mini/methods/performance-evidence.md", "lite/methods/performance-evidence.md",
            "rules/coding-principles.md",
        ), ("相对优化", "前后对照", "绝对性能", "观察窗口",
            "非优化交付", "自身可观察成功标准"),
            ("不得声称性能改善或性能目标达成",))

    def test_explicit_records_are_distinct_from_automatic_archiving(self) -> None:
        self.assert_contracts(RECORD_CONDITIONS, (
            "Agent 自动新建独立决策记录时", "用户或有效项目规范明确要求特定独立记录时",
            "不受上述自动建档条件限制", "在授权范围内创建", "不得伪造权衡、证据或历史",
        ))
        self.assert_contracts(("self/core.md",), (
            "用户或有效项目规范明确要求特定独立记录时", "在授权范围内按该要求创建",
        ), ("若项目另有独立建档要求",))
        self.assert_contracts(("lite/methods/business-rules.md",), (), ("用户要求或用户确认执行",))

    def test_record_paths_defer_to_single_condition_definition(self) -> None:
        exclusive = re.compile(r"只有[^。；]*?(?:「新建决策条件」|独立建档条件)")
        for path in edition_rule_files():
            with self.subTest(path=path):
                self.assertIsNone(exclusive.search(read_rule(path)))

    def test_shared_object_analysis_is_routable_in_mini_and_lite(self) -> None:
        signal = "修改有其他持有者的可变对象"
        for edition in ("mini", "lite"):
            with self.subTest(edition=edition):
                rows = [line for line in read_rule(f"{edition}/triggers.md").splitlines()
                        if "`methods/data-entity-analysis.md`" in line]
                self.assertEqual(len(rows), 1)
                self.assertIn(signal, rows[0])
                method = read_rule(f"{edition}/methods/data-entity-analysis.md")
                entry = next(line for line in method.splitlines() if line.startswith(">"))
                self.assertIn(signal, entry)
                for phrase in ("所有权", "引用传播", "原地修改"):
                    self.assertIn(phrase, method)

    def test_abstraction_checks_candidate_core_and_falls_back_to_local(self) -> None:
        self.assert_contracts(("rules/coding-principles.md",), (
            "或两者无法比较，保留局部直接实现",
        ), ("以收益而非偏好决定",))
        self.assert_contracts(("mini/methods/neutral-design.md",), (
            "逐项核对拟抽取的部分，而不是整个调用点",
            "可抽取纯规则核心并保留各自数据访问", "无法比较时保留局部实现",
        ), ("外部依赖是否同类",))


if __name__ == "__main__":
    unittest.main()
