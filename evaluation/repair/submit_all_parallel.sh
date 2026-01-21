#!/bin/bash
# 并行提交所有patch到SWE-bench远程评估
# - lite normal (60)
# - lite annotated (60)
# - verified normal (86)
# - verified annotated (86)

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$(dirname "$SCRIPT_DIR")")"

cd "$PROJECT_ROOT"

# 加载环境变量
if [ -f .env ]; then
    export $(grep SWEBENCH_API_KEY .env | xargs)
fi

# 检查API key
if [ -z "$SWEBENCH_API_KEY" ]; then
    echo "✗ SWEBENCH_API_KEY not found in .env file"
    exit 1
fi

TIMESTAMP=$(date +%Y%m%d_%H%M%S)

echo "========================================"
echo "Parallel Batch Submission to SWE-bench"
echo "========================================"
echo ""
echo "Plans:"
echo "  1. lite_normal      (60 samples)"
echo "  2. lite_annotated   (60 samples)"
echo "  3. verified_normal  (86 samples)"
echo "  4. verified_annotated (86 samples)"
echo ""
echo "Total: 292 samples (all available patches)"
echo "Execution: Parallel (all 4 groups simultaneously)"
echo ""

# 检查配额
echo "Current quota:"
sb-cli get-quotas
echo ""

# 询问确认
read -p "Proceed with all 4 parallel submissions? [y/N]: " -n 1 -r
echo ""
if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    echo "Aborted."
    exit 0
fi

# 创建报告目录
mkdir -p evaluation/sb_reports
mkdir -p evaluation/sb_reports/logs

echo ""
echo "========================================"
echo "Starting parallel submissions..."
echo "========================================"
echo ""

# 定义提交函数
submit_group() {
    local dataset=$1
    local config=$2
    local patches_dir=$3
    local log_file=$4

    echo ">>> [$(date +%H:%M:%S)] Starting ${dataset}_${config}..." | tee -a "$log_file"

    # 生成predictions
    python scripts/create_predictions.py \
        --patches-dir "$patches_dir" \
        --config "$config" \
        >> "$log_file" 2>&1

    local run_id="gpt52high_${dataset}_${config}_${TIMESTAMP}"

    # 提交评估
    sb-cli submit "swe-bench_${dataset}" test \
        --predictions_path "${patches_dir}/predictions_${config}.jsonl" \
        --run_id "$run_id" \
        --output_dir evaluation/sb_reports \
        --gen_report 1 \
        --wait_for_evaluation 1 \
        >> "$log_file" 2>&1

    local exit_code=$?

    if [ $exit_code -eq 0 ]; then
        echo "✓ [$(date +%H:%M:%S)] ${dataset}_${config} completed: $run_id" | tee -a "$log_file"
    else
        echo "✗ [$(date +%H:%M:%S)] ${dataset}_${config} failed with exit code $exit_code" | tee -a "$log_file"
    fi

    return $exit_code
}

# 并行启动所有4个任务
submit_group "lite" "normal" "evaluation/generated_patches" \
    "evaluation/sb_reports/logs/lite_normal_${TIMESTAMP}.log" &
PID_LITE_NORMAL=$!

submit_group "lite" "annotated" "evaluation/generated_patches" \
    "evaluation/sb_reports/logs/lite_annotated_${TIMESTAMP}.log" &
PID_LITE_ANNOTATED=$!

submit_group "verified" "normal" "evaluation/generated_patches_verified" \
    "evaluation/sb_reports/logs/verified_normal_${TIMESTAMP}.log" &
PID_VERIFIED_NORMAL=$!

submit_group "verified" "annotated" "evaluation/generated_patches_verified" \
    "evaluation/sb_reports/logs/verified_annotated_${TIMESTAMP}.log" &
PID_VERIFIED_ANNOTATED=$!

echo ""
echo "All 4 submissions launched in parallel:"
echo "  - lite_normal      (PID: $PID_LITE_NORMAL)"
echo "  - lite_annotated   (PID: $PID_LITE_ANNOTATED)"
echo "  - verified_normal  (PID: $PID_VERIFIED_NORMAL)"
echo "  - verified_annotated (PID: $PID_VERIFIED_ANNOTATED)"
echo ""
echo "Waiting for all submissions to complete..."
echo ""

# 等待所有任务完成并收集退出状态
wait $PID_LITE_NORMAL
STATUS_LITE_NORMAL=$?

wait $PID_LITE_ANNOTATED
STATUS_LITE_ANNOTATED=$?

wait $PID_VERIFIED_NORMAL
STATUS_VERIFIED_NORMAL=$?

wait $PID_VERIFIED_ANNOTATED
STATUS_VERIFIED_ANNOTATED=$?

# 总结
echo ""
echo "========================================"
echo "All submissions completed!"
echo "========================================"
echo ""
echo "Results:"
echo "  lite_normal:        $([ $STATUS_LITE_NORMAL -eq 0 ] && echo '✓ Success' || echo '✗ Failed')"
echo "  lite_annotated:     $([ $STATUS_LITE_ANNOTATED -eq 0 ] && echo '✓ Success' || echo '✗ Failed')"
echo "  verified_normal:    $([ $STATUS_VERIFIED_NORMAL -eq 0 ] && echo '✓ Success' || echo '✗ Failed')"
echo "  verified_annotated: $([ $STATUS_VERIFIED_ANNOTATED -eq 0 ] && echo '✓ Success' || echo '✗ Failed')"
echo ""
echo "Logs available at:"
echo "  evaluation/sb_reports/logs/*${TIMESTAMP}.log"
echo ""
echo "View results:"
echo "  cd evaluation/sb_reports"
echo "  ls -lt | head"
echo ""
echo "List all submissions:"
echo "  ./evaluation/repair/list_submissions.sh"
echo ""

# 如果任何提交失败，返回错误码
if [ $STATUS_LITE_NORMAL -ne 0 ] || [ $STATUS_LITE_ANNOTATED -ne 0 ] || \
   [ $STATUS_VERIFIED_NORMAL -ne 0 ] || [ $STATUS_VERIFIED_ANNOTATED -ne 0 ]; then
    exit 1
fi

exit 0
