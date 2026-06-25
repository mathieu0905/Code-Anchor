#!/usr/bin/env python3
"""
Simple dispatcher that launches multiple swe_bench_codex.py runs in parallel.

Example:
    python scripts/swe_bench_codex_batch.py --dataset swe-bench-lite --split test \
        --prompt-mode swebenchlite --instances 0 1 2 --max-workers 2
"""

from __future__ import annotations

import argparse
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from swe_bench_codex import (
    DATASET_ALIASES,
    build_structured_output_path,
    default_predictions_path,
    load_instances,
    select_instance_by_index,
)

SCRIPT_DIR = Path(__file__).resolve().parent


@dataclass
class TaskConfig:
    label: str
    args: List[str]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run swe_bench_codex.py for multiple instances concurrently."
    )
    parser.add_argument(
        "--dataset",
        default="swe-bench-lite",
        help="Dataset key passed to swe_bench_codex.py (default: swe-bench-lite).",
    )
    parser.add_argument(
        "--split",
        default="test",
        help="Dataset split (if applicable).",
    )
    parser.add_argument(
        "--prompt-mode",
        default="locbench",
        choices=["locbench", "swebenchlite"],
        help="Prompt template to use.",
    )
    parser.add_argument(
        "--instances", nargs="+", type=int, help="Explicit integer indices to run."
    )
    parser.add_argument(
        "--index-range",
        metavar="START:END[:STEP]",
        help="Generate indices in [START, END) with optional STEP (default 1).",
    )
    parser.add_argument(
        "--instance-ids",
        nargs="+",
        help="Explicit instance_id values to run.",
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        default=1,
        help="Maximum number of concurrent swe_bench_codex.py processes.",
    )
    parser.add_argument(
        "--annotation",
        dest="annotation_mode",
        action="store_true",
        help="Run in annotation mode (outputs_* folders).",
    )
    parser.add_argument(
        "--no-annotation",
        dest="annotation_mode",
        action="store_false",
        help="Disable annotation mode (outputs/ folders).",
    )
    parser.add_argument(
        "--enable-callgraph-mcp",
        action="store_true",
        help="Append callgraph MCP usage hint to the prompt (forwarded to swe_bench_codex.py).",
    )
    parser.add_argument(
        "--callgraph-json-root",
        help="Root directory containing <instance_id>.json callgraph files (forwarded to swe_bench_codex.py).",
    )
    parser.add_argument(
        "--save-trace",
        dest="save_trace",
        action="store_true",
        help="Enable Codex trace streaming.",
    )
    parser.add_argument(
        "--no-save-trace",
        dest="save_trace",
        action="store_false",
        help="Disable trace files.",
    )
    parser.add_argument(
        "--extra-args",
        default="",
        help="Additional arguments forwarded verbatim to swe_bench_codex.py.",
    )
    parser.add_argument(
        "--prefer-annotated-repos",
        dest="prefer_annotated",
        action="store_true",
        help="Prefer annotated repositories (workspace/.../annotated_repos).",
    )
    parser.add_argument(
        "--prefer-original-repos",
        dest="prefer_annotated",
        action="store_false",
        help="Prefer original/cloned repositories.",
    )
    parser.add_argument(
        "--outputs-root",
        help="Override base directory for structured outputs (forwarded to swe_bench_codex.py).",
    )
    parser.add_argument(
        "--trace-root",
        help="Override base directory for trace files (forwarded to swe_bench_codex.py).",
    )
    parser.add_argument(
        "--predictions-root",
        help="Override base directory for predictions JSONL files (forwarded to swe_bench_codex.py).",
    )
    parser.add_argument(
        "--annotation-root",
        choices=["legacy", "easy", "full", "auto"],
        default="legacy",
        help="Which annotated repo root to prioritize when preferring annotations (legacy/annotated_repos, easy/annotated_easy, full/annotated_full_repos, or auto to try multiple).",
    )
    parser.add_argument(
        "--python-exe",
        default=sys.executable,
        help="Python interpreter to invoke swe_bench_codex.py (default: current).",
    )
    parser.add_argument(
        "--skip-existing",
        dest="skip_existing",
        action="store_true",
        help="Skip tasks whose structured outputs already exist (default).",
    )
    parser.add_argument(
        "--no-skip-existing",
        dest="skip_existing",
        action="store_false",
        help="Force rerun even if outputs exist.",
    )
    parser.set_defaults(
        annotation_mode=True,
        save_trace=True,
        prefer_annotated=True,
        skip_existing=True,
    )

    parsed = parser.parse_args()
    if not any([parsed.instances, parsed.instance_ids, parsed.index_range]):
        parser.error("Provide --instances, --instance-ids, or --index-range.")
    return parsed


