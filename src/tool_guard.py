"""tool-hallucination-guard —— 工具幻觉调用防护。

灵感来自稀土掘金《AI Agent 开发者调研报告(2026年11月)》
(https://juejin.cn/post/7717844350726471720)：51.6% 的受访者提到"工具幻觉调用"——
Agent 编造不存在的工具或接口。本项目用纯标准库重写了一个功能聚焦的"工具调用守卫"：
维护工具注册表(含参数 schema)，对 Agent 发出的每一次工具调用做校验——工具是否存在、
参数名是否合法、必填参数是否齐全、类型是否正确；对拼错的工具名给出编辑距离最近的建议；
所有拦截记录进审计日志。零第三方依赖。

设计取舍：用编辑距离(Levenshtein)做模糊匹配给出建议，而不是直接执行相似工具——
守卫只做"拦截 + 建议"，绝不替 Agent 猜测并执行，避免二次幻觉。

另提供 GuardPolicy 策略开关：可放宽类型校验、容忍额外参数、开启 dry-run 只校验不执行，
便于在"严格生产"与"宽松调试"两种模式间切换。所有调用留存审计日志，可导出 JSON。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

TOKEN_RE = re.compile(r"[a-z0-9_]+")


def levenshtein(a: str, b: str) -> int:
    """编辑距离（动态规划，纯标准库实现）。"""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            cur.append(min(cur[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = cur
    return prev[-1]


def normalize(name: str) -> str:
    return TOKEN_RE.findall((name or "").lower())[0] if TOKEN_RE.findall((name or "").lower()) else ""


@dataclass
class ParamSpec:
    """参数规格。"""
    name: str
    kind: str = "str"       # str / int / float / bool / list
    required: bool = True

    def matches(self, value: Any) -> bool:
        checks = {
            "str": lambda v: isinstance(v, str),
            "int": lambda v: isinstance(v, int) and not isinstance(v, bool),
            "float": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
            "bool": lambda v: isinstance(v, bool),
            "list": lambda v: isinstance(v, (list, tuple)),
        }
        fn = checks.get(self.kind)
        return fn(value) if fn else True


@dataclass
class ToolSpec:
    """工具规格。"""
    name: str
    description: str
    params: list[ParamSpec] = field(default_factory=list)
    handler: Callable[..., str] | None = None

    def param_map(self) -> dict[str, ParamSpec]:
        return {p.name: p for p in self.params}


@dataclass
class CallResult:
    """一次工具调用的校验结果。"""
    ok: bool
    tool: str
    reason: str
    suggestion: str = ""
    output: str = ""
    at: float = 0.0


class ToolRegistry:
    """工具注册表：登记可用工具及其参数 schema。"""

    def __init__(self) -> None:
        self.tools: dict[str, ToolSpec] = {}

    def register(self, tool: ToolSpec) -> None:
        self.tools[normalize(tool.name)] = tool

    def get(self, name: str) -> ToolSpec | None:
        return self.tools.get(normalize(name))

    def names(self) -> list[str]:
        return sorted(self.tools)

    def nearest(self, name: str, top_k: int = 2) -> list[tuple[str, int]]:
        """编辑距离最近的工具名建议。"""
        n = normalize(name)
        scored = [(k, levenshtein(n, k)) for k in self.tools]
        scored.sort(key=lambda x: x[1])
        return scored[:top_k]


class GuardResult:
    """校验与执行结果（占位，兼容旧命名）。"""
    pass


@dataclass
class GuardPolicy:
    """守卫策略：控制校验严格度。"""
    strict_types: bool = True          # 是否严格校验参数类型
    allow_extra_args: bool = False     # 是否容忍未知参数
    max_suggestions: int = 2           # 工具名建议数量
    dry_run: bool = False              #  dry-run：只校验不执行

    def should_check_type(self) -> bool:
        return self.strict_types


class ToolGuard:
    """工具调用守卫：校验 -> 拦截或执行 -> 审计。"""

    def __init__(self, registry: ToolRegistry, policy: GuardPolicy | None = None) -> None:
        self.registry = registry
        self.policy = policy or GuardPolicy()
        self.audit: list[CallResult] = []

    def validate(self, tool_name: str, args: dict[str, Any]) -> tuple[bool, str, str, ToolSpec | None]:
        """返回 (是否合法, 原因, 建议, 工具规格)。"""
        tool = self.registry.get(tool_name)
        if tool is None:
            near = self.registry.nearest(tool_name)
            suggestion = "你是否想调用：" + "、".join(n for n, _ in near) if near else ""
            return False, f"工具 '{tool_name}' 不存在（疑似幻觉调用）", suggestion, None
        pmap = tool.param_map()
        for key in args:
            if key not in pmap:
                if self.policy.allow_extra_args:
                    continue
                near_keys = sorted(pmap, key=lambda k: levenshtein(key, k))
                sug = f"未知参数 '{key}'，是否应为 '{near_keys[0]}'？" if near_keys else f"未知参数 '{key}'"
                return False, sug, "", tool
        for p in tool.params:
            if p.required and p.name not in args:
                return False, f"缺少必填参数 '{p.name}'", "", tool
            if (p.name in args and self.policy.should_check_type()
                    and not p.matches(args[p.name])):
                return False, f"参数 '{p.name}' 类型错误，期望 {p.kind}", "", tool
        return True, "校验通过", "", tool

    def risk_level(self, tool_name: str, args: dict[str, Any]) -> str:
        """风险分级：不存在/参数幻觉=high，类型错误=medium，合法=low。"""
        ok, reason, _, _ = self.validate(tool_name, args)
        if ok:
            return "low"
        if "不存在" in reason or "未知参数" in reason:
            return "high"
        return "medium"

    def validate_batch(self, calls: list[tuple[str, dict[str, Any]]]) -> list[dict]:
        """批量只校验不执行，返回结果列表。"""
        out = []
        for name, args in calls:
            ok, reason, suggestion, _ = self.validate(name, args)
            out.append({"tool": name, "ok": ok, "reason": reason,
                        "suggestion": suggestion, "risk": self.risk_level(name, args)})
        return out

    def call(self, tool_name: str, args: dict[str, Any]) -> CallResult:
        """校验并执行工具调用；不合法时只拦截不执行。"""
        ok, reason, suggestion, tool = self.validate(tool_name, args)
        result = CallResult(ok=ok, tool=tool_name, reason=reason,
                            suggestion=suggestion, at=time.time())
        if ok and tool and tool.handler and not self.policy.dry_run:
            # 只把 schema 声明的参数传给 handler，避免额外参数导致 TypeError
            safe_args = {k: v for k, v in args.items() if k in tool.param_map()}
            try:
                result.output = tool.handler(**safe_args)
            except Exception as exc:  # noqa: BLE001 - 守卫需要兜住所有执行异常
                result.ok = False
                result.reason = f"工具执行异常：{exc}"
        self.audit.append(result)
        return result

    def blocked(self) -> list[CallResult]:
        return [r for r in self.audit if not r.ok]

    def stats(self) -> dict:
        total = len(self.audit)
        return {
            "total_calls": total,
            "allowed": sum(1 for r in self.audit if r.ok),
            "blocked": len(self.blocked()),
            "hallucinations": sum(1 for r in self.audit if "不存在" in r.reason),
            "block_rate": round(len(self.blocked()) / total, 3) if total else 0.0,
        }

    def export_audit(self) -> str:
        rows = []
        for r in self.audit:
            rows.append({
                "ok": r.ok, "tool": r.tool, "reason": r.reason,
                "suggestion": r.suggestion, "output": r.output,
            })
        return json.dumps(rows, ensure_ascii=False, indent=2)


def build_demo_registry() -> ToolRegistry:
    """构造演示用工具注册表。"""
    reg = ToolRegistry()
    reg.register(ToolSpec(
        name="search_web", description="联网搜索",
        params=[ParamSpec("query", "str", True), ParamSpec("limit", "int", False)],
        handler=lambda query, limit=3: f"搜索 '{query}' 命中 {limit} 条结果",
    ))
    reg.register(ToolSpec(
        name="read_file", description="读取文件",
        params=[ParamSpec("path", "str", True)],
        handler=lambda path: f"已读取文件 {path}",
    ))
    reg.register(ToolSpec(
        name="calculate", description="计算器",
        params=[ParamSpec("expr", "str", True)],
        handler=lambda expr: f"{expr} = 42",
    ))
    return reg


def demo() -> None:
    print("=" * 64)
    print(" tool-hallucination-guard · 工具幻觉调用防护演示")
    print("=" * 64)
    guard = ToolGuard(build_demo_registry())

    print("\n[1] 合法调用")
    r = guard.call("search_web", {"query": "AI agent", "limit": 5})
    print(f"  [{r.ok}] search_web -> {r.output}")

    print("\n[2] 幻觉调用：工具不存在")
    r = guard.call("search_webb", {"query": "test"})
    print(f"  [{r.ok}] {r.reason}")
    print(f"         建议：{r.suggestion}")

    print("\n[3] 幻觉调用：编造的参数")
    r = guard.call("read_file", {"filename": "a.txt"})
    print(f"  [{r.ok}] {r.reason}")

    print("\n[4] 类型错误：limit 传了字符串")
    r = guard.call("search_web", {"query": "x", "limit": "5"})
    print(f"  [{r.ok}] {r.reason}")

    print("\n[5] 缺少必填参数")
    r = guard.call("calculate", {})
    print(f"  [{r.ok}] {r.reason}")

    print("\n[6] 风险分级")
    for name, args in [("search_web", {"query": "x"}),
                       ("search_webb", {}), ("calculate", {"x": 1})]:
        print(f"  {name}: {guard.risk_level(name, args)}")

    print("\n[7] 批量校验（dry-run，不执行）")
    batch = guard.validate_batch([
        ("read_file", {"path": "a.txt"}),
        ("read_file", {"wrong": "a.txt"}),
    ])
    for row in batch:
        print(f"  {row['tool']}: ok={row['ok']} risk={row['risk']}")

    print("\n[8] 统计")
    s = guard.stats()
    print(f"  总调用={s['total_calls']} 放行={s['allowed']} 拦截={s['blocked']} "
          f"幻觉={s['hallucinations']} 拦截率={s['block_rate']:.0%}")
    print("\n演示完成。")


def main() -> None:
    ap = argparse.ArgumentParser(description="Agent 工具幻觉调用防护")
    ap.add_argument("--demo", action="store_true", help="运行内置演示")
    args = ap.parse_args()
    if args.demo or True:
        demo()


if __name__ == "__main__":
    main()
