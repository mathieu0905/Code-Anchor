---
name: rq4-trace-inefficiency
description: 面向 LocAgent RQ4 的 Pattern‑Effi：基于 `count_*` 重复运行的两两对比，挖掘可在线触发的轨迹低效模式；维护可增量更新的 detector+handler 池，并导出 Python 可用的规则。 (project)
allowed-tools: Bash, Read, Write, Edit, Grep, Glob
---

# Pattern‑Effi（RQ4）：轨迹语义对比 → Detector → Handler

**核心理念**：利用模型的语义理解能力，直接对比 low-token 和 high-token 的 trace，找出导致低效的**语义分歧点**，而不是机械化的统计指标。

## 数据布局

```
count_0/{trace/trace_<instance_id>.jsonl, predictions/, structured/, metadata.json}
count_1/{...}
...
rq4_trace_inefficiency_out/comparisons/pairs.jsonl  ← 必须比较的 pair 列表
compare.jsonl  ← 每对比较的分析结果（追加写入）
```

## Trace 格式

每个 trace 是 JSONL，关键事件类型：
- `item.completed` + `item.type == "command_execution"`：命令执行（核心 step）
- `item.completed` + `item.type == "reasoning"`：推理过程
- `item.completed` + `item.type == "agent_message"`：最终输出

命令执行的关键字段：
```json
{
  "type": "item.completed",
  "item": {
    "type": "command_execution",
    "command": "/bin/bash -lc 'bash -lc \"rg -n 'dropna' seaborn\"'",
    "aggregated_output": "...",
    "exit_code": 0
  }
}
```

## 工作流程

### 1）获取必须比较的 pairs

运行脚本生成 pairs（如果还没有）：
```bash
python .claude/skills/rq4-trace-inefficiency/scripts/trace_inefficiency_analyzer.py --root . --k 1 --out-dir rq4_trace_inefficiency_out
```

pairs.jsonl 每行包含：
- `instance_id`：问题实例
- `low`：低 token run（`run_id`, `total_tokens`, `trace_path`）
- `high`：高 token run（`run_id`, `total_tokens`, `trace_path`）
- `token_ratio`：high/low 的 token 比值
- `delta_high_minus_low`：各项指标差异

### 2）语义对比分析（核心）

对每个 pair，**直接读取两条 trace**，做语义级别的对比：

**步骤 A：提取两条 trace 的行为序列**

读取 trace 文件，提取每个 step 的：
- 命令内容（从 wrapper 中提取实际命令）
- 推理意图（reasoning 的 text）
- 输出大小和内容摘要

**步骤 B：找到语义分歧点 t***

对比两条 trace，找到**最早的语义分歧**：
- Low trace 在第 t 步做了什么？
- High trace 在第 t 步做了什么？
- 从哪一步开始，high trace 开始"走偏"？

**步骤 C：识别低效模式**

分析 high trace 在 t* 之后的行为，识别具体的低效模式：

| 模式名称 | 语义特征 | 示例 |
|---------|---------|------|
| `topic_drift` | 搜索/阅读偏离主题的关键词或文件 | 搜索 "dropna" 而不是直接定位目标函数 |
| `irrelevant_file_read` | 读取与任务无关的文件 | 读 aggregation.py 而任务是修 regression.py |
| `context_bloat` | 读取巨大文件/输出，浪费 context | sed 读取 700-1200 行，输出 18k 字符 |
| `search_without_hypothesis` | 无目的的广泛搜索 | 连续多个 rg 搜索不同关键词 |
| `repeated_file_visit` | 反复访问同一文件 | 多次 sed 同一文件的不同区间 |
| `test_before_understand` | 还没理解代码就开始跑测试 | 早期就 pytest 全量测试 |
| `edit_without_verification` | 编辑后不验证就继续编辑 | 连续多次 sed/patch 同一文件 |

**步骤 D：生成 Detector 规则**

每个识别出的模式，生成可在线触发的 detector：

