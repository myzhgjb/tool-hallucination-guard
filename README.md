# tool-hallucination-guard（工具幻觉调用防护）

## 1. 项目介绍

稀土掘金《[AI Agent 开发者调研报告(2026年11月)](https://juejin.cn/post/7717844350726471720)》指出：**51.6% 的受访者遇到"工具幻觉调用"——Agent 编造不存在的工具或接口**。本项目实现一个工具调用守卫：维护工具注册表（含参数 schema），对每次调用校验"工具是否存在、参数名是否合法、必填是否齐全、类型是否正确"，对拼错的工具名用编辑距离给出最近建议，所有拦截进审计日志。纯 Python 标准库，零依赖。

## 2. 核心架构

- **ToolSpec / ParamSpec**：工具与参数规格，`kind` 支持 str/int/float/bool/list，`matches()` 做类型校验（int 明确排除 bool）。
- **ToolRegistry**：工具注册表，工具名归一化；`nearest()` 用 Levenshtein 编辑距离给出拼写建议。
- **ToolGuard**：校验→拦截或执行→审计；`call()` 只把 schema 声明的参数传给 handler，避免额外参数触发 TypeError。
- **GuardPolicy**：策略开关——严格类型、是否容忍额外参数、建议数量、dry-run（只校验不执行）。
- **风险分级**：不存在/未知参数=high，类型错误=medium，合法=low；支持批量 dry-run 校验。
- **设计取舍**：守卫只做"拦截+建议"，绝不替 Agent 猜着执行，避免二次幻觉。

## 3. 目录结构

```
tool-hallucination-guard/
├── src/tool_guard.py                # 核心实现（300 行，零第三方依赖）
├── tests/test_tool_guard.py         # 19 项 unittest
├── tests/make_screenshots.py        # 截图脚本
├── screenshots/                     # 01-tests.png / 02-demo.png
├── README.md
└── .gitignore
```

## 4. 运行过程（真实实测输出）

```bash
python -m unittest discover -s tests -v   # Ran 19 tests ... OK
python src/tool_guard.py --demo
```

实测输出节选：

```
[1] 合法调用
  [True] search_web -> 搜索 'AI agent' 命中 5 条结果
[2] 幻觉调用：工具不存在
  [False] 工具 'search_webb' 不存在（疑似幻觉调用）
         建议：你是否想调用：search_web、read_file
[3] 幻觉调用：编造的参数
  [False] 未知参数 'filename'，是否应为 'path'？
[4] 类型错误：limit 传了字符串
  [False] 参数 'limit' 类型错误，期望 int
[5] 缺少必填参数
  [False] 缺少必填参数 'expr'
[6] 风险分级
  search_web: low / search_webb: high / calculate: high
[8] 统计
  总调用=5 放行=1 拦截=4 幻觉=1 拦截率=80%
```

## 5. 截图说明

- `screenshots/01-tests.png`：19 项测试全部通过。
- `screenshots/02-demo.png`：合法调用与四类幻觉拦截的完整输出，微软雅黑渲染中文。

## 6. 与参考项目的差距 + 许可

参考来源是调研报告中"工具幻觉调用"这一真实痛点（非某个具体开源项目）。本项目是确定性 schema 校验，不做语义级工具意图识别，也不接真实 LLM 输出解析。生产级方案通常结合 JSON Schema、函数调用校验与重试引导；本项目定位为"守卫机制"的可运行教学样本。

**许可**：MIT License。
