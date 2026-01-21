# %% [markdown]
# # Codex Localization Evaluation
# 
# Run file/module/function metrics against Codex localization outputs.
# 

# %%
from pathlib import Path
import json
import importlib
from typing import Any, Dict, List
import eval_localization_codex as eval_loc
eval_loc = importlib.reload(eval_loc)


# %%
# --- Configuration ---

def _default_profiles():
    return [
        {
            "label": "annotated",
            "enabled": True,
            "kind": "annotated",  # "annotated" or "original"
            "variant": "legacy",  # see DEFAULT_*_LOCATIONS below
            "predictions_path": None,
            "trace_path": None,
        },
        {
            "label": "annotated_full",
            "enabled": True,
            "kind": "annotated",
            "variant": "full",
            "predictions_path": None,
            "trace_path": None,
        },
        {
            "label": "original",
            "enabled": True,
            "kind": "original",
            "variant": "default",
            "predictions_path": None,
            "trace_path": None,
        },
    ]


DATASET_KEY_ALIASES = {
    "swe-bench-lite": "swe_bench_lite",
    "swe_bench_lite": "swe_bench_lite",
    "swe-bench-verified": "swe_bench_verified",
    "swe_bench_verified": "swe_bench_verified",
    "loc-bench": "loc_bench",
    "loc_bench": "loc_bench",
}


EVAL_DATASETS = [
    {
        "dataset": "swe-bench-lite",
        "split": "test",
        "gt_file": None,
        "instances": None,
        "shared_instances_only": True,
        "profiles": _default_profiles(),
    },
    {
        "dataset": "swe-bench-verified",
        "split": "test",
        "gt_file": None,
        "instances": None,
        "shared_instances_only": True,
        "profiles": _default_profiles()
        # + [
        #     {
        #         "label": "normal_repeat",
        #         "enabled": True,
        #         "kind": "original",
        #         "predictions_path": "history/verified_repeat1/predictions/swebenchverified",
        #         "trace_path": "history/verified_repeat1/output/swebenchverified/trace",
        #     }
        # ],
    },
]
# Template used to locate trace files. \"{slug}\" is replaced with the instance_id slug.
TRACE_FILE_PATTERN = "trace_{slug}.jsonl"

DEFAULT_ANNOTATED_LOCATIONS = {
    "swe_bench_lite": {
        "legacy": (
            "predictions_annotations/swebenchlite",
            "outputs_annotation/swebenchlite/trace",
        ),
        "full": (
            "predictions_annotation_full/swebenchlite",
            "outputs_annotation_full/swebenchlite/trace",
        ),
        "easy": (
            "predictions_annotation_easy/swebenchlite",
            "outputs_annotation_easy/swebenchlite/trace",
        )
    },
    "swe_bench_verified": {
        "legacy": (
            "predictions_annotations/swebenchverified",
            "outputs_annotation/swebenchverified/trace",
        ),
        "full": (
            "predictions_annotation_full/swebenchverified",
            "outputs_annotation_full/swebenchverified/trace",
        ),
        "easy": (
            "predictions_annotation_easy/swebenchverified",
            "outputs_annotation_easy/swebenchverified/trace",
        )
    },
    "loc_bench": {
        "legacy": (
            "predictions_annotations/locbench",
            "outputs_annotation/locbench/trace",
        ),
    },
}

DEFAULT_ORIGINAL_LOCATIONS = {
    "swe_bench_lite": {
        "default": (
            "predictions/swebenchlite",
            "outputs/swebenchlite/trace",
        ),
    },
    "swe_bench_verified": {
        "default": (
            "predictions/swebenchverified",
            "outputs/swebenchverified/trace",
        ),
        "non_annotation": (
            "predictions_verified_non_annotation/swebenchverified",
            "outputs_verified_non_annotation/swebenchverified/trace",
        ),
        "easy": (
            "predictions_annotation_easy/swebenchverified",
            "outputs_annotation_easy/swebenchverified/trace",
        ),
    },
    "loc_bench": {
        "default": (
            "predictions/locbench",
            "outputs/locbench/trace",
        ),
    },
}


