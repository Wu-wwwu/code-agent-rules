"""四版内容收束的文本契约；这些检查不代替真实 Agent 行为评测。"""

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
EDITIONS = ("mini/agent.md", "lite/agent.md", "rules/agent.md", "self/core.md")


def read_rule(relative_path: str) -> str:
    return (ROOT / relative_path).read_text(encoding="utf-8")


def section(policy: str, heading: str) -> str:
    return policy.split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]


def convergence_clause(policy: str) -> str:
    # Mini 另有完成条件；这里只取定义检查和两个处理分支的条款。
    return next(line for line in policy.replace("**", "").splitlines() if "内容收束判定：" in line)


class ContentConvergenceTests(unittest.TestCase):
    def test_text_delivery_does_not_require_a_file_write(self) -> None:
        steps = section(read_rule("mini/agent.md"), "执行节点")
        self.assertRegex(steps, r"\*\*完成\*\*：[^\n]*文本交付还须完成内容收束判定")
        gates = section(read_rule("lite/agent.md"), "完成条件（全部满足才声明完成）")
        self.assertIn("文本交付已做内容收束判定", gates)
        for path, heading in (("rules/agent.md", "7. 完成与禁止行为"), ("self/core.md", "4. 安全与完成")):
            with self.subTest(path=path):
                completion = section(read_rule(path), heading)
                general = completion.partition("涉及代码、配置、生成物或测试辅助写入时")[0]
                self.assertIn("**内容收束判定**", general)
                self.assertIn("只在对话中交付", convergence_clause(general))

    def test_text_and_trigger_categories_are_in_the_check_itself(self) -> None:
        for path in EDITIONS:
            with self.subTest(path=path):
                scope, triggers = convergence_clause(read_rule(path)).split("混入", 1)
                for kind in ("规则", "方法", "项目文档", "说明", "报告"):
                    self.assertIn(kind, scope)
                checklist = re.split(r"[。；]", triggers, maxsplit=1)[0]
                for item in ("验证记录", "确认过程", "日期", "用户原话", "任务来源", "历史背景", "流程叙事"):
                    self.assertIn(item, checklist)

    def test_lite_retains_evidence_needed_for_validity_or_audit(self) -> None:
        policy = read_rule("lite/agent.md")
        self.assertIn("按「记录内容与适用性」", convergence_clause(policy))
        self.assertRegex(policy, r"\*\*记录内容与适用性\*\*：[^\n]*有效期、审计[^\n]*才保留")

    def test_direct_rewrite_requires_authorization_semantics_and_readback(self) -> None:
        for path in EDITIONS:
            with self.subTest(path=path):
                clause = convergence_clause(read_rule(path))
                self.assertRegex(
                    clause,
                    r"(?:已授权|写入在授权范围内)[且、]不改变业务语义时[^。；]*"
                    r"只保留业务规则、方式方法、必要依据和当前观察结果[^。；]*回读",
                )

    def test_unsafe_or_uncertain_rewrite_only_reports_a_suggestion(self) -> None:
        for path in EDITIONS:
            with self.subTest(path=path):
                clause = convergence_clause(read_rule(path))
                self.assertRegex(
                    clause,
                    r"(?:未授权|超出授权)、会改变语义或(?:判断不确定|无法判断)时，?不改写"
                    r"[^。；]*待收束内容[^。；]*适用规则[^。；]*判断依据",
                )

    def test_convergence_is_a_field_in_the_final_result_template(self) -> None:
        for path in EDITIONS:
            with self.subTest(path=path):
                contract = section(read_rule(path), "最终结果契约")
                template = contract.split("```text\n", 1)[1].split("\n```", 1)[0]
                field = next(line for line in template.splitlines() if line.startswith("convergence:"))
                values, _, note = field.partition("#")
                self.assertEqual("convergence: none | applied | suggested", values.strip())
                self.assertIn("仅文本交付或文档写入", note)
                self.assertIn("suggested 须列待收束内容、适用规则和判断依据", note)


if __name__ == "__main__":
    unittest.main()
