#!/usr/bin/env bash
# Convenience wrapper to run the LocAgent vs Codex preliminary evaluation.
# By default it evaluates all LocAgent instances present in loc_outputs.jsonl.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/scripts/compare_locagent_vs_codex_eval.py"

LOCAGENT_DEFAULT="$ROOT/evaluation/loc_output/swe_bench_lite/gpt-5-codex-high/loc_outputs.jsonl"
CODEX_DIR_DEFAULT="$ROOT/predictions/swebenchlite"
GT_DEFAULT="$ROOT/dataset/swe_bench_lite_gt_functions.jsonl"
LOCAGENT_USAGE_DEFAULT="$ROOT/evaluation/loc_output/swe_bench_lite/gpt-5-codex-high/loc_trajs.jsonl"
CODEX_TRACE_DEFAULT="$ROOT/outputs/swebenchlite/trace"

LOCAGENT_PATH="${LOCAGENT:-$LOCAGENT_DEFAULT}"
CODEX_DIR="${CODEX_DIR:-$CODEX_DIR_DEFAULT}"
GT_PATH="${GT:-$GT_DEFAULT}"
IDS_PATH="${IDS:-}"
LOCAGENT_USAGE_PATH="${LOCAGENT_USAGE:-}"
CODEX_TRACE_PATH="${CODEX_TRACE:-}"

if [[ -z "$LOCAGENT_USAGE_PATH" && -f "$LOCAGENT_USAGE_DEFAULT" ]]; then
  LOCAGENT_USAGE_PATH="$LOCAGENT_USAGE_DEFAULT"
fi
if [[ -z "$CODEX_TRACE_PATH" && -e "$CODEX_TRACE_DEFAULT" ]]; then
  CODEX_TRACE_PATH="$CODEX_TRACE_DEFAULT"
fi

ARGS=(
  --locagent "$LOCAGENT_PATH"
  --codex-dir "$CODEX_DIR"
  --gt "$GT_PATH"
)

if [[ -n "$IDS_PATH" ]]; then
  ARGS+=(--ids "$IDS_PATH")
fi

if [[ -n "$LOCAGENT_USAGE_PATH" ]]; then
  ARGS+=(--locagent-usage "$LOCAGENT_USAGE_PATH")
fi

if [[ -n "$CODEX_TRACE_PATH" ]]; then
  ARGS+=(--codex-trace "$CODEX_TRACE_PATH")
fi

exec python3 "$SCRIPT" "${ARGS[@]}"