def _select_default_paths(preset_map, dataset_key, variant):
    dataset_presets = preset_map.get(dataset_key, {})
    if not dataset_presets:
        return None, None, None
    if variant and variant in dataset_presets:
        pred_dir, trace_dir = dataset_presets[variant]
        return pred_dir, trace_dir, variant
    fallback_variant, (pred_dir, trace_dir) = next(iter(dataset_presets.items()))
    return pred_dir, trace_dir, fallback_variant


def _resolve_profile_paths(profile: dict, dataset_key: str):
    label = profile.get("label") or profile.get("kind") or "profile"
    kind = (profile.get("kind") or "annotated").lower()
    if kind not in {"annotated", "original"}:
        print(f"{label}: unknown profile kind '{kind}', skipping.")
        return None, None
    pred_path = profile.get("predictions_path")
    trace_path = profile.get("trace_path")
    variant = profile.get("variant")
    preset_map = DEFAULT_ANNOTATED_LOCATIONS if kind == "annotated" else DEFAULT_ORIGINAL_LOCATIONS
    if (pred_path is None or trace_path is None) and dataset_key not in preset_map:
        print(
            f"{label}: no default directories for dataset '{dataset_key}' (kind={kind}). "
            "Set predictions_path / trace_path explicitly."
        )
        return None, None
    if pred_path is None or trace_path is None:
        default_pred, default_trace, chosen_variant = _select_default_paths(preset_map, dataset_key, variant)
        if default_pred is None:
            print(
                f"{label}: no default directories for dataset '{dataset_key}' (kind={kind}). "
                "Set predictions_path / trace_path explicitly."
            )
            return None, None
        if variant and chosen_variant and chosen_variant != variant:
            print(
                f"{label}: variant '{variant}' unavailable for dataset '{dataset_key}', "
                f"using '{chosen_variant}' defaults."
            )
        if pred_path is None:
            pred_path = default_pred
        if trace_path is None:
            trace_path = default_trace
    return pred_path, trace_path


TRACE_TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens")
LEVEL_ORDER = getattr(eval_loc, "LEVEL_ORDER", ("file", "module", "function"))
LEVEL_METRIC_KS = getattr(
    eval_loc,
    "LEVEL_METRIC_KS",
    {level_name: [1] for level_name in LEVEL_ORDER},
)
LEVEL_METRICS = getattr(
    eval_loc,
    "LEVEL_METRICS",
    {level_name: ["acc"] for level_name in LEVEL_ORDER},
)
COLUMN_SPECS = list(getattr(eval_loc, "_COLUMN_SPECS", []))
if not COLUMN_SPECS:
    for level_name in LEVEL_ORDER:
        for k in LEVEL_METRIC_KS.get(level_name, []):
            label = f"{level_name.title()} Acc@{k}"
            width = max(len(label), 14)
            COLUMN_SPECS.append((level_name, k, label, width))
FUNCTION_BUCKETS = [
    (1, 1, "=1"),
    (2, 3, "2-3"),
    (4, 10, "4-10"),
    (11, None, "11+"),
]


def _slugify_instance_id(instance_id: str) -> str:
    return (instance_id or "").replace("/", "__")


def _extract_item_index(value: str):
    if not isinstance(value, str):
        return None
    if not value.startswith("item_"):
        return None
    _, _, suffix = value.partition("_")
    try:
        return int(suffix)
    except ValueError:
        return None


def _load_trace_stats(trace_file: Path):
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


def _format_instance_list(instances, limit=None):
    values = sorted(instances or [])
    if not values:
        return "None"
    if limit is None or limit >= len(values):
        return ", ".join(values)
    snippet = ", ".join(values[:limit])
    if len(values) > limit:
        snippet += ", ..."
    return snippet


