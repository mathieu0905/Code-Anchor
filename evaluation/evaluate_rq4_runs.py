#!/usr/bin/env python3
"""Evaluate RQ4 repeated runs (annotation & normal) against ground truth."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import eval_localization_codex as eval_loc


TRACE_TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens")
LEVEL_ORDER = getattr(eval_loc, "LEVEL_ORDER", ("file", "module", "function"))
LEVEL_METRIC_KS = getattr(
    eval_loc,
    "LEVEL_METRIC_KS",
    {level_name: [1] for level_name in LEVEL_ORDER},
)
COLUMN_SPECS: List[Tuple[str, int, str, int]] = list(getattr(eval_loc, "_COLUMN_SPECS", []))
if not COLUMN_SPECS:
    for level_name in LEVEL_ORDER:
        for k in LEVEL_METRIC_KS.get(level_name, []):
            label = f"{level_name.title()} Acc@{k}"
            width = max(len(label), 14)
            COLUMN_SPECS.append((level_name, k, label, width))

DEFAULT_PRIMARY_DATASET = "swe-bench-lite"
PRIMARY_DATASET_KEY = eval_loc.DATASET_ALIASES[DEFAULT_PRIMARY_DATASET]
DEFAULT_DATASET_ROOTS = {
    "swe_bench_lite": Path("RQ4"),
    "swe_bench_verified": Path("RQ4_verified"),
}
DEFAULT_MULTI_DATASET_ROOTS: List[Tuple[str, Path]] = [
    ("swe-bench-lite", DEFAULT_DATASET_ROOTS["swe_bench_lite"]),
    ("swe-bench-verified", DEFAULT_DATASET_ROOTS["swe_bench_verified"]),
]
DEFAULT_GT_OVERRIDE = {
    "swe_bench_verified": Path("dataset/swe_bench_verified_gt_functions_eval.jsonl"),
}


def _slugify(instance_id: str) -> str:
    return instance_id.replace("/", "__")


def _load_trace_usage(trace_file: Path) -> Optional[Dict[str, int]]:
    last_line = ""
    try:
        with trace_file.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    last_line = line
    except OSError:
        return None
    if not last_line:
        return None
    try:
        payload = json.loads(last_line)
    except json.JSONDecodeError:
        return None
    usage = payload.get("usage") or {}
    record: Dict[str, int] = {}
    for field in TRACE_TOKEN_FIELDS:
        value = usage.get(field, 0)
        try:
            record[field] = int(value)
        except (TypeError, ValueError):
            record[field] = 0
    return record


def _evaluate_run(
    *,
    label: str,
    predictions_path: Path,
    trace_dir: Path,
    gt_lookup: Dict[str, Dict[str, List[str]]],
    instances: Optional[Sequence[str]],
) -> Optional[Dict]:
    if not predictions_path.exists():
        print(f"[info] Skipping {label}: {predictions_path} not found.")
        return None
    pred_lookup = eval_loc.load_predictions(predictions_path)
    if not pred_lookup:
        print(f"[info] Skipping {label}: no prediction records at {predictions_path}.")
        return None
    subset = list(dict.fromkeys(instances or sorted(pred_lookup)))
    covered = [inst for inst in subset if inst in gt_lookup]
    missing_gt = sorted(set(subset) - set(covered))
    # if missing_gt:
    #     print(
    #         f"[info] {label}: skipping {len(missing_gt)} prediction(s) without ground truth metadata."
    #     )
    if not covered:
        print(f"[info] Skipping {label}: no overlap between predictions and ground truth.")
        return None
    # print(
    #     f"{label}: evaluating {len(covered)} / {len(subset)} requested prediction(s) "
    #     f"({len(pred_lookup)} total entries)."
    # )
    trace_info = {
        "totals": {field: 0 for field in TRACE_TOKEN_FIELDS},
        "subset_size": len(covered),
        "source_dir": str(trace_dir),
    }
    if not trace_dir.exists():
        trace_info["warning"] = f"Trace path {trace_dir} not found."
    else:
        missing_traces = []
        parse_failures = []
        for inst in covered:
            slug = _slugify(inst)
            trace_path = trace_dir / f"trace_{slug}.jsonl"
            if not trace_path.exists():
                missing_traces.append(inst)
                continue
            usage = _load_trace_usage(trace_path)
            if not usage:
                parse_failures.append(str(trace_path))
                continue
            for field in TRACE_TOKEN_FIELDS:
                trace_info["totals"][field] += usage.get(field, 0)
        if missing_traces:
            trace_info["missing_instances"] = missing_traces
        if parse_failures:
            trace_info["parse_failures"] = parse_failures
    trace_info["total_tokens"] = sum(trace_info["totals"].values())

    metrics_per_level: Dict[str, Dict[int, float]] = {}
    mismatch_details: Dict[str, List[Dict]] = {}
    function_misses: List[str] = []
    for level_name in LEVEL_ORDER:
        k_values = LEVEL_METRIC_KS.get(level_name, [])
        if not k_values:
            continue
        collected: List[Dict] = []
        metrics, _ = eval_loc.evaluate_level(
            level_name,
            gt_lookup,
            pred_lookup,
            metrics=["acc"],
            k_values=k_values,
            instances=covered,
            mismatch_report=collected,
        )
        metrics_per_level[level_name] = {
            k: metrics.get(f"ACC@{k}", 0.0) for k in k_values
        }
        if collected:
            mismatch_details[level_name] = collected
            if level_name == "function":
                function_misses = [
                    entry["instance_id"] for entry in collected if entry.get("matched", 0) == 0
                ]
    record = {
        "label": label,
        "count": len(covered),
        "instances": covered,
        "metrics": metrics_per_level,
        "trace_usage": trace_info,
        "function_misses": function_misses,
    }
    if mismatch_details:
        record["mismatches"] = mismatch_details
    return record


def _discover_runs(root: Path, mode: str, runs: Optional[Sequence[str]]) -> List[Tuple[str, Path]]:
    mode_dir = root / mode
    if not mode_dir.exists():
        return []
    candidates = []
    if runs:
        for run_name in runs:
            run_dir = mode_dir / run_name
            if run_dir.exists():
                candidates.append((run_name, run_dir))
            else:
                print(f"[warn] Missing run directory: {run_dir}")
        return candidates
    for child in sorted(mode_dir.iterdir()):
        if child.is_dir() and child.name.startswith("count_"):
            candidates.append((child.name, child))
    return candidates


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate RQ4 repeated runs.")
    parser.add_argument(
        "--root",
        type=Path,
        help="Root directory containing mode/count runs (defaults to dataset-specific standard).",
    )
    parser.add_argument(
        "--dataset",
        default=DEFAULT_PRIMARY_DATASET,
        help="Dataset key for the primary evaluation (default: swe-bench-lite).",
    )
    parser.add_argument("--split", default="test", help="Dataset split (SWE-bench Lite only).")
    parser.add_argument(
        "--gt-file",
        type=Path,
        help="Optional override path for the ground-truth JSONL file.",
    )
    parser.add_argument(
        "--instances",
        nargs="+",
        help="Optional subset of instance IDs to evaluate.",
    )
    parser.add_argument(
        "--modes",
        nargs="+",
        default=["annotation", "normal"],
        help="Which RQ4 modes to evaluate (default: annotation normal).",
    )
    parser.add_argument(
        "--runs",
        nargs="+",
        help="Specific run directories (e.g., count_0 count_1). Defaults to all discovered runs.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("evaluation/rq4_eval_summary.json"),
        help=(
            "Path to write the evaluation summary as JSON "
            "(default: evaluation/rq4_eval_summary.json)."
        ),
    )
    parser.add_argument(
        "--dataset-root",
        dest="dataset_roots",
        action="append",
        metavar="DATASET[:ROOT]",
        help=(
            "Evaluate an additional dataset/root pair (can be repeated). "
            "Example: --dataset-root swe-bench-verified:RQ4_verified. "
            "If ROOT is omitted, the default for that dataset is used."
        ),
    )
    args = parser.parse_args()
    if args.dataset_roots is None:
        args.dataset_roots = []
    return args


def _default_root_for_dataset(dataset: str) -> Path:
    dataset_key = eval_loc.DATASET_ALIASES.get(dataset, dataset)
    return DEFAULT_DATASET_ROOTS.get(dataset_key, DEFAULT_DATASET_ROOTS[PRIMARY_DATASET_KEY])


def _dedupe_dataset_pairs(pairs: Sequence[Tuple[str, Path]]) -> List[Tuple[str, Path]]:
    seen = set()
    ordered: List[Tuple[str, Path]] = []
    for dataset, root in pairs:
        key = (eval_loc.DATASET_ALIASES.get(dataset, dataset), str(root))
        if key in seen:
            continue
        seen.add(key)
        ordered.append((dataset, root))
    return ordered


def _parse_dataset_root_entry(entry: str) -> Tuple[str, Optional[Path]]:
    dataset = entry
    root: Optional[Path] = None
    if ":" in entry:
        dataset_part, root_part = entry.split(":", 1)
        dataset = dataset_part.strip()
        root_part = root_part.strip()
        if root_part:
            root = Path(root_part)
    return dataset.strip(), root


def _resolve_dataset_roots(args: argparse.Namespace) -> List[Tuple[str, Path]]:
    dataset_roots: List[Tuple[str, Path]] = []
    base_dataset = args.dataset
    base_root = args.root
    extra_pairs: List[Tuple[str, Optional[Path]]] = []
    if args.dataset_roots:
        for entry in args.dataset_roots:
            dataset, root = _parse_dataset_root_entry(entry)
            extra_pairs.append((dataset, root))

    if extra_pairs:
        resolved_root = base_root or _default_root_for_dataset(base_dataset)
        dataset_roots.append((base_dataset, resolved_root))
        for dataset, root in extra_pairs:
            dataset_roots.append((dataset, root or _default_root_for_dataset(dataset)))
        return _dedupe_dataset_pairs(dataset_roots)

    dataset_overridden = base_dataset != DEFAULT_PRIMARY_DATASET
    root_specified = base_root is not None
    if dataset_overridden or root_specified:
        resolved_root = base_root or _default_root_for_dataset(base_dataset)
        return [(base_dataset, resolved_root)]

    return list(DEFAULT_MULTI_DATASET_ROOTS)


def main() -> None:
    args = parse_args()
    dataset_roots = _resolve_dataset_roots(args)
    gt_cache: Dict[str, Dict[str, Dict[str, List[str]]]] = {}
    results = []
    for dataset_name, root in dataset_roots:
        dataset_key = eval_loc.DATASET_ALIASES.get(dataset_name, dataset_name)
        gt_lookup = gt_cache.get(dataset_key)
        if gt_lookup is None:
            override_gt = DEFAULT_GT_OVERRIDE.get(dataset_key)
            gt_lookup = eval_loc.load_ground_truth(dataset_key, args.gt_file or override_gt, args.split)
            gt_cache[dataset_key] = gt_lookup
        print(f"\n=== Dataset: {dataset_name} (root={root}) ===")
        dataset_has_results = False
        for mode in args.modes:
            run_entries = _discover_runs(root, mode, args.runs)
            if not run_entries:
                print(f"[info] No runs found for mode '{mode}' under {root}.")
                continue
            for run_name, run_dir in run_entries:
                predictions_path = run_dir / "predictions"
                trace_path = run_dir / "trace"
                label = f"{mode}/{run_name}"
                record = _evaluate_run(
                    label=label,
                    predictions_path=predictions_path,
                    trace_dir=trace_path,
                    gt_lookup=gt_lookup,
                    instances=args.instances,
                )
                if record:
                    dataset_has_results = True
                    record["dataset"] = dataset_key
                    record["dataset_label"] = dataset_name
                    results.append(record)
        if not dataset_has_results:
            print(f"[info] No runs evaluated for dataset '{dataset_name}'.")
    if not results:
        print("No runs evaluated.")
        return
    header = f"{'Dataset':<18} {'Run':<24} {'Instances':>10}"
    for _, _, display_label, width in COLUMN_SPECS:
        header += f" {display_label:>{width}}"
    print("\n" + header)
    print("-" * len(header))
    for record in results:
        dataset_label = record.get("dataset_label") or record.get("dataset") or ""
        line = f"{dataset_label:<18} {record['label']:<24} {record['count']:>10}"
        level_metrics = record.get("metrics") or {}
        for level_name, k, _, width in COLUMN_SPECS:
            value = level_metrics.get(level_name, {}).get(k, 0.0)
            line += f" {value:>{width}.4f}"
        print(line)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"\nWrote summary to {args.output}")


if __name__ == "__main__":
    main()
