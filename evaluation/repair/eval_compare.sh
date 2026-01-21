#!/bin/bash
# 比较baseline和annotated的评估结果

set -e

if [ $# -lt 1 ]; then
    echo "Usage: $0 <run_suffix> [results_dir]"
    echo ""
    echo "Examples:"
    echo "  $0 3samples              # Compare results from 3samples runs"
    echo "  $0 10samples             # Compare results from 10samples runs"
    echo "  $0 all                   # Compare results from full evaluation"
    echo ""
    exit 1
fi

RUN_SUFFIX="$1"
RESULTS_DIR="${2:-$HOME/swe-bench-results}"

BASELINE_DIR="$RESULTS_DIR/baseline_${RUN_SUFFIX}"
ANNOTATED_DIR="$RESULTS_DIR/annotated_${RUN_SUFFIX}"

echo "========================================"
echo "Comparing Baseline vs Annotated"
echo "========================================"
echo ""

# 检查结果目录是否存在
if [ ! -d "$BASELINE_DIR" ]; then
    echo "✗ Baseline results not found: $BASELINE_DIR"
    exit 1
fi

if [ ! -d "$ANNOTATED_DIR" ]; then
    echo "✗ Annotated results not found: $ANNOTATED_DIR"
    exit 1
fi

# 提取resolved数量
echo "Results directories:"
echo "  Baseline:  $BASELINE_DIR"
echo "  Annotated: $ANNOTATED_DIR"
echo ""

BASELINE_JSON="$BASELINE_DIR/results.json"
ANNOTATED_JSON="$ANNOTATED_DIR/results.json"

if [ -f "$BASELINE_JSON" ] && [ -f "$ANNOTATED_JSON" ]; then
    BASELINE_COUNT=$(cat "$BASELINE_JSON" | jq '.resolved | length')
    ANNOTATED_COUNT=$(cat "$ANNOTATED_JSON" | jq '.resolved | length')

    echo "Resolved instances:"
    echo "  Baseline:  $BASELINE_COUNT"
    echo "  Annotated: $ANNOTATED_COUNT"

    DELTA=$((ANNOTATED_COUNT - BASELINE_COUNT))
    if [ $DELTA -gt 0 ]; then
        echo "  Delta:     +$DELTA ✓"
    elif [ $DELTA -lt 0 ]; then
        echo "  Delta:     $DELTA ✗"
    else
        echo "  Delta:     $DELTA (same)"
    fi

    echo ""
    echo "Baseline resolved:"
    cat "$BASELINE_JSON" | jq -r '.resolved[]' | sort

    echo ""
    echo "Annotated resolved:"
    cat "$ANNOTATED_JSON" | jq -r '.resolved[]' | sort

    echo ""
    echo "Only in baseline:"
    comm -23 <(cat "$BASELINE_JSON" | jq -r '.resolved[]' | sort) \
             <(cat "$ANNOTATED_JSON" | jq -r '.resolved[]' | sort)

    echo ""
    echo "Only in annotated:"
    comm -13 <(cat "$BASELINE_JSON" | jq -r '.resolved[]' | sort) \
             <(cat "$ANNOTATED_JSON" | jq -r '.resolved[]' | sort)
else
    echo "⚠️  Results files not found"
    echo "   Make sure both evaluations have completed"
fi

echo ""
echo "========================================"
