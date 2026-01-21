#!/bin/bash
# 评估10条数据（中等规模测试，约30-40分钟）

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$(dirname "$SCRIPT_DIR")")"

cd "$PROJECT_ROOT"

CONFIG="${1:-normal}"  # 默认评估normal，可传annotated作为参数

echo "========================================"
echo "Evaluating 10 samples - $CONFIG config"
echo "========================================"
echo ""

# 创建10条predictions
python scripts/create_predictions.py --config "$CONFIG" --limit 10

PRED_FILE="evaluation/generated_patches/predictions_${CONFIG}.jsonl"
N_PREDS=$(wc -l < "$PRED_FILE")

echo ""
echo "Predictions file: $PRED_FILE"
echo "Number of predictions: $N_PREDS"
echo ""

# 询问确认
echo "This will take approximately 30-40 minutes."
read -p "Continue? [y/N]: " -n 1 -r
echo ""
if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    echo "Aborted."
    exit 0
fi

# 运行评估
python -m swebench.harness.run_evaluation \
    --dataset_name princeton-nlp/SWE-bench_Lite \
    --predictions_path "$PRED_FILE" \
    --max_workers 4 \
    --timeout 900 \
    --run_id "${CONFIG}_10samples"

echo ""
echo "========================================"
echo "Evaluation complete!"
echo "Results: ~/swe-bench-results/${CONFIG}_10samples/"
echo ""
echo "View results:"
echo "  cat ~/swe-bench-results/${CONFIG}_10samples/results.json | jq"
echo "========================================"
