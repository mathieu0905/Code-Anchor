#!/bin/bash
# 远程提交predictions到SWE-bench（快速，无需Docker）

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

# 参数
CONFIG="${1:-normal}"  # normal 或 annotated
LIMIT="${2}"           # 可选：限制提交数量

echo "========================================"
echo "SWE-bench Remote Submit - $CONFIG"
echo "========================================"
echo ""

# 检查配额
echo "Checking quota..."
sb-cli get-quotas
echo ""

# 创建predictions
if [ -n "$LIMIT" ]; then
    echo "Creating predictions (limit: $LIMIT)..."
    python scripts/create_predictions.py --config "$CONFIG" --limit "$LIMIT"
else
    echo "Creating predictions (all)..."
    python scripts/create_predictions.py --config "$CONFIG"
fi

PRED_FILE="evaluation/generated_patches/predictions_${CONFIG}.jsonl"

if [ ! -f "$PRED_FILE" ]; then
    echo "✗ Predictions file not found: $PRED_FILE"
    exit 1
fi

N_PREDS=$(wc -l < "$PRED_FILE")
echo ""
echo "Predictions file: $PRED_FILE"
echo "Number of predictions: $N_PREDS"
echo ""

# 生成run_id
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
RUN_ID="gpt52high_${CONFIG}_${TIMESTAMP}"

echo "Run ID: $RUN_ID"
echo ""

# 询问确认
read -p "Submit to SWE-bench_lite test split? [y/N]: " -n 1 -r
echo ""
if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    echo "Aborted."
    exit 0
fi

# 提交到远程
echo ""
echo "Submitting to SWE-bench remote evaluation..."
echo ""

sb-cli submit swe-bench_lite test \
    --predictions_path "$PRED_FILE" \
    --run_id "$RUN_ID" \
    --output_dir "evaluation/sb_reports" \
    --gen_report 1 \
    --wait_for_evaluation 1

echo ""
echo "========================================"
echo "Submission complete!"
echo "Run ID: $RUN_ID"
echo "Report: evaluation/sb_reports/${RUN_ID}/"
echo "========================================"
