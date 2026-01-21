#!/bin/bash
# 评估3条数据（小批量测试，约10-15分钟）

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$(dirname "$SCRIPT_DIR")")"

cd "$PROJECT_ROOT"

CONFIG="${1:-normal}"  # 默认评估normal，可传annotated作为参数

echo "========================================"
echo "Evaluating 3 samples - $CONFIG config"
echo "========================================"
echo ""

# 创建3条predictions
python scripts/create_predictions.py --config "$CONFIG" --limit 3

PRED_FILE="evaluation/generated_patches/predictions_${CONFIG}.jsonl"
N_PREDS=$(wc -l < "$PRED_FILE")

echo ""
echo "Predictions file: $PRED_FILE"
echo "Number of predictions: $N_PREDS"
echo ""

# 运行评估
python -m swebench.harness.run_evaluation \
    --dataset_name princeton-nlp/SWE-bench_Lite \
    --predictions_path "$PRED_FILE" \
    --max_workers 2 \
    --timeout 900 \
    --run_id "${CONFIG}_3samples"

echo ""
echo "========================================"
echo "Evaluation complete!"
echo "Results: ~/swe-bench-results/${CONFIG}_3samples/"
echo ""
echo "View results:"
echo "  cat ~/swe-bench-results/${CONFIG}_3samples/results.json | jq"
echo "========================================"
