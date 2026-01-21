#!/bin/bash
# 批量提交4组数据到SWE-bench远程评估（自动运行，无需确认）
# - lite normal (10)
# - lite annotated (10)
# - verified normal (10)
# - verified annotated (10)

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
echo "Batch Submission to SWE-bench"
echo "========================================"
echo ""
echo "Plans:"
echo "  1. lite_normal      (10 samples)"
echo "  2. lite_annotated   (10 samples)"
echo "  3. verified_normal  (10 samples)"
echo "  4. verified_annotated (10 samples)"
echo ""
echo "Total: 40 samples"
echo ""

# 检查配额
echo "Current quota:"
sb-cli get-quotas
echo ""

# 创建报告目录
mkdir -p evaluation/sb_reports

echo ""
echo "========================================"
echo "Starting batch submissions..."
echo "========================================"
echo ""

# 1. Lite Normal
echo ""
echo ">>> [1/4] Submitting lite_normal..."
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
echo ">>> [2/4] Submitting lite_annotated..."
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

# 3. Verified Normal
echo ""
echo ">>> [3/4] Submitting verified_normal..."
echo ""

python scripts/create_predictions.py \
    --patches-dir evaluation/generated_patches_verified \
    --config normal \
    --limit "$LIMIT"

RUN_ID="gpt52high_verified_normal_${TIMESTAMP}"

sb-cli submit swe-bench_verified test \
    --predictions_path evaluation/generated_patches_verified/predictions_normal.jsonl \
    --run_id "$RUN_ID" \
    --output_dir evaluation/sb_reports \
    --gen_report 1 \
    --wait_for_evaluation 1

echo "✓ verified_normal completed: $RUN_ID"

# 4. Verified Annotated
echo ""
echo ">>> [4/4] Submitting verified_annotated..."
echo ""

python scripts/create_predictions.py \
    --patches-dir evaluation/generated_patches_verified \
    --config annotated \
    --limit "$LIMIT"

RUN_ID="gpt52high_verified_annotated_${TIMESTAMP}"

sb-cli submit swe-bench_verified test \
    --predictions_path evaluation/generated_patches_verified/predictions_annotated.jsonl \
    --run_id "$RUN_ID" \
    --output_dir evaluation/sb_reports \
    --gen_report 1 \
    --wait_for_evaluation 1

echo "✓ verified_annotated completed: $RUN_ID"

# 总结
echo ""
echo "========================================"
echo "✓ All 4 submissions completed!"
echo "========================================"
echo ""
echo "View results:"
echo "  cd evaluation/sb_reports"
echo "  ls -lt | head"
echo ""
echo "List all submissions:"
echo "  ./evaluation/repair/list_submissions.sh"
echo ""

# 显示每个报告的resolved数量
echo "Resolved counts:"
for dir in evaluation/sb_reports/gpt52high_*${TIMESTAMP}/; do
    if [ -f "$dir/report.json" ]; then
        name=$(basename "$dir")
        resolved=$(cat "$dir/report.json" | jq '.resolved | length' 2>/dev/null || echo "0")
        echo "  $name: $resolved"
    fi
done