def build_base_cmd(args: argparse.Namespace) -> List[str]:
    cmd = [
        args.python_exe,
        str(SCRIPT_DIR / "swe_bench_codex.py"),
        "--dataset",
        args.dataset,
        "--split",
        args.split,
        "--prompt-mode",
        args.prompt_mode,
    ]
    if args.annotation_mode:
        cmd.append("--annotation-mode")
    else:
        cmd.append("--no-annotation-mode")
    if args.save_trace:
        cmd.append("--save-trace")
    else:
        cmd.append("--no-save-trace")
    if args.extra_args:
        cmd.extend(shlex.split(args.extra_args))
    if args.prefer_annotated:
        cmd.append("--prefer-local-annotation")
    else:
        cmd.append("--no-prefer-local-annotation")
    if args.enable_callgraph_mcp:
        cmd.append("--callgraph-mcp")
    if args.callgraph_json_root:
        cmd.extend(["--callgraph-json-root", args.callgraph_json_root])
    cmd.extend(["--annotation-root", args.annotation_root])
    if args.outputs_root:
        cmd.extend(["--outputs-root", args.outputs_root])
    if args.trace_root:
        cmd.extend(["--trace-root", args.trace_root])
    if args.predictions_root:
        cmd.extend(["--predictions-root", args.predictions_root])
    cmd.extend(["--print-prompt"])
    return cmd


def build_tasks(args: argparse.Namespace) -> List[TaskConfig]:
    base_cmd = build_base_cmd(args)
    tasks: List[TaskConfig] = []
    dataset_records: Optional[List[dict]] = None
    dataset_key = DATASET_ALIASES.get(args.dataset, args.dataset)
    index_list: List[int] = []
    if args.instances:
        index_list.extend(args.instances)
    if args.index_range:
        parts = args.index_range.split(":")
        if len(parts) not in (2, 3):
            raise ValueError("index-range must be START:END or START:END:STEP")
        start = int(parts[0])
        end = int(parts[1])
        step = int(parts[2]) if len(parts) == 3 else 1
        index_list.extend(list(range(start, end, step)))
    if index_list:
        dataset_records = load_instances(dataset_key, args.split)
    for idx in index_list:
        label = f"index:{idx}"
        if dataset_records is not None:
            dataset_size = len(dataset_records)
            if idx < 0 or idx >= dataset_size:
                print(
                    f"[skip] {label} -> index out of range for dataset '{dataset_key}' (size {dataset_size})"
                )
                continue
        if args.skip_existing and dataset_records is not None:
            instance = select_instance_by_index(dataset_records, idx)
            inst_id = instance["instance_id"]
            pred_path = default_predictions_path(
                inst_id,
                args.annotation_mode,
                dataset_key,
                base_dir=Path(args.predictions_root).resolve() if args.predictions_root else None,
            )
            if pred_path.exists():
                print(f"[skip] {label} -> {pred_path} already exists")
                continue
        cmd = base_cmd + ["--index", str(idx)]
        tasks.append(TaskConfig(label, cmd))
    for instance_id in args.instance_ids or []:
        label = f"id:{instance_id}"
        if args.skip_existing:
            pred_path = default_predictions_path(
                instance_id,
                args.annotation_mode,
                dataset_key,
                base_dir=Path(args.predictions_root).resolve() if args.predictions_root else None,
            )
            if pred_path.exists():
                print(f"[skip] {label} -> {pred_path} already exists")
                continue
        cmd = base_cmd + ["--instance-id", instance_id]
        tasks.append(TaskConfig(label, cmd))
    return tasks


def run_task(task: TaskConfig) -> tuple[str, int, str, str]:
    proc = subprocess.run(task.args, capture_output=True, text=True)
    return task.label, proc.returncode, proc.stdout, proc.stderr or ""


def main() -> None:
    args = parse_args()
    tasks = build_tasks(args)
    if not tasks:
        print("Nothing to run.", file=sys.stderr)
        sys.exit(1)
    print(f"Dispatching {len(tasks)} swe_bench_codex runs with up to {args.max_workers} workers...")
    successes = 0
    failures = 0
    with ThreadPoolExecutor(max_workers=args.max_workers) as pool:
        future_to_task = {pool.submit(run_task, task): task for task in tasks}
        for future in as_completed(future_to_task):
            label = future_to_task[future].label
            try:
                label, code, stdout, stderr = future.result()
            except Exception as exc:
                failures += 1
                print(f"[{label}] crashed: {exc}", file=sys.stderr)
                continue
            if code == 0:
                successes += 1
                print(f"[{label}] ✅ completed")
                if stdout.strip():
                    print(stdout)
            else:
                failures += 1
                print(f"[{label}] ❌ exited with {code}", file=sys.stderr)
                if stdout.strip():
                    print(stdout)
                if stderr.strip():
                    print(stderr, file=sys.stderr)
    print(f"Batch finished: {successes} succeeded / {failures} failed / {len(tasks)} total.")
    sys.exit(0 if failures == 0 else 1)


if __name__ == "__main__":
    main()
