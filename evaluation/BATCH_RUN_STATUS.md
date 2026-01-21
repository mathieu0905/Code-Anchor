# 🚀 批量运行进行中

## 运行参数

```bash
命令: python scripts/generate_repair_patches.py --num-workers 32 --save-trace
PID: 1541459
日志: /tmp/repair_full_run.log
```

## 任务规模

- **任务数**: 60个 (定位improved的任务)
- **配置**: baseline + annotated
- **总运行数**: 120次 (60 × 2)
- **并行度**: 32 workers

## 预期结果

### 输出位置
```
/home/zhihao/hdd/pa4agent/LocAgent/evaluation/generated_patches/
├── traces/                                      (实时写入)
│   ├── trace_*.baseline.jsonl
│   └── trace_*.annotated.jsonl
├── outputs/                                     (codex完成后)
│   ├── codex_*.baseline.json
│   ├── codex_*.annotated.json
│   └── generation_summary.json
├── *.baseline.patch                             (最终patch)
├── *.annotated.patch
├── predictions_baseline.jsonl                   (SWE-bench格式)
├── predictions_annotated.jsonl
├── generation_summary.baseline.json
└── generation_summary.annotated.json
```

### 时间估算
- **单任务平均**: 2-10分钟/配置
- **串行总时间**: 120 × 5分钟 = 10小时
- **32并行**: 10小时 / 32 ≈ **20-40分钟**

### 成功率预期
- **Trace生成**: ~95% (codex运行成功)
- **Patch生成**: ~70-80% (codex实际修改了文件)
- **Patch有效**: ~60-70% (生成了非空patch)

## 实时监控

### 快速查看进度
```bash
scripts/monitor_repair_progress.sh
```

### 持续监控（每10秒刷新）
```bash
watch -n 10 scripts/monitor_repair_progress.sh
```

### 查看主日志
```bash
tail -f /tmp/repair_full_run.log
```

### 查看某个trace
```bash
# 查看正在运行的trace
ls -lt /home/zhihao/hdd/pa4agent/LocAgent/evaluation/generated_patches/traces/*.jsonl | head -5

# 实时查看
tail -f /home/zhihao/hdd/pa4agent/LocAgent/evaluation/generated_patches/traces/trace_django__django-15061.annotated.jsonl
```

## 常见问题

### Q: 如何知道运行完成？
**A**:
```bash
# 检查进程
ps aux | grep 1541459

# 检查完成数量
scripts/monitor_repair_progress.sh
# 当显示 "Total: 120 / 120 (100%)" 即完成
```

### Q: 中途失败了怎么办？
**A**: 脚本会跳过已完成的任务，直接重新运行即可：
```bash
python scripts/generate_repair_patches.py --num-workers 32 --save-trace
```

### Q: 想要更快？
**A**: 可以增加worker数量（但注意git冲突风险）：
```bash
# 重启前先杀掉当前进程
kill 1541459

# 使用更多worker
python scripts/generate_repair_patches.py --num-workers 64 --save-trace
```

### Q: 想要更稳定？
**A**: 减少worker数量：
```bash
kill 1541459
python scripts/generate_repair_patches.py --num-workers 16 --save-trace
```

## 完成后的步骤

### 1. 检查生成统计
```bash
cat /home/zhihao/hdd/pa4agent/LocAgent/evaluation/generated_patches/outputs/generation_summary.json
```

### 2. 验证predictions格式
```bash
head -5 /home/zhihao/hdd/pa4agent/LocAgent/evaluation/generated_patches/predictions_baseline.jsonl
head -5 /home/zhihao/hdd/pa4agent/LocAgent/evaluation/generated_patches/predictions_annotated.jsonl
```

### 3. 查看生成的patch
```bash
# 统计patch数量
ls /home/zhihao/hdd/pa4agent/LocAgent/evaluation/generated_patches/*.patch | wc -l

# 查看patch大小分布
ls -lh /home/zhihao/hdd/pa4agent/LocAgent/evaluation/generated_patches/*.patch | awk '{print $5}' | sort -h

# 查看某个patch
cat /home/zhihao/hdd/pa4agent/LocAgent/evaluation/generated_patches/pylint-dev__pylint-7114.baseline.patch
```

### 4. 运行SWE-bench评估
```bash
# 使用生成的predictions文件
python -m swebench.harness.run_evaluation \
  --predictions_path /home/zhihao/hdd/pa4agent/LocAgent/evaluation/generated_patches/predictions_baseline.jsonl \
  --swe_bench_tasks princeton-nlp/SWE-bench_Lite \
  --output_dir /home/zhihao/hdd/pa4agent/LocAgent/evaluation/repair_results/baseline

# Annotated
python -m swebench.harness.run_evaluation \
  --predictions_path /home/zhihao/hdd/pa4agent/LocAgent/evaluation/generated_patches/predictions_annotated.jsonl \
  --swe_bench_tasks princeton-nlp/SWE-bench_Lite \
  --output_dir /home/zhihao/hdd/pa4agent/LocAgent/evaluation/repair_results/annotated
```

## 磁盘空间

预期使用：
- Traces: ~100-200MB (JSONL格式，包含完整交互)
- Patches: ~500KB-1MB (纯文本diff)
- Outputs: ~5-10MB (JSON结果)

**总计**: ~200-300MB

## 当前状态 (实时)

运行监控脚本查看最新状态：
```bash
scripts/monitor_repair_progress.sh
```

---

**启动时间**: $(date)
**预计完成**: 30-60分钟后
**监控命令**: `watch -n 10 scripts/monitor_repair_progress.sh`
