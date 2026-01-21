# SWE-bench 评估脚本

## ⚡ 推荐：远程提交（快速，无需Docker）

使用SWE-bench远程API，几分钟内完成评估！

### 快速测试（3条数据）
```bash
./submit_3samples.sh normal      # 提交normal配置
./submit_3samples.sh annotated   # 提交annotated配置
```
约3-5分钟完成，使用dev split（不消耗test配额）

### 提交所有数据
```bash
./submit_remote.sh normal        # 提交所有normal patches
./submit_remote.sh annotated     # 提交所有annotated patches
```
约10-15分钟完成

### 查看提交记录
```bash
./list_submissions.sh
```

---

## 本地评估（备用方案，需要Docker，较慢）

如果需要本地评估：

## 快速开始

### 1. 快速测试（推荐首次运行）
```bash
./eval_single.sh
```
评估单个instance（约3-5分钟）

### 2. 小批量测试（3条数据）
```bash
./eval_3samples.sh normal       # normal配置
./eval_3samples.sh annotated    # annotated配置
```
约10-15分钟

### 3. 中等规模（10条数据）
```bash
./eval_10samples.sh normal
./eval_10samples.sh annotated
```
约30-40分钟（会询问确认）

### 4. 完整评估（所有patches）
```bash
./eval_all.sh normal
./eval_all.sh annotated
```
约2-4小时（后台运行，会询问确认）

## 查看结果

### 查看所有评估运行
```bash
./eval_view_results.sh
```

### 比较normal和annotated
```bash
./eval_compare.sh 3samples    # 比较3samples结果
./eval_compare.sh 10samples   # 比较10samples结果
./eval_compare.sh all         # 比较完整评估结果
```

## 监控进度

完整评估运行在后台时，可以监控日志：
```bash
tail -f ../../evaluation/eval_normal_all.log
tail -f ../../evaluation/eval_annotated_all.log
```

## 结果位置

- **评估结果**: `~/swe-bench-results/<run_id>/`
- **日志文件**: `../../evaluation/eval_<config>_all.log`
- **Predictions**: `../generated_patches/predictions_<config>.jsonl`

## 注意事项

### 远程提交
- **配额限制**:
  - swe-bench_lite test: 9次剩余
  - swe-bench_lite dev: 10次剩余
- **建议流程**: 先用dev split测试，确认无误后再用test split
- Patch文件是使用 **gpt-5.2-high** 模型生成的
- 有两种配置：
  - **normal**: 未使用注释的localization
  - **annotated**: 使用了注释的localization
- Predictions中的 `model_name_or_path` 格式为：`gpt-5.2-high_<config>`

### 本地评估

## 详细文档

更多信息请查看项目根目录下的 `EVAL_SCRIPTS_GUIDE.md`
