#!/bin/bash
# 查看已提交的runs

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$(dirname "$SCRIPT_DIR")")"

cd "$PROJECT_ROOT"

# 加载环境变量
if [ -f .env ]; then
    export $(grep SWEBENCH_API_KEY .env | xargs)
fi

echo "========================================"
echo "Your SWE-bench Submissions"
echo "========================================"
echo ""

echo "Dev split runs:"
sb-cli list-runs swe-bench_lite dev

echo ""
echo "Test split runs:"
sb-cli list-runs swe-bench_lite test

echo ""
echo "========================================"
echo "Get report for a specific run:"
echo "  sb-cli get-report swe-bench_lite dev <run_id> -o evaluation/sb_reports"
echo "========================================"
