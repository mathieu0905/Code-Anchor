#!/bin/bash
# Run lexical similarity analysis for SWE-bench Lite

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

python3 "$SCRIPT_DIR/compute_lexical_similarity.py" \
    --baseline-traces "${BASELINE_TRACES:-$ROOT/RQ4/normal/count_0/trace}" \
    --annotated-traces "${ANNOTATED_TRACES:-$ROOT/RQ4/annotation/count_0/trace}" \
    --gt-file "${GT_FILE:-$ROOT/dataset/swe_bench_lite_gt_functions.jsonl}" \
    --repo-base "${REPO_BASE:-$ROOT/workspace/swe_bench_lite/cloned_repos}" \
    --output "${OUTPUT:-$SCRIPT_DIR/lexical_similarity_lite_results.json}"
