#!/bin/bash
# 评估单个instance（最快测试，约3-5分钟）

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$(dirname "$SCRIPT_DIR")")"

cd "$PROJECT_ROOT"

echo "========================================"
echo "Evaluating SINGLE instance"
echo "========================================"
echo ""

# 创建单个prediction文件
PRED_FILE="/tmp/test_single.jsonl"
head -1 evaluation/generated_patches/predictions_normal.jsonl > "$PRED_FILE"

echo "Created predictions file: $PRED_FILE"
echo "Instance: $(cat $PRED_FILE | jq -r '.instance_id')"
echo ""

# 运行评估
python -m swebench.harness.run_evaluation \
    --dataset_name princeton-nlp/SWE-bench_Lite \
    --predictions_path "$PRED_FILE" \
    --max_workers 1 \
    --timeout 900 \
    --run_id test_single

echo ""
echo "========================================"
echo "Evaluation complete!"
echo "Results: ~/swe-bench-results/test_single/"
echo "========================================"