def _summarize_function_coverage(stats: List[Dict[str, float]]):
    if not stats:
        return None, []

    def _avg_coverage(entries):
        if not entries:
            return None
        total = 0.0
        for entry in entries:
            gt = entry.get("gt_count") or 0
            matched = entry.get("matched") or 0
            total += (matched / gt) if gt else 0.0
        return total / len(entries)

    def _hit_any(entries):
        if not entries:
            return None
        hits = sum(1 for entry in entries if (entry.get("matched") or 0) > 0)
        return hits / len(entries)

    overall = _avg_coverage(stats)
    bucket_results = []
    for lower, upper, label in FUNCTION_BUCKETS:
        bucket_entries = [
            entry
            for entry in stats
            if (lower is None or entry.get("gt_count", 0) >= lower)
            and (upper is None or entry.get("gt_count", 0) <= upper)
        ]
        if not bucket_entries:
            continue
        bucket_results.append(
            {
                "label": label,
                "count": len(bucket_entries),
                "hit_any": _hit_any(bucket_entries) or 0.0,
                "coverage": _avg_coverage(bucket_entries) or 0.0,
            }
        )
    return overall, bucket_results


def _evaluate_dataset(config: dict):
    dataset = config.get("dataset", "swe-bench-lite")
    dataset_key = DATASET_KEY_ALIASES.get(dataset, dataset)
    split = config.get("split", "test")
    gt_file = config.get("gt_file")
    instances = config.get("instances")
    shared_only = config.get("shared_instances_only", False)
    profiles = config.get("profiles") or []
    resolved_profiles = []
    for profile in profiles:
        if not profile.get("enabled", True):
            continue
        label = profile.get("label") or profile.get("kind")
        pred_path, trace_path = _resolve_profile_paths(profile, dataset_key)
        if not pred_path:
            continue
        resolved_profiles.append((label, pred_path, trace_path))
    if not resolved_profiles:
        print(f"[{dataset}] No evaluation profiles configured; skipping.")
        return []
    if not gt_file and dataset_key not in eval_loc.DEFAULT_GT_FILES:
        print(
            f"[{dataset}] No default ground-truth file is known; please set gt_file "
            "in the dataset configuration."
        )
        return []
    GT = eval_loc.load_ground_truth(dataset_key, gt_file, split)
    rows = []
    print(f"\n=== Dataset: {dataset} (split={split}) ===")
    ready_profiles = []
    for label, path, trace_path in resolved_profiles:
        predictions_path = Path(path)
        if not predictions_path.exists():
            print(f"{label}: path {predictions_path} not found.")
            continue
        pred_lookup = eval_loc.load_predictions(predictions_path)
        if not pred_lookup:
            print(f"{label}: no prediction records at {predictions_path}.")
            continue
        ready_profiles.append(
            {
                "label": label,
                "trace_path": trace_path,
                "pred_lookup": pred_lookup,
                "predictions_path": predictions_path,
            }
        )
    if not ready_profiles:
        print(f"[{dataset}] No prediction sets were evaluated.")
        return []
    evaluation_subset = None
    if instances:
        evaluation_subset = list(dict.fromkeys(instances))
    elif shared_only:
        shared_instances = None
        for profile in ready_profiles:
            inst_set = set(profile["pred_lookup"])
            shared_instances = inst_set if shared_instances is None else shared_instances & inst_set
        evaluation_subset = sorted(shared_instances or [])
        if not evaluation_subset:
            print(
                f"[{dataset}] No shared prediction instances across profiles; skipping."
            )
            return []
        print(
            f"[{dataset}] Restricting evaluation to {len(evaluation_subset)} shared instance(s)."
        )
    for profile in ready_profiles:
        label = profile["label"]
        trace_path = profile["trace_path"]
        pred_lookup = profile["pred_lookup"]
        subset = evaluation_subset if evaluation_subset is not None else sorted(pred_lookup)
        subset = list(dict.fromkeys(subset))
        trace_dir = Path(trace_path) if trace_path else None
        trace_info = {
            "totals": {field: 0 for field in TRACE_TOKEN_FIELDS},
            "subset_size": len(subset),
            "source_dir": str(trace_dir) if trace_dir else None,
            "counted_instances": 0,
            "rounds_total": 0,
        }
        if trace_dir is None:
            trace_info["warning"] = "Trace path not configured."
        elif not trace_dir.exists():
            trace_info["warning"] = f"Trace path {trace_dir} not found."
        else:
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
        counted_instances = trace_info.get("counted_instances", 0)
        if counted_instances:
            averages = {}
            for field in TRACE_TOKEN_FIELDS:
                averages[field] = trace_info["totals"][field] / counted_instances
            trace_info["averages"] = averages
            trace_info["avg_tokens_total"] = sum(averages.values())
            trace_info["avg_rounds"] = trace_info["rounds_total"] / counted_instances
        row = {
            "label": label,
            "count": 0,
            "trace_usage": trace_info,
            "function_misses": [],
            "metrics": {},
        }
        covered = [inst for inst in subset if inst in GT]
        missing_gt = sorted(set(subset) - set(covered))
        if missing_gt:
            print(f"{label}: skipping {len(missing_gt)} prediction(s) without ground truth metadata.")
        if not covered:
            print(f"{label}: no overlap between predictions and ground truth.")
            continue
        print(
            f"{label.title()}: evaluating {len(covered)} / {len(subset)} requested prediction(s) "
            f"({len(pred_lookup)} total entries)."
        )
        row["count"] = len(covered)
        row["instances"] = list(covered)
        level_mismatches = {}
        level_metrics = {}
        for level_name in LEVEL_ORDER:
            k_values = LEVEL_METRIC_KS.get(level_name, [])
            if not k_values:
                continue
            collected = []
            metric_list = LEVEL_METRICS.get(level_name, ["acc"])
            metrics, _ = eval_loc.evaluate_level(
                level_name,
                GT,
                pred_lookup,
                metrics=metric_list,
                k_values=k_values,
                instances=covered,
                mismatch_report=collected,
            )
            metric_values = {k: metrics.get(f"ACC@{k}", 0.0) for k in k_values}
            if "AccAny" in metrics:
                metric_values["any"] = metrics["AccAny"]
            level_metrics[level_name] = metric_values
            primary_k = k_values[0]
            row[level_name] = level_metrics[level_name].get(primary_k, 0.0)
            if collected:
                level_mismatches[level_name] = collected
                if level_name == "function":
                    row["function_misses"] = [
                        entry["instance_id"]
                        for entry in collected
                        if entry.get("matched", 0) == 0
                    ]
            if level_name == "function":
                instance_stats = eval_loc.compute_instance_matches(
                    "function", GT, pred_lookup, covered
                )
                overall_cov, bucket_stats = _summarize_function_coverage(instance_stats)
                if overall_cov is not None:
                    row["function_coverage"] = overall_cov
                if bucket_stats:
                    row["function_bucket_stats"] = bucket_stats
        if level_mismatches:
            row["mismatches"] = level_mismatches
        row["metrics"] = level_metrics
        rows.append(row)
    if not rows:
        print(f"[{dataset}] No prediction sets were evaluated.")
        return []
    header = f"{'Mode':<12} {'Instances':>10}"
    for _, _, col_label, width in COLUMN_SPECS:
        header += f" {col_label:>{width}}"
    print(header)
    print('-' * len(header))
    for row in rows:
        line = f"{row['label']:<12} {row['count']:>10}"
        level_metrics = row.get("metrics") or {}
        for level_name, k, _, width in COLUMN_SPECS:
            value = level_metrics.get(level_name, {}).get(k, 0.0)
            line += f" {value:>{width}.4f}"
        print(line)

    print("\nAverage token usage per instance (input + cached + output):")
    for row in rows:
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
    for row in rows:
        usage = row.get("trace_usage") or {}
        avg_rounds = usage.get("avg_rounds")
        counted = usage.get("counted_instances", 0)
        if avg_rounds is None:
            print(f"  {row['label']}: interaction data unavailable.")
            continue
        print(f"  {row['label']}: {avg_rounds:.1f} round(s) over {counted} trace(s)")
    # print("\nFunction coverage and Hit@Any by GT size:")
    # for row in rows:
    #     bucket_stats = row.get("function_bucket_stats") or []
    #     coverage = row.get("function_coverage")
    #     if not bucket_stats and coverage is None:
    #         continue
    #     if coverage is not None:
    #         print(f"  {row['label']}: overall coverage {coverage * 100:.2f}%")
    #     else:
    #         print(f"  {row['label']}: coverage unavailable.")
    #     if not bucket_stats:
    #         continue
    #     print("      Bucket    Inst   Hit@Any   Coverage")
    #     for entry in bucket_stats:
    #         print(
    #             f"      {entry['label']:<6} {entry['count']:>7} "
    #             f"{entry['hit_any'] * 100:>8.2f}% {entry['coverage'] * 100:>9.2f}%"
    #         )
    # print()

    summary_lines = [
        "## Function Localization Summary",
        "",
        "| Mode | Evaluated Instances | Function Misses | Missing Instance IDs |",
        "| --- | --- | --- | --- |",
    ]
    row_lookup = {row["label"]: row for row in rows}
    summary_payload = {
        "dataset": dataset,
        "split": split,
        "modes": {
            label: {
                "instances": sorted(value.get("instances") or []),
                "function_misses": sorted(value.get("function_misses") or []),
                "function_coverage": value.get("function_coverage"),
                "function_buckets": value.get("function_bucket_stats") or [],
            }
            for label, value in row_lookup.items()
        },
        "annotated_success_original_fail": [],
        "annotated_fail_original_success": [],
        "shared_instances": [],
    }
    for row in rows:
        misses = row.get("function_misses") or []
        summary_lines.append(
            f"| {row['label']} | {row['count']} | {len(misses)} | {_format_instance_list(misses, limit=10)} |"
        )
    summary_lines.append("")
    summary_lines.append("### Function Coverage")
    for row in rows:
        coverage = row.get("function_coverage")
        if coverage is None:
            continue
        summary_lines.append(
            f"- {row['label']}: {coverage * 100:.2f}% avg matched/GT coverage"
        )
        bucket_stats = row.get("function_bucket_stats") or []
        if not bucket_stats:
            continue
        bucket_str = ", ".join(
            f"{entry['label']}: Hit@Any {entry['hit_any'] * 100:.1f}%, "
            f"Coverage {entry['coverage'] * 100:.1f}% ({entry['count']} inst)"
            for entry in bucket_stats
        )
        summary_lines.append(f"  - by GT size: {bucket_str}")
    annotated_row = row_lookup.get("annotated")
    original_row = row_lookup.get("original")
    summary_lines.append("")
    summary_lines.append("## Annotated vs Original Function Accuracy")
    if not annotated_row or not original_row:
        summary_lines.append("No comparison available (only one prediction set evaluated).")
    else:
        annotated_instances = set(annotated_row.get("instances") or [])
        original_instances = set(original_row.get("instances") or [])
        shared_instances = annotated_instances & original_instances
        if not shared_instances:
            summary_lines.append("No overlapping instances between annotated and original predictions.")
        else:
            annotated_misses = set(annotated_row.get("function_misses") or [])
            original_misses = set(original_row.get("function_misses") or [])
            annotated_success = shared_instances - annotated_misses
            original_success = shared_instances - original_misses
            ann_correct_orig_wrong = sorted(annotated_success - original_success)
            ann_wrong_orig_correct = sorted(original_success - annotated_success)
            summary_payload["shared_instances"] = sorted(shared_instances)
            summary_payload["annotated_success_original_fail"] = ann_correct_orig_wrong
            summary_payload["annotated_fail_original_success"] = ann_wrong_orig_correct
            summary_lines.append(
                f"- Annotated ✅ / Original ❌: {len(ann_correct_orig_wrong)} instance(s)\n"
                f"  - {_format_instance_list(ann_correct_orig_wrong)}"
            )
            summary_lines.append(
                f"- Annotated ❌ / Original ✅: {len(ann_wrong_orig_correct)} instance(s)\n"
                f"  - {_format_instance_list(ann_wrong_orig_correct)}"
            )
    summary_lines.append("")
    summary_lines.append("```json")
    summary_lines.append(json.dumps(summary_payload, indent=2, sort_keys=True))
    summary_lines.append("```")
    md_output = "\n".join(summary_lines)
    md_path = Path(f"evaluation/function_localization_summary_{dataset_key}.md")
    md_path.write_text(md_output, encoding="utf-8")
    return rows


# %%
all_rows = []
for dataset_cfg in EVAL_DATASETS:
    all_rows.extend(_evaluate_dataset(dataset_cfg))
