#!/bin/bash
# 查看评估结果

RESULTS_DIR="${1:-$HOME/swe-bench-results}"

echo "========================================"
echo "SWE-bench Evaluation Results"
echo "========================================"
echo ""

if [ ! -d "$RESULTS_DIR" ]; then
    echo "No results directory found: $RESULTS_DIR"
    exit 0
fi

echo "Results directory: $RESULTS_DIR"
echo ""

# 列出所有评估运行
echo "Available evaluation runs:"
ls -1d "$RESULTS_DIR"/*/ 2>/dev/null | while read -r dir; do
    run_id=$(basename "$dir")
    results_file="$dir/results.json"

    if [ -f "$results_file" ]; then
        resolved_count=$(cat "$results_file" | jq -r '.resolved | length')
        echo "  - $run_id: $resolved_count resolved"
    else
        echo "  - $run_id: (incomplete)"
    fi
done

echo ""
echo "========================================"
echo ""
echo "View specific results:"
echo "  cat $RESULTS_DIR/<run_id>/results.json | jq"
echo ""
echo "Compare two runs:"
echo "  ./scripts/eval_compare.sh <suffix>"
echo ""
