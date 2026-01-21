#!/bin/bash
# 评估所有patches（完整评估，约2-4小时）

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$(dirname "$SCRIPT_DIR")")"

cd "$PROJECT_ROOT"

CONFIG="${1:-normal}"  # 默认评估normal，可传annotated作为参数

echo "========================================"
echo "Evaluating ALL patches - $CONFIG config"
echo "========================================"
echo ""

# 创建所有predictions
python scripts/create_predictions.py --config "$CONFIG"

PRED_FILE="evaluation/generated_patches/predictions_${CONFIG}.jsonl"
N_PREDS=$(wc -l < "$PRED_FILE")

echo ""
echo "Predictions file: $PRED_FILE"
echo "Number of predictions: $N_PREDS"
echo ""

# 询问确认
echo "⚠️  WARNING: This will evaluate ALL $N_PREDS patches!"
echo "   Estimated time: 2-4 hours"
echo ""
read -p "Are you sure you want to continue? [y/N]: " -n 1 -r
echo ""
if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    echo "Aborted."
    exit 0
fi

# 运行评估（可以在后台运行）
LOG_FILE="evaluation/eval_${CONFIG}_all.log"

echo ""
echo "Starting evaluation..."
echo "Log file: $LOG_FILE"
echo ""

nohup python -m swebench.harness.run_evaluation \
    --dataset_name princeton-nlp/SWE-bench_Lite \
    --predictions_path "$PRED_FILE" \
    --max_workers 4 \
    --timeout 900 \
    --run_id "${CONFIG}_all" \
    > "$LOG_FILE" 2>&1 &

PID=$!
echo "Evaluation started in background (PID: $PID)"
echo ""
echo "Monitor progress:"
echo "  tail -f $LOG_FILE"
echo ""
echo "Check if still running:"
echo "  ps -p $PID"
echo ""
echo "Results will be saved to:"
echo "  ~/swe-bench-results/${CONFIG}_all/"
