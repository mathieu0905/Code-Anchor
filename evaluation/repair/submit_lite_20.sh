#!/bin/bash
# 提交lite的2组数据（normal + annotated，共20条）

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

LIMIT=10
TIMESTAMP=$(date +%Y%m%d_%H%M%S)

echo "========================================"
echo "Submit Lite (Normal + Annotated)"
echo "========================================"
echo ""
echo "Plans:"
echo "  1. lite_normal      (10 samples)"
echo "  2. lite_annotated   (10 samples)"
echo ""
echo "Total: 20 samples"
echo "Split: test (will consume quota)"
echo ""

# 检查配额
echo "Current quota:"
sb-cli get-quotas
echo ""

# 询问确认
read -p "Proceed with 2 lite submissions? [y/N]: " -n 1 -r
echo ""
if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    echo "Aborted."
    exit 0
fi

# 创建报告目录
mkdir -p evaluation/sb_reports

echo ""
echo "========================================"
echo "Starting submissions..."
echo "========================================"
echo ""

# 1. Lite Normal
echo ""
echo ">>> [1/2] Submitting lite_normal..."
echo ""

python scripts/create_predictions.py \
    --patches-dir evaluation/generated_patches \
    --config normal \
    --limit "$LIMIT"

RUN_ID="gpt52high_lite_normal_${TIMESTAMP}"

sb-cli submit swe-bench_lite test \
    --predictions_path evaluation/generated_patches/predictions_normal.jsonl \
    --run_id "$RUN_ID" \
    --output_dir evaluation/sb_reports \
    --gen_report 1 \
    --wait_for_evaluation 1

echo "✓ lite_normal completed: $RUN_ID"

# 2. Lite Annotated
echo ""
echo ">>> [2/2] Submitting lite_annotated..."
echo ""

python scripts/create_predictions.py \
    --patches-dir evaluation/generated_patches \
    --config annotated \
    --limit "$LIMIT"

RUN_ID="gpt52high_lite_annotated_${TIMESTAMP}"

sb-cli submit swe-bench_lite test \
    --predictions_path evaluation/generated_patches/predictions_annotated.jsonl \
    --run_id "$RUN_ID" \
    --output_dir evaluation/sb_reports \
    --gen_report 1 \
    --wait_for_evaluation 1

echo "✓ lite_annotated completed: $RUN_ID"

# 总结
echo ""
echo "========================================"
echo "✓ Both lite submissions completed!"
echo "========================================"
echo ""
echo "View results:"
echo "  cd evaluation/sb_reports"
echo "  ls -lt | head"
echo ""
echo "Remaining quota:"
sb-cli get-quotas
echo ""