```json
{
  "pattern_id": "topic_drift_search",
  "category": "noisy_exploration",
  "description": "搜索偏离主题的关键词",
  "detector": {
    "type": "semantic",
    "trigger": "当搜索关键词与任务描述中的核心概念无关时",
    "window": 3,
    "examples": [
      "任务是修复 PolyFit，但搜索 'dropna' 而不是 'PolyFit'"
    ]
  },
  "handler": {
    "action": "重新聚焦到任务核心概念",
    "prompt": "当前搜索似乎偏离了主题。请回顾任务目标，搜索与 {core_concept} 直接相关的内容。"
  },
  "evidence": {
    "instance_id": "mwaskom__seaborn-3010",
    "low_run": "count_1",
    "high_run": "count_3",
    "t_star": 4,
    "description": "Low trace 直接定位 PolyFit；High trace 在第4步开始搜索 dropna，导致读取不相关文件"
  }
}
```

### 3）输出格式

每对比较完成后，追加一条记录到 `compare.jsonl`：

```json
{
  "instance_id": "mwaskom__seaborn-3010",
  "low_run_id": "count_1",
  "high_run_id": "count_3",
  "token_ratio": 2.21,
  "t_star": 4,
  "divergence_description": "High trace 在第4步开始搜索 'dropna'，偏离了 PolyFit 主题",
  "patterns_detected": [
    {
      "pattern": "topic_drift",
      "step": 4,
      "evidence": "搜索 'dropna' 而任务是修复 PolyFit"
    },
    {
      "pattern": "irrelevant_file_read",
      "step": 5,
      "evidence": "读取 aggregation.py，与 PolyFit 无关"
    },
    {
      "pattern": "context_bloat",
      "step": 9,
      "evidence": "读取 plot.py 700-1200行，输出 18k 字符"
    }
  ],
  "detector_rules": [
    {
      "rule_id": "topic_drift_search",
      "trigger_condition": "搜索关键词与任务核心概念不匹配",
      "handler": "重新聚焦到任务核心概念"
    }
  ],
  "low_trace_summary": "ls → sed regression.py → rg PolyFit tests → sed test_regression.py (4步，直接定位)",
  "high_trace_summary": "ls → rg class PolyFit → sed regression.py → rg dropna → sed aggregation.py → ... (9步，发散)"
}
```

## 四类宏观低效 + 语义子类

### 1. noisy_exploration（噪声探索）
- `topic_drift`：搜索/阅读偏离任务主题
- `irrelevant_file_read`：读取与任务无关的文件
- `search_without_hypothesis`：无假设驱动的广泛搜索
- `shallow_multi_file_peek`：浅层扫描多个文件但不深入

### 2. loop_behavior（循环行为）
- `repeated_file_visit`：反复访问同一文件
- `repeated_search_pattern`：重复相似的搜索
- `edit_undo_cycle`：编辑后撤销的循环
- `retry_without_change`：失败后无策略变化的重试

### 3. tooling_inefficiency（工具低效）
- `context_bloat`：读取过大的文件/输出
- `unscoped_search`：搜索范围过大
- `fragmented_read`：碎片化的小范围读取
- `redundant_command`：冗余的命令执行

### 4. excessive_self_testing（过度测试）
- `premature_testing`：理解不足就开始测试
- `broad_test_run`：跑全量测试而非最小验证
- `test_edit_loop`：围绕测试反复修改

## 核心原则

1. **语义优先**：不要只看统计指标，要理解 trace 的语义意图
2. **对比分析**：通过 low vs high 的对比，找出真正导致低效的行为
3. **可触发规则**：每个 pattern 必须有可在运行时检测的 detector
4. **具体 handler**：每个 detector 必须有具体可执行的干预建议

## 使用方法

```
/rq4-trace-inefficiency
```

模型会：
1. 读取 pairs.jsonl 获取必须比较的 pair 列表
2. 对每个 pair，读取两条 trace 做语义对比
3. 识别分歧点和低效模式
4. 生成 detector 规则
5. 追加结果到 compare.jsonl
