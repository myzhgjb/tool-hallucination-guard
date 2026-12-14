"""tool-hallucination-guard 单元测试。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import tool_guard as tg


class LevenshteinTests(unittest.TestCase):
    def test_identical(self):
        self.assertEqual(tg.levenshtein("abc", "abc"), 0)

    def test_one_edit(self):
        self.assertEqual(tg.levenshtein("abc", "abd"), 1)

    def test_empty(self):
        self.assertEqual(tg.levenshtein("", "abc"), 3)

    def test_normalize(self):
        self.assertEqual(tg.normalize("Search-Web!"), "search")


class ParamSpecTests(unittest.TestCase):
    def test_str_ok(self):
        self.assertTrue(tg.ParamSpec("q", "str").matches("hello"))

    def test_int_rejects_bool(self):
        self.assertFalse(tg.ParamSpec("n", "int").matches(True))

    def test_int_ok(self):
        self.assertTrue(tg.ParamSpec("n", "int").matches(5))

    def test_list_ok(self):
        self.assertTrue(tg.ParamSpec("x", "list").matches([1, 2]))


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.g = tg.ToolGuard(tg.build_demo_registry())

    def test_valid_call(self):
        r = self.g.call("search_web", {"query": "x"})
        self.assertTrue(r.ok)

    def test_hallucinated_tool(self):
        r = self.g.call("search_webb", {"query": "x"})
        self.assertFalse(r.ok)
        self.assertIn("不存在", r.reason)

    def test_suggestion_present(self):
        r = self.g.call("search_webb", {})
        self.assertIn("search_web", r.suggestion)

    def test_unknown_param(self):
        r = self.g.call("read_file", {"filename": "a"})
        self.assertFalse(r.ok)
        self.assertIn("未知参数", r.reason)

    def test_missing_required(self):
        r = self.g.call("calculate", {})
        self.assertFalse(r.ok)
        self.assertIn("缺少必填", r.reason)

    def test_type_error(self):
        r = self.g.call("search_web", {"query": "x", "limit": "5"})
        self.assertFalse(r.ok)
        self.assertIn("类型错误", r.reason)

    def test_allow_extra_args_policy(self):
        g = tg.ToolGuard(tg.build_demo_registry(), tg.GuardPolicy(allow_extra_args=True))
        r = g.call("read_file", {"path": "a", "extra": 1})
        self.assertTrue(r.ok)

    def test_dry_run_no_output(self):
        g = tg.ToolGuard(tg.build_demo_registry(), tg.GuardPolicy(dry_run=True))
        r = g.call("search_web", {"query": "x"})
        self.assertTrue(r.ok)
        self.assertEqual(r.output, "")

    def test_risk_level(self):
        self.assertEqual(self.g.risk_level("search_web", {"query": "x"}), "low")
        self.assertEqual(self.g.risk_level("nope", {}), "high")

    def test_batch_validate(self):
        rows = self.g.validate_batch([("search_web", {"query": "x"}), ("nope", {})])
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0]["ok"])
        self.assertFalse(rows[1]["ok"])

    def test_stats_and_audit(self):
        self.g.call("search_web", {"query": "x"})
        self.g.call("nope", {})
        s = self.g.stats()
        self.assertEqual(s["total_calls"], 2)
        self.assertEqual(s["blocked"], 1)
        import json
        data = json.loads(self.g.export_audit())
        self.assertEqual(len(data), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
