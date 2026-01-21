#!/usr/bin/env python3
"""Evaluate Codex localization predictions on LocBench or SWE-bench Lite."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATASET_DIR = PROJECT_ROOT / "dataset"
DEFAULT_GT_FILES = {
    "swe_bench_lite": DATASET_DIR / "swe_bench_lite_gt_functions.jsonl",
    "loc_bench": DATASET_DIR / "loc_bench_test_full.jsonl",
    # Use LLM-verified GT for swe_bench_verified evaluations by default.
    "swe_bench_verified": DATASET_DIR / "swe_bench_verified_gt_functions_eval.jsonl",
}
DATASET_ALIASES = {
    "swe_bench_lite": "swe_bench_lite",
    "swe-bench-lite": "swe_bench_lite",
    "swe_bench_verified": "swe_bench_verified",
    "swe-bench-verified": "swe_bench_verified",
    "loc_bench": "loc_bench",
    "loc-bench": "loc_bench",
}
SWE_BENCH_LITE_SUBDIR = "swebenchlite"
LINE_SUFFIX_RE = re.compile(r"(#L?\s*\d+|\s+line\s*\d+)$", re.IGNORECASE)
TRACE_TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens")
TRACE_FILE_PATTERN = "trace_{slug}.jsonl"


def read_jsonl(path: Path) -> List[dict]:
    records: List[dict] = []
    if not path.exists():
        raise FileNotFoundError(path)
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                print(f"[warn] Unable to parse JSON line in {path}: {exc}", file=sys.stderr)
    return records


def iter_prediction_records(path: Path) -> Iterable[dict]:
    if path.is_file():
        for record in read_jsonl(path):
            yield record
        return
    if not path.is_dir():
        raise FileNotFoundError(path)
    for jsonl_path in sorted(path.glob("*.jsonl")):
        for record in read_jsonl(jsonl_path):
            yield record


def _dedupe_preserve_order(values: Iterable[str]) -> List[str]:
    out: List[str] = []
    seen = set()
    for value in values:
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return out


def _strip_line_suffix(value: str, allow_colon_digits: bool) -> str:
    result = value.strip()
    while result:
        new_val = LINE_SUFFIX_RE.sub("", result).rstrip()
        if allow_colon_digits:
            new_val = re.sub(r":\d+$", "", new_val)
        if new_val == result:
            break
        result = new_val
    return result


def _clean_file_path(raw: str) -> str:
    if not raw:
        return ""
    normalized = raw.replace("\\", "/").strip()
    normalized = _strip_line_suffix(normalized, allow_colon_digits=True)
    return normalized.split(":", 1)[0]


def _canonicalize_symbol(symbol: str) -> str:
    if symbol is None:
        return ""
    token = str(symbol).strip()
    token = token.split("->", 1)[0].strip()
    token = token.lstrip(":").strip()
    token = re.sub(r"^\d+\s*:\s*", "", token)  # drop line-number prefixes like "555:Symbol"
    token = re.sub(r"^(async\s+def|def|class)\s+", "", token)
    token = token.rstrip(":").strip()
    if "(" in token:
        token = token.split("(", 1)[0]
    token = token.strip()
    token = token.replace(" ", "")
    return token


def _split_location(entry: str) -> Tuple[str, str]:
    if ":" in entry:
        file_part, symbol_part = entry.split(":", 1)
    else:
        file_part, symbol_part = entry, ""
    return _clean_file_path(file_part), _canonicalize_symbol(symbol_part)


def _normalize_file_list(values: Sequence[str]) -> List[str]:
    items: List[str] = []
    for value in values or []:
        if isinstance(value, str):
            cleaned = _clean_file_path(value)
        elif isinstance(value, dict):
            cleaned = _clean_file_path(value.get("path") or value.get("file") or value.get("name") or "")
        else:
            cleaned = _clean_file_path(str(value))
        if cleaned:
            items.append(cleaned)
    return _dedupe_preserve_order(items)


def _normalize_symbol_locations(values: Sequence[str]) -> List[str]:
    normalized: List[str] = []
    for value in values or []:
        file_part = ""
        symbol_part = ""
        if isinstance(value, dict):
            raw_path = value.get("path") or value.get("file") or value.get("location") or ""
            file_part = _clean_file_path(raw_path)
            symbol_part = _canonicalize_symbol(
                value.get("name")
                or value.get("symbol")
                or value.get("component")
                or value.get("function")
                or value.get("entity")
                or ""
            )
            if not symbol_part:
                _, symbol_part = _split_location(raw_path)
        else:
            file_part, symbol_part = _split_location(str(value or ""))
        if file_part and symbol_part:
            normalized.append(f"{file_part}:{symbol_part}")
    return _dedupe_preserve_order(normalized)


def _module_from_symbol(symbol: str) -> str:
    if not symbol:
        return ""
    return symbol.split(".")[-1]


def _derive_modules_from_functions(functions: Sequence[str]) -> List[str]:
    modules: List[str] = []
    for loc in functions or []:
        if ":" not in loc:
            continue
        file_part, symbol = loc.split(":", 1)
        module_symbol = _module_from_symbol(symbol)
        if module_symbol:
            modules.append(f"{file_part}:{module_symbol}")
    return _dedupe_preserve_order(modules)


def load_predictions(pred_path: Path) -> Dict[str, Dict[str, List[str]]]:
    lookup: Dict[str, Dict[str, List[str]]] = {}
    for record in iter_prediction_records(pred_path):
        instance_id = record.get("instance_id")
        if not instance_id:
            continue
        files = _normalize_file_list(record.get("found_files") or [])
        modules = _normalize_symbol_locations(record.get("found_modules") or [])
        functions = _normalize_symbol_locations(
            record.get("found_functions")
            or record.get("found_entities")
            or []
        )
        derived_modules = _derive_modules_from_functions(functions)
        if modules:
            modules = _dedupe_preserve_order(list(modules) + list(derived_modules))
        else:
            modules = derived_modules
        if not files and functions:
            files = _normalize_file_list([loc.split(":", 1)[0] for loc in functions])
        lookup[instance_id] = {
            "files": files,
            "modules": modules,
            "functions": functions,
        }
    return lookup


def _slugify_instance_id(instance_id: str) -> str:
    return (instance_id or "").replace("/", "__")


def _extract_item_index(value: str) -> Optional[int]:
    if not isinstance(value, str):
        return None
    if not value.startswith("item_"):
        return None
    _, _, suffix = value.partition("_")
    try:
        return int(suffix)
    except ValueError:
        return None


def _load_trace_stats(trace_file: Path) -> Optional[Dict[str, Any]]:
    last_line = ""
    max_item_index = -1
    try:
        with trace_file.open("r", encoding="utf-8") as fh:
            for line in fh:
                stripped = line.strip()
                if not stripped:
                    continue
                last_line = stripped
                try:
                    payload = json.loads(stripped)
                except json.JSONDecodeError:
                    continue
                item = payload.get("item")
                if isinstance(item, dict):
                    item_index = _extract_item_index(item.get("id"))
                    if item_index is not None:
                        max_item_index = max(max_item_index, item_index)
    except OSError:
        return None
    if not last_line:
        return None
    try:
        payload = json.loads(last_line)
    except json.JSONDecodeError:
        return None
    usage = payload.get("usage") or {}
    record = {"usage": {}, "round_count": max_item_index + 1 if max_item_index >= 0 else 0}
    for field in TRACE_TOKEN_FIELDS:
        value = usage.get(field, 0)
        try:
            record["usage"][field] = int(value)
        except (TypeError, ValueError):
            record["usage"][field] = 0
    return record


def _collect_trace_usage(trace_path: Optional[Path], subset: Sequence[str]) -> Dict[str, Any]:
    trace_info: Dict[str, Any] = {
        "totals": {field: 0 for field in TRACE_TOKEN_FIELDS},
        "subset_size": len(subset),
        "counted_instances": 0,
        "rounds_total": 0,
    }
    if trace_path is not None:
        trace_info["source_dir"] = str(trace_path)
    if trace_path is None:
        trace_info["warning"] = "Trace path not configured."
        trace_info["total_tokens"] = 0
        return trace_info
    trace_dir = Path(trace_path)
    if not trace_dir.exists():
        trace_info["warning"] = f"Trace path {trace_dir} not found."
        trace_info["total_tokens"] = 0
        return trace_info
    trace_base_dir = trace_dir
    trace_pattern_template = TRACE_FILE_PATTERN or "trace_{slug}.jsonl"
    if trace_dir.is_file():
        trace_pattern_template = trace_dir.name
        trace_base_dir = trace_dir.parent
    missing_traces = []
    parse_failures = []
    for inst in subset:
        slug = _slugify_instance_id(inst)
        pattern = trace_pattern_template.replace("{slug}", slug)
        matches = sorted(trace_base_dir.glob(pattern))
        if not matches:
            missing_traces.append(inst)
            continue
        usage_stats = None
        for trace_file in reversed(matches):
            usage_stats = _load_trace_stats(trace_file)
            if usage_stats:
                break
        if not usage_stats:
            parse_failures.extend(str(p) for p in matches)
            continue
        usage = usage_stats.get("usage") or {}
        for field in TRACE_TOKEN_FIELDS:
            trace_info["totals"][field] += usage.get(field, 0)
        trace_info["counted_instances"] += 1
        trace_info["rounds_total"] += usage_stats.get("round_count", 0)
    if missing_traces:
        trace_info["missing_instances"] = missing_traces
    if parse_failures:
        trace_info["parse_failures"] = parse_failures
    trace_info["total_tokens"] = sum(trace_info["totals"].values())
    counted = trace_info["counted_instances"]
    if counted:
        averages = {
            field: trace_info["totals"][field] / counted for field in TRACE_TOKEN_FIELDS
        }
        trace_info["averages"] = averages
        trace_info["avg_tokens_total"] = sum(averages.values())
        trace_info["avg_rounds"] = trace_info["rounds_total"] / counted if counted else None
    return trace_info


def load_locbench_ground_truth(path: Path) -> Dict[str, Dict[str, List[str]]]:
    lookup: Dict[str, Dict[str, List[str]]] = {}
    for record in read_jsonl(path):
        instance_id = record.get("instance_id")
        if not instance_id:
            continue
        edit_functions = record.get("edit_functions") or []
        functions = _normalize_symbol_locations(edit_functions)
        files = _normalize_file_list(
            [entry.split(":", 1)[0] for entry in edit_functions if isinstance(entry, str)]
        )
        modules = _normalize_symbol_locations(record.get("gt_modules") or [])
        if not modules:
            modules = _derive_modules_from_functions(functions)
        lookup[instance_id] = {
            "files": files,
            "modules": modules,
            "functions": functions,
        }
    return lookup


def load_swebench_ground_truth(path: Path, split: str) -> Dict[str, Dict[str, List[str]]]:
    lookup: Dict[str, Dict[str, List[str]]] = {}
    for record in read_jsonl(path):
        if split and record.get("split") and record["split"] != split:
            continue
        instance_id = record.get("instance_id")
        if not instance_id:
            continue
        files = _normalize_file_list(record.get("gt_files") or [])
        functions = _normalize_symbol_locations(record.get("gt_functions") or [])
        modules = _normalize_symbol_locations(record.get("gt_modules") or [])
        if not modules:
            modules = _derive_modules_from_functions(functions)
        lookup[instance_id] = {
            "files": files,
            "modules": modules,
            "functions": functions,
        }
    return lookup


def load_ground_truth(dataset_key: str, gt_path: Optional[Path], split: str) -> Dict[str, Dict[str, List[str]]]:
    resolved = Path(gt_path) if gt_path else DEFAULT_GT_FILES[dataset_key]
    if dataset_key == "loc_bench":
        return load_locbench_ground_truth(resolved)
    return load_swebench_ground_truth(resolved, split)


def _symbol_suffix(symbol: str) -> str:
    if not symbol:
        return ""
    suffix = symbol.split(".")[-1]
    return suffix.lstrip("_")


def _location_match(pred_location: str, gt_locations: Sequence[str], level: str) -> bool:
    if level == "file":
        return pred_location in gt_locations
    pred_file, pred_symbol = pred_location.split(":", 1) if ":" in pred_location else (pred_location, "")
    for gt_loc in gt_locations:
        gt_file, gt_symbol = gt_loc.split(":", 1) if ":" in gt_loc else (gt_loc, "")
        if pred_file != gt_file:
            continue
        if pred_symbol == gt_symbol:
            return True
        if level in ("module", "function"):
            pred_suffix = _symbol_suffix(pred_symbol)
            gt_suffix = _symbol_suffix(gt_symbol)
            if pred_suffix and gt_suffix and pred_suffix == gt_suffix:
                return True
    return False


def _determine_max_k(k_values: Sequence[Optional[int]], gt_dict: Dict[str, List[str]], pred_dict: Dict[str, List[str]]) -> int:
    finite = [k for k in k_values if isinstance(k, int) and k > 0]
    max_k = max(finite) if finite else 0
    for instance_id, gt_values in gt_dict.items():
        max_k = max(max_k, len(gt_values))
        max_k = max(max_k, len(pred_dict.get(instance_id, [])))
    return max(max_k, 1)


def _dcg(scores: Sequence[int]) -> float:
    total = 0.0
    for idx, score in enumerate(scores):
        if score:
            total += score / math.log2(idx + 2)
    return total


def metric_ndcg(pred_targets: List[List[int]], ideal_targets: List[List[int]], k: int) -> float:
    values = []
    for pred, ideal in zip(pred_targets, ideal_targets):
        pred_slice = pred[:k]
        ideal_slice = ideal[:k]
        ideal_dcg = _dcg(ideal_slice)
        if ideal_dcg == 0:
            values.append(0.0)
            continue
        values.append(_dcg(pred_slice) / ideal_dcg)
    return sum(values) / len(values) if values else 0.0


def metric_recall(pred_targets: List[List[int]], ideal_targets: List[List[int]], k: int) -> float:
    scores = []
    for pred, ideal in zip(pred_targets, ideal_targets):
        pred_slice = pred[:k]
        total_relevant = sum(ideal)
        if total_relevant == 0:
            scores.append(0.0)
            continue
        scores.append(sum(pred_slice) / total_relevant)
    return sum(scores) / len(scores) if scores else 0.0


def metric_precision(pred_targets: List[List[int]], _: List[List[int]], k: int) -> float:
    if k <= 0:
        return 0.0
    scores = [sum(pred[:k]) / k for pred in pred_targets]
    return sum(scores) / len(scores) if scores else 0.0


def metric_acc(pred_targets: List[List[int]], ideal_targets: List[List[int]], k: int) -> float:
    matches = []
    for pred, ideal in zip(pred_targets, ideal_targets):
        pred_slice = pred[:k]
        ideal_slice = ideal[:k]
        matches.append(int(sum(pred_slice) == sum(ideal_slice)))
    return sum(matches) / len(matches) if matches else 0.0


def metric_acc_all(pred_targets: List[List[int]], ideal_targets: List[List[int]]) -> float:
    full_k = len(pred_targets[0]) if pred_targets else 0
    return metric_acc(pred_targets, ideal_targets, k=full_k)


def metric_acc_any(pred_targets: List[List[int]], ideal_targets: List[List[int]]) -> float:
    matches = [int(any(pred)) for pred in pred_targets]
    return sum(matches) / len(matches) if matches else 0.0


def metric_map(pred_targets: List[List[int]], ideal_targets: List[List[int]], k: int) -> float:
    values = []
    for pred in pred_targets:
        rel = 0
        ap = 0.0
        for idx, score in enumerate(pred[:k]):
            if score:
                rel += 1
                ap += rel / (idx + 1)
        values.append(ap / k if k else 0.0)
    return sum(values) / len(values) if values else 0.0


METRICS = {
    "ndcg": metric_ndcg,
    "recall": metric_recall,
    "precision": metric_precision,
    "acc": metric_acc,
    "acc_all": metric_acc_all,
    "acc_any": metric_acc_any,
    "map": metric_map,
}
SPECIAL_METRIC_LABELS = {
    "acc_all": "Acc@All",
    "acc_any": "AccAny",
}

LEVEL_METRIC_KS: Dict[str, List[int]] = {
    "file": [1, 3, 5],
    "module": [5, 10],
    "function": [5, 10],
}
LEVEL_METRICS: Dict[str, List[str]] = {
    "file": ["acc"],
    "module": ["acc"],
    "function": ["acc", "acc_any"],
}
LEVEL_ORDER: Tuple[str, ...] = ("file", "module", "function")
_COLUMN_SPECS: List[Tuple[str, int, str, int]] = []
for _level in LEVEL_ORDER:
    for _k in LEVEL_METRIC_KS[_level]:
        _label = f"{_level.title()} Acc@{_k}"
        _width = max(len(_label), 14)
        _COLUMN_SPECS.append((_level, _k, _label, _width))


def evaluate_level(
    level_name: str,
    gt_lookup: Dict[str, Dict[str, List[str]]],
    pred_lookup: Dict[str, Dict[str, List[str]]],
    *,
    metrics: Sequence[str],
    k_values: Sequence[int],
    instances: Optional[Sequence[str]] = None,
    mismatch_report: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[Dict[str, float], int]:
    key = f"{level_name}s"
    considered: Dict[str, List[str]] = {}
    pred_lists: Dict[str, List[str]] = {}
    requested = set(instances) if instances else None
    for instance_id, gt in gt_lookup.items():
        if requested and instance_id not in requested:
            continue
        gt_values = gt.get(key) or []
        if not gt_values:
            continue
        considered[instance_id] = gt_values
        pred_lists[instance_id] = pred_lookup.get(instance_id, {}).get(key, [])
    if not considered:
        return {}, 0
    all_k = list(k_values)
    if any(metric in SPECIAL_METRIC_LABELS for metric in metrics):
        all_k.append(None)
    max_k = _determine_max_k(all_k, considered, pred_lists)
    pred_targets: List[List[int]] = []
    ideal_targets: List[List[int]] = []
    for instance_id, gt_values in considered.items():
        preds = pred_lists.get(instance_id, [])[:max_k]
        pred_row = [0] * max_k
        matched_targets: set = set()
        for idx, loc in enumerate(preds):
            for target in gt_values:
                if target in matched_targets:
                    continue
                if _location_match(loc, [target], level_name):
                    pred_row[idx] = 1
                    matched_targets.add(target)
                    break
        pred_targets.append(pred_row)
        ideal_row = [1 if idx < len(gt_values) else 0 for idx in range(max_k)]
        ideal_targets.append(ideal_row)
        if mismatch_report is not None and len(matched_targets) != len(gt_values):
            missing_targets = [target for target in gt_values if target not in matched_targets]
            mismatch_report.append(
                {
                    "instance_id": instance_id,
                    "level": level_name,
                    "expected": len(gt_values),
                    "matched": len(matched_targets),
                    "missing_targets": missing_targets,
                }
            )
    results: Dict[str, float] = {}
    for metric in metrics:
        if metric not in METRICS:
            raise ValueError(f"Unsupported metric: {metric}")
        func = METRICS[metric]
        if metric in SPECIAL_METRIC_LABELS:
            value = func(pred_targets, ideal_targets)
            label = SPECIAL_METRIC_LABELS[metric]
            results[label] = round(value, 4)
            continue
        for k in k_values:
            eval_k = min(k, max_k)
            value = func(pred_targets, ideal_targets, eval_k)
            label = f"{metric.upper()}@{k}"
            results[label] = round(value, 4)
    return results, len(considered)


def compute_instance_matches(
    level_name: str,
    gt_lookup: Dict[str, Dict[str, List[str]]],
    pred_lookup: Dict[str, Dict[str, List[str]]],
    instances: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    key = f"{level_name}s"
    requested = set(instances) if instances else None
    stats: List[Dict[str, Any]] = []
    for instance_id, gt_values in gt_lookup.items():
        if requested and instance_id not in requested:
            continue
        locs = gt_values.get(key) or []
        if not locs:
            continue
        preds = pred_lookup.get(instance_id, {}).get(key, [])
        matched_targets: set = set()
        for loc in preds:
            for target in locs:
                if target in matched_targets:
                    continue
                if _location_match(loc, [target], level_name):
                    matched_targets.add(target)
                    break
        stats.append(
            {
                "instance_id": instance_id,
                "gt_count": len(locs),
                "matched": len(matched_targets),
            }
        )
    return stats


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate Codex localization predictions.")
    parser.add_argument(
        "--dataset",
        default="all",
        choices=["all", "swe-bench-lite", "swe-bench-verified", "loc-bench"],
        help="Dataset to evaluate against (default: all -> swe-bench-lite and swe-bench-verified).",
    )
    parser.add_argument(
        "--annotated-path",
        type=Path,
        default=None,
        help="Predictions directory/file for annotated/repos (defaults to dataset-specific path).",
    )
    parser.add_argument(
        "--annotated-full-path",
        type=Path,
        default=None,
        help="Predictions directory/file for annotated_full/repos (defaults to dataset-specific path).",
    )
    parser.add_argument(
        "--annotated-easy-path",
        type=Path,
        default=None,
        help="Predictions directory/file for annotated_easy/repos (defaults to dataset-specific path).",
    )
    parser.add_argument(
        "--original-path",
        type=Path,
        default=None,
        help="Predictions directory/file for non-annotated repos (defaults to dataset-specific path).",
    )
    parser.add_argument(
        "--annotated-trace-path",
        type=Path,
        default=None,
        help="Trace directory/file for annotated predictions (defaults to dataset-specific path).",
    )
    parser.add_argument(
        "--annotated-full-trace-path",
        type=Path,
        default=None,
        help="Trace directory/file for annotated_full predictions (defaults to dataset-specific path).",
    )
    parser.add_argument(
        "--annotated-easy-trace-path",
        type=Path,
        default=None,
        help="Trace directory/file for annotated_easy predictions (defaults to dataset-specific path).",
    )
    parser.add_argument(
        "--original-trace-path",
        type=Path,
        default=None,
        help="Trace directory/file for non-annotated predictions (defaults to dataset-specific path).",
    )
    parser.add_argument(
        "--gt-file",
        type=Path,
        help="Optional override path for the ground-truth JSONL file.",
    )
    parser.add_argument(
        "--split",
        default="test",
        help="Split to use (only relevant for SWE-bench Lite ground truth).",
    )
    parser.add_argument(
        "--instances",
        nargs="+",
        help="Optional subset of instance IDs to evaluate.",
    )
    args = parser.parse_args()
    dataset_key = DATASET_ALIASES.get(args.dataset, args.dataset)
    args.dataset_key = dataset_key
    return args


def evaluate_prediction_set(
    label: str,
    predictions_path: Path,
    *,
    gt_lookup: Dict[str, Dict[str, List[str]]],
    instances: Optional[Sequence[str]],
    trace_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    if not predictions_path.exists():
        print(f"[info] Skipping {label}: {predictions_path} not found.")
        return None
    pred_lookup = load_predictions(predictions_path)
    if not pred_lookup:
        print(f"[info] Skipping {label}: no prediction records at {predictions_path}.")
        return None
    subset = list(dict.fromkeys(instances or sorted(pred_lookup.keys())))
    trace_usage = _collect_trace_usage(trace_path, subset)
    covered = [inst for inst in subset if inst in gt_lookup]
    missing_gt = sorted(set(subset) - set(covered))
    if missing_gt:
        print(
            f"[info] {label}: skipping {len(missing_gt)} prediction(s) without ground truth metadata.",
            file=sys.stderr,
        )
    if not covered:
        print(f"[info] Skipping {label}: no overlap between predictions and ground truth.")
        return None
    print(
        f"{label.title()}: evaluating {len(covered)} / {len(subset)} requested prediction(s) "
        f"({len(pred_lookup)} total entries)."
    )
    metrics_per_level: Dict[str, Dict[int, float]] = {}
    mismatch_details: Dict[str, List[Dict[str, Any]]] = {}
    function_misses: List[str] = []
    for level_name in LEVEL_ORDER:
        k_values = LEVEL_METRIC_KS[level_name]
        level_mismatches: List[Dict[str, Any]] = []
        metrics, _ = evaluate_level(
            level_name,
            gt_lookup,
            pred_lookup,
            metrics=LEVEL_METRICS.get(level_name, ["acc"]),
            k_values=k_values,
            instances=covered,
            mismatch_report=level_mismatches,
        )
        level_results: Dict[Any, float] = {k: metrics.get(f"ACC@{k}", 0.0) for k in k_values}
        if "AccAny" in metrics:
            level_results["any"] = metrics["AccAny"]
        metrics_per_level[level_name] = level_results
        if level_mismatches:
            mismatch_details[level_name] = level_mismatches
            if level_name == "function":
                function_misses = [
                    entry["instance_id"]
                    for entry in level_mismatches
                    if entry.get("matched", 0) == 0
                ]
    if mismatch_details:
        _print_mismatch_report(label, mismatch_details)
    record: Dict[str, Any] = {
        "label": label,
        "count": len(covered),
        "metrics": metrics_per_level,
        "file": metrics_per_level.get("file", {}).get(LEVEL_METRIC_KS["file"][0], 0.0),
        "module": metrics_per_level.get("module", {}).get(LEVEL_METRIC_KS["module"][0], 0.0),
        "function": metrics_per_level.get("function", {}).get(LEVEL_METRIC_KS["function"][0], 0.0),
        "function_misses": function_misses,
        "trace_usage": trace_usage,
    }
    if mismatch_details:
        record["mismatches"] = mismatch_details
    return record


def _print_mismatch_report(label: str, mismatch_details: Dict[str, List[Dict[str, Any]]]) -> None:
    def _format_missing(items: Sequence[str], limit: int = 5) -> str:
        if not items:
            return "none"
        if len(items) <= limit:
            return ", ".join(items)
        preview = ", ".join(items[:limit])
        return f"{preview}, ..."

    for level_name, entries in mismatch_details.items():
        # print(
        #     f"{label.title()} {level_name.capitalize()} mismatches "
        #     f"({len(entries)} instance(s) missing matches):"
        # )
        for entry in entries:
            missing_str = _format_missing(entry.get("missing_targets", []))
            expected = entry.get("expected", 0)
            matched = entry.get("matched", 0)
            # print(
            #     f"  - {entry['instance_id']}: matched {matched}/{expected}; "
            #     f"missing -> {missing_str}"
            # )


def main() -> None:
    args = parse_args()
    dataset_key = DATASET_ALIASES.get(args.dataset, args.dataset)

    def default_subdir(key: str) -> str:
        if key == "swe_bench_lite":
            return SWE_BENCH_LITE_SUBDIR
        if key == "swe_bench_verified":
            return "swebenchverified"
        return "locbench"

    dataset_list = ["swe_bench_lite", "swe_bench_verified"] if dataset_key == "all" else [dataset_key]
    all_rows = []
    for ds_key in dataset_list:
        gt_lookup = load_ground_truth(ds_key, args.gt_file, args.split)
        subdir = default_subdir(ds_key)
        annotated_path = args.annotated_path or Path("predictions_annotations") / subdir
        annotated_full_path = args.annotated_full_path or Path("predictions_annotation_full") / subdir
        annotated_easy_path = args.annotated_easy_path or Path("predictions_annotation_easy") / subdir
        original_path = args.original_path or Path("predictions") / subdir
        trace_defaults = {
            "annotated": Path("outputs_annotation") / subdir / "trace",
            "annotated_full": Path("outputs_annotation_full") / subdir / "trace",
            "annotated_easy": Path("outputs_annotation_easy") / subdir / "trace",
            "original": Path("outputs") / subdir / "trace",
        }
        annotated_trace_path = (
            args.annotated_trace_path if args.annotated_trace_path is not None else trace_defaults["annotated"]
        )
        annotated_full_trace_path = (
            args.annotated_full_trace_path if args.annotated_full_trace_path is not None else trace_defaults["annotated_full"]
        )
        annotated_easy_trace_path = (
            args.annotated_easy_trace_path if args.annotated_easy_trace_path is not None else trace_defaults["annotated_easy"]
        )
        original_trace_path = (
            args.original_trace_path if args.original_trace_path is not None else trace_defaults["original"]
        )
        modes = [
            (f"{ds_key}-annotated", annotated_path, annotated_trace_path),
            (f"{ds_key}-annotated_easy", annotated_easy_path, annotated_easy_trace_path),
            (f"{ds_key}-annotated_full", annotated_full_path, annotated_full_trace_path),
            (f"{ds_key}-original", original_path, original_trace_path),
        ]
        for label, path, trace_path in modes:
            record = evaluate_prediction_set(
                label,
                Path(path),
                gt_lookup=gt_lookup,
                instances=args.instances,
                trace_path=Path(trace_path) if trace_path else None,
            )
            if record:
                all_rows.append(record)
    if not all_rows:
        print("No prediction sets were evaluated.")
        return
    mode_width = max(len("Mode"), max(len(row["label"]) for row in all_rows))
    instances_width = max(len("Instances"), max(len(str(row["count"])) for row in all_rows))
    header = f"{'Mode':<{mode_width}} {'Instances':>{instances_width}}"
    for _, _, label, width in _COLUMN_SPECS:
        header += f" {label:>{width}}"
    print(header)
    print("-" * len(header))
    for row in all_rows:
        line = f"{row['label']:<{mode_width}} {row['count']:>{instances_width}}"
        level_metrics = row.get("metrics", {})
        for level_name, k, _, width in _COLUMN_SPECS:
            value = level_metrics.get(level_name, {}).get(k, 0.0)
            line += f" {value:>{width}.4f}"
        print(line)
    print("\nAverage token usage per instance (input + cached + output):")
    for row in all_rows:
        usage = row.get("trace_usage") or {}
        averages = usage.get("averages") or {}
        if averages:
            print(
                f"  {row['label']}: total={usage.get('avg_tokens_total', 0.0):,.1f} "
                f"(input={averages.get('input_tokens', 0.0):,.1f}, "
                f"cached={averages.get('cached_input_tokens', 0.0):,.1f}, "
                f"output={averages.get('output_tokens', 0.0):,.1f})"
            )
        else:
            print(f"  {row['label']}: trace usage unavailable.")
        warning = usage.get("warning")
        if warning:
            print(f"    note: {warning}")
        missing = usage.get("missing_instances") or []
        if missing:
            subset_size = usage.get("subset_size", 0)
            print(f"    missing trace files: {len(missing)} / {subset_size}")
        parse_failures = usage.get("parse_failures") or []
        if parse_failures:
            print(f"    unreadable trace files: {len(parse_failures)}")
    print("\nAverage interaction rounds per instance:")
    for row in all_rows:
        usage = row.get("trace_usage") or {}
        avg_rounds = usage.get("avg_rounds")
        counted = usage.get("counted_instances", 0)
        if avg_rounds is None:
            print(f"  {row['label']}: interaction data unavailable.")
            continue
        print(f"  {row['label']}: {avg_rounds:,.2f} (n={counted})")


if __name__ == "__main__":
    main()
