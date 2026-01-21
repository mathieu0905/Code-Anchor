# %% [markdown]
# # Codex Localization Evaluation (LocBench)
#
# Mirror swe_bench_codex_eval.py but default to evaluating LocBench outputs.

# %%
from pathlib import Path
import json
import importlib
from typing import List

import eval_localization_codex as eval_loc

eval_loc = importlib.reload(eval_loc)


# %%
# --- Configuration ---
DATASET = "loc-bench"
EVAL_ANNOTATED = True
EVAL_ORIGINAL = True
ANNOTATED_PATH = "predictions_annotations/locbench"
ORIGINAL_PATH = "predictions/locbench"
ANNOTATED_TRACE_PATH = "outputs_annotation/locbench/trace"
ORIGINAL_TRACE_PATH = "outputs/locbench/trace"
TRACE_FILE_PATTERN = "trace_{slug}.jsonl"
SPLIT = "test"
GT_FILE = None
INSTANCES = None


# %%
dataset_key = eval_loc.DATASET_ALIASES[DATASET]
GT = eval_loc.load_ground_truth(dataset_key, GT_FILE, SPLIT)
rows = []
TRACE_TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens")

LEVEL_ORDER = getattr(eval_loc, "LEVEL_ORDER", ("file", "module", "function"))
if DATASET == "loc-bench":
    LEVEL_METRIC_KS = {
        "file": [5, 10],
        "module": [10, 15],
        "function": [10, 15],
    }
else:
    LEVEL_METRIC_KS = getattr(
        eval_loc,
        "LEVEL_METRIC_KS",
        {level_name: [1] for level_name in LEVEL_ORDER},
    )
COLUMN_SPECS = []
for level_name in LEVEL_ORDER:
    for k in LEVEL_METRIC_KS.get(level_name, []):
        label = f"{level_name.title()} Acc@{k}"
        width = max(len(label), 14)
        COLUMN_SPECS.append((level_name, k, label, width))


def _slugify_instance_id(instance_id: str) -> str:
    return (instance_id or "").replace("/", "__")


def _load_trace_usage(trace_file: Path):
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
    record = {}
    for field in TRACE_TOKEN_FIELDS:
        value = usage.get(field, 0)
        try:
            record[field] = int(value)
        except (TypeError, ValueError):
            record[field] = 0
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


modes = []
if EVAL_ANNOTATED:
    modes.append(("annotated", ANNOTATED_PATH, ANNOTATED_TRACE_PATH))
if EVAL_ORIGINAL:
    modes.append(("original", ORIGINAL_PATH, ORIGINAL_TRACE_PATH))

for label, path, trace_path in modes:
    predictions_path = Path(path)
    if not predictions_path.exists():
        print(f"{label}: path {predictions_path} not found.")
        continue
    pred_lookup = eval_loc.load_predictions(predictions_path)
    if not pred_lookup:
        print(f"{label}: no prediction records at {predictions_path}.")
        continue
    subset = INSTANCES if INSTANCES else sorted(pred_lookup)
    subset = list(dict.fromkeys(subset))
    trace_dir = Path(trace_path) if trace_path else None
    trace_info = {
        "totals": {field: 0 for field in TRACE_TOKEN_FIELDS},
        "subset_size": len(subset),
        "source_dir": str(trace_dir) if trace_dir else None,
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
            usage = None
            for trace_file in reversed(matches):
                usage = _load_trace_usage(trace_file)
                if usage:
                    break
            if not usage:
                parse_failures.extend(str(p) for p in matches)
                continue
            for field in TRACE_TOKEN_FIELDS:
                trace_info["totals"][field] += usage.get(field, 0)
        if missing_traces:
            trace_info["missing_instances"] = missing_traces
        if parse_failures:
            trace_info["parse_failures"] = parse_failures
    trace_info["total_tokens"] = sum(trace_info["totals"].values())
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
        metrics, _ = eval_loc.evaluate_level(
            level_name,
            GT,
            pred_lookup,
            metrics=["acc"],
            k_values=k_values,
            instances=covered,
            mismatch_report=collected,
        )
        level_metrics[level_name] = {k: metrics.get(f"ACC@{k}", 0.0) for k in k_values}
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
    row["metrics"] = level_metrics
    if level_mismatches:
        row["mismatches"] = level_mismatches
        print(
            f"{label} mismatches at function level: "
            f"{_format_instance_list(row['function_misses'], limit=8)}"
        )
    rows.append(row)


# %%
if not rows:
    print("No prediction sets were evaluated.")
else:
    header = f"{'Mode':<12}{'Instances':>10}"
    for level_name, k, label, width in COLUMN_SPECS:
        header += f"{label:>{width}}"
print(header)
print("-" * len(header))
token_reports: List[str] = []
for row in rows:
    line = f"{row['label']:<12}{row['count']:>10}"
    level_metrics = row.get("metrics", {})
    for level_name, k, _, width in COLUMN_SPECS:
        value = level_metrics.get(level_name, {}).get(k, 0.0)
        line += f"{value:>{width}.4f}"
    print(line)
    usage = row.get("trace_usage") or {}
    if usage:
        totals = usage.get("totals") or {}
        stats = " ".join(f"{key}={totals.get(key, 0)}" for key in TRACE_TOKEN_FIELDS)
        total_tokens = usage.get("total_tokens", sum(totals.values()))
        warning = usage.get("warning")
        extra = f", warning={warning}" if warning else ""
        token_reports.append(
            f"{row['label']}: {stats} total={total_tokens} source={usage.get('source_dir')}{extra}"
        )
if token_reports:
    print("\nTrace token totals:")
    for entry in token_reports:
        print(f"  {entry}")
