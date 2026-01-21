#!/bin/bash
# 提交3条数据到远程评估（快速测试）

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$(dirname "$SCRIPT_DIR")")"

cd "$PROJECT_ROOT"

# 加载环境变量
if [ -f .env ]; then
    export $(grep SWEBENCH_API_KEY .env | xargs)
fi

CONFIG="${1:-normal}"  # normal 或 annotated

echo "========================================"
echo "Submit 3 samples to SWE-bench - $CONFIG"
echo "========================================"
echo ""

# 检查配额
echo "Current quota:"
sb-cli get-quotas
echo ""

# 创建3条predictions
python scripts/create_predictions.py --config "$CONFIG" --limit 3

PRED_FILE="evaluation/generated_patches/predictions_${CONFIG}.jsonl"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
RUN_ID="gpt52high_${CONFIG}_3samples_${TIMESTAMP}"

echo ""
echo "Submitting 3 samples to remote evaluation..."
echo "Run ID: $RUN_ID"
echo ""

# 提交（使用dev split测试，不消耗test quota）
sb-cli submit swe-bench_lite dev \
    --predictions_path "$PRED_FILE" \
    --run_id "$RUN_ID" \
    --output_dir "evaluation/sb_reports" \
    --gen_report 1 \
    --wait_for_evaluation 1

echo ""
echo "========================================"
echo "✓ Submission complete!"
echo "Run ID: $RUN_ID"
echo "Report: evaluation/sb_reports/${RUN_ID}/"
echo ""
echo "View report:"
echo "  cat evaluation/sb_reports/${RUN_ID}/report.json | jq"
echo "========================================"
