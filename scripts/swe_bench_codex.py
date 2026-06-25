#!/usr/bin/env python3
"""Standalone driver that mirrors the swe_bench_codex.ipynb workflow.

The script keeps every piece of logic local to this file so that we can:
1. Load SWE-bench Lite (or LocBench) instances.
2. Build prompts that match the LocAgent-style localization instructions.
3. Resolve local repositories (annotated or cloned copies).
4. Invoke the codex CLI for localization-only tasks.
5. Normalize Codex outputs into found_files/found_modules/found_functions.
6. Emit structured JSON plus predictions JSONL records for evaluation.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from datasets import load_dataset

try:
    from util.prompts import general_prompt  # type: ignore
except ModuleNotFoundError:
    class _GeneralPromptFallback:
        PR_TEMPLATE = """We need solve the following problem. Please inspect the repository, identify the files and functions that must change, and produce a patch.

Problem title:
{title}

Problem description:
{description}
"""

    general_prompt = _GeneralPromptFallback()


REPO_ROOT = Path(__file__).resolve().parent.parent
MODEL_NAME = "codex-cli"
DATASET_DIR = REPO_ROOT / "dataset"
DEFAULT_MANIFEST_PATH = DATASET_DIR / "annotated_repo_pairs.json"
WORKSPACES = {
    "swe_bench_lite": REPO_ROOT / "workspace" / "swe_bench_lite",
    "loc_bench": REPO_ROOT / "workspace" / "loc_bench",
    "swe_bench_verified": REPO_ROOT / "workspace" / "swe_bench_verified",
}
HUGGINGFACE_DATASETS = {
    "swe_bench_lite": ("princeton-nlp/SWE-bench_Lite",),
}
LOCAL_DATASET_FILES = {
    "loc_bench": DATASET_DIR / "loc_bench_test_full_raw.jsonl",
    "swe_bench_lite": DATASET_DIR / "swe_bench_lite_czlll_test.jsonl",
    "swe_bench_verified": DATASET_DIR / "swe_bence_verified.jsonl",
}
GROUND_TRUTH_FILES = {
    "swe_bench_lite": DATASET_DIR / "swe_bench_lite_gt_functions.jsonl",
    "loc_bench": DATASET_DIR / "loc_bench_test_full_raw.jsonl",
}
DATASET_ALIASES = {
    "swe-bench-lite": "swe_bench_lite",
    "swe_bench_lite": "swe_bench_lite",
    "loc-bench": "loc_bench",
    "loc_bench": "loc_bench",
    "swe-bench-verified": "swe_bench_verified",
    "swe_bench_verified": "swe_bench_verified",
}
DATASET_OUTPUT_SUBDIRS = {
    "swe_bench_lite": "swebenchlite",
    "loc_bench": "locbench",
    "swe_bench_verified": "swebenchverified",
}


def _slugify_instance_id(instance_id: str) -> str:
    return instance_id.replace("/", "__")


def _output_subdir(dataset_key: str) -> str:
    return DATASET_OUTPUT_SUBDIRS.get(dataset_key, dataset_key.replace("-", "_"))


def _default_outputs_base(annotation_mode: bool, dataset_key: str) -> Path:
    return Path("outputs_annotation" if annotation_mode else "outputs") / _output_subdir(dataset_key)


def build_structured_output_path(
    instance_id: str,
    annotation_mode: bool,
    dataset_key: str = "swe_bench_lite",
    override: Optional[str] = None,
    base_dir: Optional[Path] = None,
) -> Path:
    if override:
        path = Path(override)
    else:
        slug = _slugify_instance_id(instance_id)
        base = Path(base_dir) if base_dir else _default_outputs_base(annotation_mode, dataset_key)
        path = base / "structured" / f"codex_{slug}.json"
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def build_trace_path(
    instance_id: str,
    annotation_mode: bool,
    dataset_key: str = "swe_bench_lite",
    override: Optional[str] = None,
    base_dir: Optional[Path] = None,
) -> Path:
    if override:
        path = Path(override)
    else:
        slug = _slugify_instance_id(instance_id)
        base = Path(base_dir) if base_dir else _default_outputs_base(annotation_mode, dataset_key)
        path = base / "trace" / f"trace_{slug}.jsonl"
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def default_predictions_path(
    instance_id: str,
    annotation_mode: bool,
    dataset_key: str,
    base_dir: Optional[Path] = None,
) -> Path:
    slug = _slugify_instance_id(instance_id)
    if base_dir:
        base = Path(base_dir)
    else:
        base = Path("predictions_annotations" if annotation_mode else "predictions") / _output_subdir(dataset_key)
    return (base / f"codex-{slug}.jsonl").resolve()


def build_predictions_path(
    instance_id: str,
    annotation_mode: bool,
    dataset_key: str = "swe_bench_lite",
    override: Optional[str] = None,
    base_dir: Optional[Path] = None,
) -> Path:
    path = (
        Path(override).resolve()
        if override
        else default_predictions_path(instance_id, annotation_mode, dataset_key, base_dir=base_dir)
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def write_prediction_record(
    instance_id: str,
    data: dict,
    annotation_mode: bool,
    dataset_key: str = "swe_bench_lite",
    *,
    override: Optional[str] = None,
    predictions_base_dir: Optional[Path] = None,
) -> Path:
    path = build_predictions_path(
        instance_id,
        annotation_mode,
        dataset_key,
        override=override,
        base_dir=predictions_base_dir,
    )
    record = {
        "instance_id": instance_id,
        "found_files": data.get("found_files", []),
        "found_modules": data.get("found_modules", []),
        "found_functions": data.get("found_entities", []),
        "model_name_or_path": MODEL_NAME,
    }
    path.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def extract_localization_from_trace(trace_path: Path) -> dict:
    last_payload: Optional[dict] = None
    with trace_path.open("r", encoding="utf-8") as tf:
        for line in tf:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("type") != "item.completed":
                continue
            item = event.get("item") or {}
            if item.get("type") != "agent_message":
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            try:
                payload = _parse_json_with_codeblock_fallback(text)
            except Exception:
                payload = {"raw_output_loc": [text]}
            last_payload = payload
    if last_payload is None:
        raise ValueError(f"No agent_message entries found in trace: {trace_path}")
    return last_payload


def regenerate_outputs_from_trace(
    trace_path: Path,
    instance_id: str,
    *,
    annotation_mode: bool,
    dataset_key: str = "swe_bench_lite",
    structured_override: Optional[str] = None,
    pred_override: Optional[str] = None,
    structured_base_dir: Optional[Path] = None,
    predictions_base_dir: Optional[Path] = None,
):
    payload = extract_localization_from_trace(trace_path)
    normalized = normalize_localize_output(payload)
    structured_path = build_structured_output_path(
        instance_id,
        annotation_mode,
        dataset_key,
        override=structured_override,
        base_dir=structured_base_dir,
    )
    structured_path.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    pred_path = write_prediction_record(
        instance_id,
        normalized,
        annotation_mode=annotation_mode,
        dataset_key=dataset_key,
        override=pred_override,
        predictions_base_dir=predictions_base_dir,
    )
    return {
        "structured_path": structured_path,
        "pred_path": pred_path,
        "data": normalized,
    }

LOC_PROMPT_TEMPLATE = """
# Task
You will be provided with a GitHub issue description plus read-only access to the repository.
Your goal is to localize the files, classes, and functions that most likely require updates to
address the issue. Do not write or apply patches—only reason about where the fix belongs.

## Approach
1. Understand the reported problem, expected behavior, and any provided repro steps.
2. Explore the repository structure mentally to figure out which subsystems are involved.
3. Trace how requests/commands/data flow through the codepaths that exhibit the bug or
   would be impacted by the new feature.
4. Pinpoint concrete files and symbols (classes/functions/methods) that must be examined
   or modified. Consider upstream/downstream dependencies that make those locations critical.

## Final Response Format
Produce a JSON object with the following schema (sorted by descending confidence):
```
{
  "status": "done",
  "found_files": [
    {"path": "path/to/file.py", "confidence": 0.93, "confidence_reason": "..."},
    ...
  ],
  "found_modules": [
    {"path": "path/to/file.py:ClassName", "confidence": 0.90, "confidence_reason": "..."},
    ...
  ],
  "found_functions": [
    {"path": "path/to/file.py:function_name", "confidence": 0.88, "confidence_reason": "..."},
    ...
  ],
  "raw_output_loc": [
    "Optional notes or doc references"
  ]
}
```
Guidelines:
- Paths must be repository-relative and use forward slashes.
- Every function entry must have a corresponding module and file entry.
- Confidence is a float in [0, 1]; include a short reason referencing your investigation.
- Include at least three high-quality candidates whenever possible.
- Return only the final JSON (no surrounding commentary).
"""

SWE_PROMPT_TEMPLATE = """
# Task
You are studying an issue from the `{package_name}` project in SWE-bench Lite.
Localize the concrete files, modules, and functions that explain or must change to resolve the issue.

## What to Consider
1. Break the problem statement into categories (symptoms, error traces, repro steps, context).
2. Reconstruct the execution flow touching `{package_name}` modules and related dependencies.
3. Identify which components read/write the data structures mentioned or emit the failing behavior.
4. Produce the same JSON output described above (status + found_files/modules/functions) with
   descending confidence and concise reasoning for each entry.

Stick to localization—do not propose code edits. Return only the JSON object.
"""


def load_manifest_index(path: Path) -> Dict[str, Dict[str, dict]]:
    if not path.exists():
        return {}
    try:
        entries = json.loads(path.read_text())
    except Exception:
        return {}
    cache: Dict[str, Dict[str, dict]] = {}
    for entry in entries:
        dataset_key = entry.get("dataset")
        instance_id = entry.get("instance_id")
        if not dataset_key or not instance_id:
            continue
        normalized = dict(entry)
        for field in ("annotated_path", "original_path"):
            raw_val = normalized.get(field)
            if not raw_val:
                continue
            abs_path = Path(raw_val)
            if not abs_path.is_absolute():
                abs_path = REPO_ROOT / raw_val
            normalized[field] = str(abs_path)
        cache.setdefault(dataset_key, {})[instance_id] = normalized
    return cache


MANIFEST_CACHE = load_manifest_index(DEFAULT_MANIFEST_PATH)


def _load_jsonl(path: Path) -> List[dict]:
    if not path.exists():
        return []
    rows: List[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def load_instances(dataset_key: str, split: str) -> List[dict]:
    local_path = LOCAL_DATASET_FILES.get(dataset_key)
    if local_path:
        return _load_jsonl(local_path)
    if dataset_key in HUGGINGFACE_DATASETS:
        (name,) = HUGGINGFACE_DATASETS[dataset_key]
        ds = load_dataset(name, split=split)
        return [{key: record[key] for key in record.keys()} for record in ds]
    raise ValueError(f"Unsupported dataset key: {dataset_key}")


def load_ground_truth_lookup(dataset_key: str) -> Dict[str, dict]:
    path = GROUND_TRUTH_FILES.get(dataset_key)
    lookup: Dict[str, dict] = {}
    if not path or not path.exists():
        return lookup
    for row in _load_jsonl(path):
        instance_id = row.get("instance_id")
        if not instance_id:
            continue
        if dataset_key == "loc_bench":
            edit_functions = row.get("edit_functions") or []
            edit_files = sorted({fn.split(":")[0] for fn in edit_functions})
            lookup[instance_id] = {
                "gt_files": edit_files,
                "gt_functions": edit_functions,
            }
        else:
            lookup[instance_id] = {
                "gt_files": row.get("gt_files") or [],
                "gt_functions": row.get("gt_functions") or [],
            }
    return lookup


def select_instance(instances: List[dict], index: int, instance_id: Optional[str]) -> dict:
    if instance_id:
        for row in instances:
            if row.get("instance_id") == instance_id:
                return dict(row)
        raise ValueError(f"Instance ID {instance_id} not found in dataset.")
    if not instances:
        raise ValueError("Dataset split is empty.")
    idx = max(0, min(len(instances) - 1, int(index)))
    return dict(instances[idx])


def select_instance_by_index(dataset_split, idx: int) -> dict:
    """Utility used by the batch runner: returns a dict for the given index."""
    record = dataset_split[int(idx)]
    if isinstance(record, dict):
        return dict(record)
    try:
        return {key: record[key] for key in record.keys()}
    except Exception:
        return dict(record)


def build_locbench_prompt(instance: dict) -> str:
    return f"{LOC_PROMPT_TEMPLATE}\n\n{_problem_block(instance)}"


def build_swebenchlite_prompt(instance: dict) -> str:
    package_name = (instance.get("instance_id") or "").split("__")[0]
    instruction = SWE_PROMPT_TEMPLATE.format(package_name=package_name)
    return f"{instruction}\n\n{_problem_block(instance)}"


def _problem_block(instance: dict) -> str:
    lines = (instance.get("problem_statement") or "").strip().splitlines()
    title = lines[0] if lines else instance.get("instance_id", "Task")
    description = "\n".join(lines[1:]).strip() or "No further description provided."
    return general_prompt.PR_TEMPLATE.format(title=title, description=description)


def build_prompt_for_mode(instance: dict, prompt_mode: str) -> str:
    mode = (prompt_mode or "locbench").lower()
    if mode == "locbench":
        return build_locbench_prompt(instance)
    if mode == "swebenchlite":
        return build_swebenchlite_prompt(instance)
    raise ValueError(f"Unknown prompt mode: {prompt_mode}")


def append_callgraph_hint(prompt: str, instance_id: str, json_root: Optional[str]) -> str:
    hint = [
        "## Callgraph MCP (required)\n",
        "- There is an MCP server named `callgraph` exposing a tool `find_callers` that returns callers of functions/classes/files using a precomputed call graph JSON.",
        f"- repo_id (fixed for this run): `{instance_id}`",
    ]
    if json_root:
        hint.append(
            f"- graph_root (default): `{json_root}` (expects `<repo_id>.json` inside; "
            f"e.g., `{json_root}/{instance_id}.json`)"
        )
        example_graph_path = f"{json_root}/{instance_id}.json"
    else:
        hint.append(
            "- graph_root/graph_path: use graph_root to point at the directory containing `<repo_id>.json`, "
            "or graph_path to point directly at that JSON file."
        )
        example_graph_path = "<graph_root>/<repo_id>.json"

    hint.append(
        "- Tool signature (on server `callgraph`): "
        "find_callers(repo_id, target_entities, pattern=None, traversal_depth=2, max_results=50, graph_root=None, graph_path=None)."
    )
    hint.append(
        f"- Typical call for this instance: find_callers(repo_id=\"{instance_id}\", "
        f"target_entities=[\"path/to/file.py:QualifiedName\"], traversal_depth=2, max_results=20, "
        f"graph_path=\"{example_graph_path}\")."
    )
    hint.append(
        "- Behavioral rule:\n"
        "  - Whenever you need to know “who calls X” for any function/class/method/file, first identify a concrete entity id like `astropy/modeling/separable.py:separability_matrix`.\n"
        "  - Then call `find_callers` with that id in `target_entities` before reasoning about its callers.\n"
        "  - You are not allowed to claim knowledge of callers without having called `find_callers` for that symbol in this conversation."
    )
    return "\n".join(hint) + "\n\n" + prompt


def resolve_repo_location(
    instance: dict,
    dataset_key: str,
    *,
    prefer_local_annotation: bool = True,
    checkout_if_missing: bool = True,
    annotation_root_preference: str = "legacy",
) -> Tuple[Optional[Path], str]:
    """Find or clone the repository for the given instance."""
    instance_id = instance["instance_id"]
    base_commit = instance.get("base_commit", "")
    short_commit = base_commit[:7] if base_commit else ""
    manifest_entry = MANIFEST_CACHE.get(dataset_key, {}).get(instance_id)
    workspace = WORKSPACES.get(dataset_key)
    candidates: List[Tuple[str, Optional[Path]]] = []
    if prefer_local_annotation and workspace:
        annotated_full = workspace / "annotated_full_repos" / f"{instance_id}__{short_commit}"
        annotated_easy = workspace / "annotated_easy" / f"{instance_id}__{short_commit}"
        annotated_legacy = workspace / "annotated_repos" / f"{instance_id}__{short_commit}"
        if annotation_root_preference == "full":
            ann_dirs = [annotated_full]
        elif annotation_root_preference == "legacy":
            ann_dirs = [annotated_legacy]
        elif annotation_root_preference == "easy":
            ann_dirs = [annotated_easy]
        else:
            ann_dirs = [annotated_full, annotated_easy, annotated_legacy]
        for ann_path in ann_dirs:
            candidates.append(("annotated", ann_path))
    if manifest_entry:
        ann = manifest_entry.get("annotated_path")
        orig = manifest_entry.get("original_path")
        manifest_candidates: List[Tuple[str, Optional[Path]]] = []
        if prefer_local_annotation:
            manifest_candidates.extend(
                [
                    ("annotated", Path(ann) if ann else None),
                    ("original", Path(orig) if orig else None),
                ]
            )
        else:
            manifest_candidates.extend(
                [
                    ("original", Path(orig) if orig else None),
                    ("annotated", Path(ann) if ann else None),
                ]
            )
        candidates.extend(manifest_candidates)
    if workspace:
        cloned_guess = workspace / "cloned_repos" / instance_id
        candidates.append(("cloned", cloned_guess))
    for kind, path in candidates:
        if not path:
            continue
        if path.is_dir():
            try:
                next(path.iterdir())
            except StopIteration:
                continue
            return path, kind
    if not checkout_if_missing:
        raise FileNotFoundError(f"No local repository found for {instance_id}")
    if not workspace:
        raise FileNotFoundError(f"No workspace configured for dataset {dataset_key}")
    repo_dir = workspace / "cloned_repos" / instance_id
    repo_dir.parent.mkdir(parents=True, exist_ok=True)
    ensure_repo_checked_out(instance["repo"], base_commit, str(repo_dir))
    return repo_dir, "checked_out"


def ensure_repo_checked_out(repo: str, commit: str, dest_dir: str, protocol: str = "https") -> None:
    url = f"https://github.com/{repo}.git" if protocol == "https" else f"git@github.com:{repo}.git"
    os.makedirs(dest_dir, exist_ok=True)
    git_dir = Path(dest_dir) / ".git"
    if not git_dir.exists():
        run(["git", "init"], cwd=dest_dir)
        run(["git", "remote", "add", "origin", url], cwd=dest_dir, check=False)
    run(["git", "fetch", "--depth", "1", "origin", commit], cwd=dest_dir)
    run(["git", "checkout", "--detach", commit], cwd=dest_dir)


def _prepare_repo_state(
    repo_dir: Optional[Path],
    *,
    stash_if_dirty: bool = True,
) -> Tuple[Optional[str], bool, bool]:
    if not repo_dir or not repo_dir.exists():
        return None, False, False
    orig_head = None
    did_stash = False
    should_reset = True
    if _is_git_repo(repo_dir):
        try:
            orig_head = run(["git", "rev-parse", "HEAD"], cwd=str(repo_dir)).stdout.strip()
            status = run(["git", "status", "--porcelain"], cwd=str(repo_dir)).stdout.strip()
            if status and stash_if_dirty:
                run(["git", "stash", "push", "-u", "-m", "codex-notebook-stash"], cwd=str(repo_dir), check=False)
                did_stash = True
            elif status and not stash_if_dirty:
                # Preserve existing uncommitted changes (e.g., annotation hints).
                should_reset = False
            run(["git", "config", "user.email", "codex@example.com"], cwd=str(repo_dir), check=False)
            run(["git", "config", "user.name", "codex"], cwd=str(repo_dir), check=False)
        except Exception as exc:
            print(f"[prepare_repo] Warning: {exc}")
    return orig_head, did_stash, should_reset


def _cleanup_repo_state(
    repo_dir: Optional[Path],
    orig_head: Optional[str],
    did_stash: bool,
    should_reset: bool,
) -> None:
    if not repo_dir or not repo_dir.exists() or not _is_git_repo(repo_dir):
        return
    try:
        if should_reset and orig_head:
            run(["git", "reset", "--hard", orig_head], cwd=str(repo_dir), check=False)
    except Exception as exc:
        print(f"[cleanup_repo] reset failed: {exc}")
    if did_stash:
        try:
            run(["git", "stash", "pop", "-q"], cwd=str(repo_dir), check=False)
        except Exception as exc:
            print(f"[cleanup_repo] stash pop failed: {exc}")


def _is_git_repo(path: Path) -> bool:
    if not path:
        return False
    if (path / ".git").exists():
        return True
    try:
        subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(path),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        return True
    except Exception:
        return False


def run(cmd, cwd=None, check=True):
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(cmd)}\n{proc.stdout}")
    return proc


def run_and_stream_stdout(cmd, trace_path: str, cwd=None, echo_stdout: bool = True, echo_stderr: bool = True):
    os.makedirs(os.path.dirname(os.path.abspath(trace_path)), exist_ok=True)
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    stderr_buf: List[str] = []

    def pump_stdout():
        try:
            with open(trace_path, "w", encoding="utf-8") as tf:
                for line in proc.stdout or []:
                    tf.write(line)
                    tf.flush()
                    if echo_stdout:
                        try:
                            sys.stdout.write(line)
                            sys.stdout.flush()
                        except Exception:
                            pass
        except Exception:
            pass

    def pump_stderr():
        try:
            for line in proc.stderr or []:
                stderr_buf.append(line)
                if echo_stderr:
                    try:
                        sys.stderr.write(line)
                        sys.stderr.flush()
                    except Exception:
                        pass
        except Exception:
            pass

    t_out = threading.Thread(target=pump_stdout, daemon=True)
    t_err = threading.Thread(target=pump_stderr, daemon=True)
    t_out.start()
    t_err.start()
    proc.wait()
    t_out.join(timeout=0.2)
    t_err.join(timeout=0.2)
    completed = subprocess.CompletedProcess(cmd, proc.returncode)
    completed.stdout = ""
    completed.stderr = "".join(stderr_buf)
    return completed


JSON_BLOCK_PATTERN = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)
INVALID_ESCAPE_RE = re.compile(r"\\([^\"\\/bfnrtu])")
FILE_EXTENSION_TOKENS = {
    "py",
    "pyi",
    "pyx",
    "pxd",
    "pxi",
    "pyw",
    "pyo",
    "pyc",
    "c",
    "cc",
    "cpp",
    "cxx",
    "h",
    "hh",
    "hpp",
    "hxx",
    "rs",
    "js",
    "jsx",
    "ts",
    "tsx",
    "css",
    "scss",
    "sass",
    "json",
    "yaml",
    "yml",
    "toml",
    "cfg",
    "conf",
    "ini",
    "rst",
    "md",
    "txt",
    "html",
    "htm",
}


def _parse_json_with_codeblock_fallback(raw_text: str) -> dict:
    try:
        return json.loads(raw_text)
    except Exception:
        pass
    for block in reversed(JSON_BLOCK_PATTERN.findall(raw_text or "")):
        try:
            return json.loads(block)
        except Exception:
            continue
    start = raw_text.find("{")
    end = raw_text.rfind("}")
    if start != -1 and end != -1 and end > start:
        snippet = raw_text[start : end + 1]
        try:
            return json.loads(snippet)
        except Exception:
            pass
    raise ValueError("Unable to parse JSON from Codex output.")


def _strip_line_suffix(value: str, allow_colon_digits: bool) -> str:
    val = value.strip()
    while True:
        new_val = re.sub(r"(?:#L?\s*\d+|\s+line\s*\d+)$", "", val, flags=re.IGNORECASE)
        if allow_colon_digits:
            new_val = re.sub(r":\d+$", "", new_val)
        new_val = new_val.rstrip()
        if new_val == val:
            break
        val = new_val
    return val


def _clean_file_path(raw: str) -> str:
    if not raw:
        return ""
    normalized = str(raw).replace("\\", "/").strip()
    normalized = _strip_line_suffix(normalized, allow_colon_digits=True)
    return normalized.split(":", 1)[0]


def _escape_invalid_json_escapes(text: str) -> str:
    if not text or "\\" not in text:
        return text
    return INVALID_ESCAPE_RE.sub(lambda m: "\\\\" + m.group(1), text)


def _looks_like_symbol_segment(segment: str) -> bool:
    if not segment:
        return False
    token = segment.strip()
    if not token:
        return False
    lower = token.lower()
    if lower in FILE_EXTENSION_TOKENS:
        return False
    if lower.endswith(".py") or lower.endswith(".pyi"):
        return False
    if token.startswith("_") or token.endswith("_"):
        return True
    return any(ch.isupper() for ch in token)


def _guess_path_symbol_from_name(name: str, kind: str) -> Tuple[str, str]:
    token = str(name or "").strip()
    if not token:
        return "", ""
    token = token.replace("::", ":")
    if ":" in token:
        file_part, symbol = token.split(":", 1)
        return _clean_file_path(file_part), _canonicalize_symbol(symbol)
    if "/" in token:
        if kind == "file":
            return _clean_file_path(token), ""
        base_path, _, suffix = token.rpartition("/")
        file_part = base_path or token
        symbol_part = suffix
        if not file_part.endswith(".py"):
            file_part = _clean_file_path(file_part) or file_part
            if not file_part.endswith(".py"):
                file_part = f"{file_part}.py"
        file_part = _clean_file_path(file_part)
        symbol = _canonicalize_symbol(symbol_part or token)
        return file_part, symbol
    if "." in token:
        parts = token.split(".")
        if kind == "file":
            parts_for_path = parts
            if len(parts) > 1 and _looks_like_symbol_segment(parts[-1]):
                parts_for_path = parts[:-1]
            path = "/".join(parts_for_path)
            if not path.endswith(".py"):
                path += ".py"
            return path, ""
        if kind == "module" and len(parts) > 1:
            file_part = "/".join(parts[:-1])
            if not file_part.endswith(".py"):
                file_part += ".py"
            symbol = parts[-1]
            return file_part, _canonicalize_symbol(symbol)
        if kind == "module" and parts:
            file_part = parts[0]
            if not file_part.endswith(".py"):
                file_part += ".py"
            symbol = parts[-1]
            return file_part, _canonicalize_symbol(symbol)
        if len(parts) >= 2:
            file_part = "/".join(parts[:-1])
            if not file_part.endswith(".py"):
                file_part += ".py"
            symbol = parts[-1]
            return file_part, _canonicalize_symbol(symbol)
    if kind == "file":
        return token, ""
    return "", _canonicalize_symbol(token)


def _entry_from_name(name: str, kind: str) -> dict:
    entry = {"name": name}
    if kind == "file":
        path, _ = _guess_path_symbol_from_name(name, "file")
        entry["path"] = path or name
        return entry
    path, symbol = _guess_path_symbol_from_name(name, kind)
    if path:
        entry["path"] = path
    if symbol:
        entry["symbol"] = symbol
    return entry


def _canonicalize_symbol(symbol: str) -> str:
    if not symbol:
        return ""
    token = str(symbol).strip()
    token = token.split("->", 1)[0].strip()
    token = token.lstrip(":").strip()
    token = re.sub(r"^\d+\s*:\s*", "", token)
    token = re.sub(r"^(async\s+def|def|class)\s+", "", token)
    match = re.search(r"\(([^)]+)\)", token)
    if match:
        inner = match.group(1).strip()
        if inner:
            token = inner
    token = token.rstrip(":").strip()
    if "(" in token:
        token = token.split("(", 1)[0]
    parts = token.split(".")
    if len(parts) > 2:
        third = parts[2]
        if third.startswith("_") or third.startswith("<"):
            parts = parts[:2]
        token = ".".join(parts)
    token = token.replace(" ", "")
    lowered = token.lower()
    if lowered.endswith(".py"):
        token = token[: -len(".py")]
    elif lowered.endswith(".pyi"):
        token = token[: -len(".pyi")]
    return token


def _split_location(entry: str) -> Tuple[str, str]:
    if ":" in entry:
        file_part, symbol_part = entry.split(":", 1)
    else:
        file_part, symbol_part = entry, ""
    return _clean_file_path(file_part), _canonicalize_symbol(symbol_part)


def _dedupe_preserve_order(values: Iterable[str]) -> List[str]:
    out: List[str] = []
    seen = set()
    for val in values:
        if val and val not in seen:
            seen.add(val)
            out.append(val)
    return out


def _coerce_string_list(values) -> List[str]:
    if not values:
        return []
    out: List[str] = []
    for item in values:
        if isinstance(item, str):
            candidate = item.strip()
        elif isinstance(item, dict):
            candidate = str(item.get("path") or item.get("file") or item.get("name") or "").strip()
        else:
            candidate = str(item or "").strip()
        if candidate:
            out.append(candidate)
    return out


def _normalize_location_list(values, kind: str) -> List[str]:
    cleaned: List[str] = []
    for value in values or []:
        norm = ""
        file_part = ""
        if isinstance(value, dict):
            raw_name = (
                value.get("name")
                or value.get("module")
                or value.get("symbol")
                or value.get("item")
                or value.get("function")
                or ""
            )
            raw_path = value.get("path") or value.get("file") or value.get("location") or ""
            guessed_path = ""
            guessed_symbol = ""
            if not raw_path and raw_name:
                guessed_path, guessed_symbol = _guess_path_symbol_from_name(raw_name, kind)
            item_field = value.get("item") or value.get("target")
            symbol_hint = ""
            if item_field and not raw_path:
                item_text = str(item_field).strip()
                if "(" in item_text and item_text.rstrip().endswith(")"):
                    prefix, _, suffix = item_text.partition("(")
                    raw_path = prefix.strip()
                    symbol_hint = suffix.rstrip(")").strip()
                else:
                    raw_path = item_text
            file_part = _clean_file_path(raw_path or guessed_path)
            if kind == "file":
                norm = file_part
            else:
                symbol = ""
                symbol_candidates = [
                    value.get("symbol"),
                    value.get("component"),
                    value.get("function"),
                    value.get("entity"),
                    value.get("module"),
                    value.get("name"),
                    value.get("item"),
                    symbol_hint,
                    guessed_symbol,
                ]
                for candidate in symbol_candidates:
                    cand = str(candidate or "").strip()
                    if not cand:
                        continue
                    cand = cand.replace("::", ":")
                    if kind != "file" and "." in cand and ":" not in cand and "/" not in cand:
                        guessed_file, guessed_sym = _guess_path_symbol_from_name(cand, kind)
                        if guessed_file and not file_part:
                            file_part = guessed_file
                        if guessed_sym:
                            symbol = guessed_sym
                            break
                    if ":" in cand or "/" in cand:
                        cand_file, cand_symbol = _split_location(cand)
                        if not file_part and cand_file:
                            file_part = _clean_file_path(cand_file)
                        cand_symbol = _canonicalize_symbol(cand_symbol)
                        if cand_symbol:
                            symbol = cand_symbol
                            break
                        continue
                    cand_symbol = _canonicalize_symbol(cand)
                    if cand_symbol:
                        symbol = cand_symbol
                        break
                if not symbol and raw_path:
                    _, symbol = _split_location(raw_path)
                if file_part and symbol:
                    norm = f"{file_part}:{symbol}"
        elif isinstance(value, str):
            token = value.strip()
            if not token:
                continue
            token = token.replace("\\", "/")
            allow_colon_digits = kind == "file"
            token = _strip_line_suffix(token, allow_colon_digits)
            if kind == "file":
                norm = token.split(":", 1)[0]
                if not norm and "." in token and ":" not in token and "/" not in token:
                    guessed_path, _ = _guess_path_symbol_from_name(token, "file")
                    norm = _clean_file_path(guessed_path)
            else:
                if ":" in token:
                    file_part, symbol = token.split(":", 1)
                    file_part = _clean_file_path(file_part)
                    symbol = _canonicalize_symbol(symbol)
                else:
                    file_part, symbol = _guess_path_symbol_from_name(token, kind)
                if file_part and symbol:
                    norm = f"{_clean_file_path(file_part)}:{_canonicalize_symbol(symbol)}"
        else:
            norm_value = str(value or "").strip()
            if not norm_value:
                continue
            if kind == "file":
                norm = _clean_file_path(norm_value)
            else:
                if ":" in norm_value:
                    f_part, sym_part = norm_value.split(":", 1)
                    f_part = _clean_file_path(f_part)
                    sym_part = _canonicalize_symbol(sym_part)
                    if f_part and sym_part:
                        norm = f"{f_part}:{sym_part}"
        if norm:
            cleaned.append(norm)
    return _dedupe_preserve_order(cleaned)


def _derive_from_functions(functions: List[str]) -> Tuple[List[str], List[str]]:
    files: List[str] = []
    modules: List[str] = []
    for func in functions:
        if not func:
            continue
        if ":" in func:
            file_path, symbol = func.split(":", 1)
        else:
            file_path, symbol = func, ""
        if file_path and file_path not in files:
            files.append(file_path)
        if symbol:
            module_loc = f"{file_path}:{symbol}"
            if module_loc not in modules:
                modules.append(module_loc)
    return files, modules


def _extract_module_entity_info(candidates: List[dict]):
    modules: List[str] = []
    entities: List[str] = []
    docs: List[str] = []
    def _split_symbol(path_value: str) -> tuple[str, Optional[str]]:
        if not path_value or ":" not in path_value:
            return path_value, None
        file_part, suffix = path_value.split(":", 1)
        suffix = suffix.strip()
        if not suffix:
            return file_part, None
        stripped = suffix.replace(".", "").replace("-", "").replace("L", "")
        if stripped.isdigit():
            return file_part, None
        return file_part, suffix

    for cand in candidates or []:
        if not isinstance(cand, dict):
            continue
        path = (
            cand.get("path")
            or cand.get("file")
            or cand.get("name")
            or cand.get("item")
            or cand.get("target")
        )
        component = cand.get("component")
        component_symbol = None
        if isinstance(component, str):
            comp_main, _, comp_desc = component.partition("::")
            comp_main = comp_main.strip()
            comp_desc = comp_desc.strip()
            if comp_main:
                path = path or comp_main
            if comp_desc:
                component_symbol = comp_desc
        location = cand.get("location")
        if isinstance(location, str):
            loc_token = location.strip().split()[0]
            if loc_token:
                path = path or loc_token
        target_field = cand.get("target")
        target_symbol = None
        if isinstance(target_field, str) and "::" in target_field:
            target_path, _, target_sym = target_field.partition("::")
            if target_path.strip():
                path = target_path.strip()
            target_symbol = target_sym.strip()
        item_field = cand.get("item")
        item_symbol = None
        if isinstance(item_field, str):
            item_text = item_field.strip()
            if "(" in item_text and item_text.rstrip().endswith(")"):
                prefix, _, suffix = item_text.partition("(")
                if prefix.strip():
                    path = prefix.strip()
                item_symbol = suffix.rstrip(")").strip()
            elif item_text:
                path = path or item_text
        base_path, derived_symbol = _split_symbol(path) if isinstance(path, str) else (path, None)
        reason = cand.get("reason") or cand.get("notes")
        # Nested module/function structures coming from Codex outputs.
        nested_modules = cand.get("modules") or []
        if isinstance(nested_modules, dict):
            nested_modules = [nested_modules]
        for mod in nested_modules:
            if not isinstance(mod, dict):
                continue
            mod_path = mod.get("path") or base_path or path
            if isinstance(mod_path, str):
                mod_path = mod_path or path
            mod_name = mod.get("name") or mod.get("module")
            if mod_name and mod_path:
                modules.append(f"{_clean_file_path(str(mod_path))}:{_canonicalize_symbol(str(mod_name))}")
            nested_funcs = mod.get("functions") or []
            if isinstance(nested_funcs, dict):
                nested_funcs = [nested_funcs]
            for fn in nested_funcs:
                if not isinstance(fn, dict):
                    continue
                fn_path = fn.get("path") or mod_path or base_path or path
                fn_name = fn.get("name") or fn.get("function")
                if fn_name and fn_path:
                    entities.append(f"{_clean_file_path(str(fn_path))}:{_canonicalize_symbol(str(fn_name))}")
        symbols = (
            cand.get("symbols")
            or cand.get("functions")
            or cand.get("entities")
            or cand.get("symbol")
            or cand.get("function")
            or cand.get("entity")
            or cand.get("object")
            or cand.get("objects")
            or cand.get("name")
            or cand.get("item")
            or []
        )
        if isinstance(symbols, str):
            symbols = [symbols]
        if component_symbol:
            symbols.append(component_symbol)
        if item_symbol:
            if not isinstance(symbols, list):
                symbols = [symbols] if symbols else []
            symbols.append(item_symbol)
        if target_symbol:
            if not isinstance(symbols, list):
                symbols = [symbols] if symbols else []
            symbols.append(target_symbol)
        if not symbols and derived_symbol:
            symbols = [derived_symbol]
        if reason and path:
            docs.append(f"{path}: {reason}")
        for sym in symbols:
            sym_text = str(sym).strip()
            if not sym_text:
                continue
            sym_path_hint = None
            if "::" in sym_text:
                _, _, sym_text = sym_text.partition("::")
            if ":" in sym_text:
                possible_path, _, remainder = sym_text.partition(":")
                candidate_path = possible_path.strip()
                if candidate_path:
                    sym_path_hint = candidate_path
                sym_text = remainder
            guess_path = None
            if "/" in sym_text or "." in sym_text:
                guess_path, guess_symbol = _guess_path_symbol_from_name(sym_text, "module")
                if guess_symbol:
                    sym_text = guess_symbol
                if guess_path:
                    sym_path_hint = sym_path_hint or guess_path
            sym_str = _canonicalize_symbol(sym_text)
            if not sym_str:
                continue
            base_path_str = str(base_path or path or "")
            symbol_path_raw = sym_path_hint or ""
            if symbol_path_raw and "/" not in str(symbol_path_raw) and base_path_str:
                symbol_path_raw = base_path_str
            if not symbol_path_raw:
                symbol_path_raw = base_path_str
            symbol_path = _clean_file_path(symbol_path_raw)
            if symbol_path and sym_str == symbol_path:
                continue
            prefix = f"{symbol_path}:{sym_str}" if symbol_path else sym_str
            modules.append(prefix)
            entities.append(prefix)
    return modules, entities, docs


def normalize_localize_output(data: dict) -> dict:
    result = dict(data)
    candidates: List = []
    item_files: List[str] = []
    item_modules: List[str] = []
    item_entities: List[str] = []
    if isinstance(data.get("items"), dict):
        iterable_items = [data["items"]]
    else:
        iterable_items = data.get("items") or []
    for item in iterable_items:
        if not isinstance(item, dict):
            continue
        raw_name = (
            item.get("name")
            or item.get("module")
            or item.get("function")
            or item.get("entity")
            or ""
        )
        raw_path = item.get("path") or item.get("file") or item.get("location") or ""
        guessed_path = ""
        if not raw_path and raw_name:
            guessed_path, _ = _guess_path_symbol_from_name(raw_name, "file")
        cleaned_path = _clean_file_path(raw_path or guessed_path)
        if cleaned_path:
            item_files.append(cleaned_path)
        func_name = item.get("function") or item.get("entity")
        if not func_name and str(item.get("type")).lower() == "function":
            func_name = raw_name
        if func_name and cleaned_path:
            func_symbol = _canonicalize_symbol(func_name)
            if func_symbol:
                item_entities.append(f"{cleaned_path}:{func_symbol}")
        module_name = item.get("module") or item.get("entity")
        if not module_name and str(item.get("type")).lower() == "module":
            module_name = raw_name
        if module_name and cleaned_path:
            module_symbol = _canonicalize_symbol(str(module_name))
            if module_symbol:
                item_modules.append(f"{cleaned_path}:{module_symbol}")
    candidate_keys = [
        "suspected_files",
        "candidates",
        "found",
        "findings",
        "entries",
        "found_files_modules_functions",
        "found_modules_functions",
        "found_files",
        "found_modules",
        "found_entities",
        "files",
        "modules",
        "functions",
    ]
    for key in candidate_keys:
        value = data.get(key)
        if not value:
            continue
        if isinstance(value, dict):
            value = [value]
        candidates.extend(value)
    found_files = _normalize_location_list(data.get("found_files"), kind="file")
    if not found_files:
        found_files = _normalize_location_list(candidates, kind="file")
    if not found_files:
        found_files = _normalize_location_list(data.get("files"), kind="file")
    found_functions = _normalize_location_list(data.get("found_functions"), kind="entity")
    found_entities = _normalize_location_list(data.get("found_entities"), kind="entity")
    if not found_entities:
        found_entities = found_functions
    found_modules = _normalize_location_list(data.get("found_modules"), kind="module")
    if not found_modules:
        found_modules = _normalize_location_list(data.get("modules"), kind="module")
    if not found_entities:
        found_entities = _normalize_location_list(data.get("functions"), kind="entity")
    raw_notes = data.get("raw_output_loc")
    if isinstance(raw_notes, str):
        raw_output = [raw_notes]
    elif isinstance(raw_notes, list):
        raw_output = [str(item).strip() for item in raw_notes if str(item).strip()]
    else:
        raw_output = []
    # Try to parse embedded JSON notes (some models echo an entire JSON payload inside raw_output_loc)
    def _extract_from_blob(blob: str) -> dict:
        sections = {}
        section_map = {
            "found_files": "file",
            "files": "file",
            "found_modules": "module",
            "modules": "module",
            "found_functions": "entity",
            "functions": "entity",
        }
        for section, kind in section_map.items():
            match = re.search(rf'"{section}"\s*:\s*\[(.*?)\]', blob, re.DOTALL)
            if not match:
                continue
            items = re.findall(
                r'"(?:name|path|component|location|module|symbol|function|item)"\s*:\s*"([^"]+)"',
                match.group(1),
            )
            if not items:
                continue
            key = (
                "found_files"
                if kind == "file"
                else "found_modules"
                if kind == "module"
                else "found_entities"
            )
            sections[key] = [_entry_from_name(item, kind if kind in ("file", "module") else "entity") for item in items]
        findings_match = re.search(r'"findings"\s*:\s*\[(.*?)\]', blob, re.DOTALL)
        if findings_match:
            entries = re.findall(r'\{(.*?)\}', findings_match.group(1), re.DOTALL)
            finding_items = []
            file_items = sections.get("found_files", [])
            module_items = sections.get("found_modules", [])
            for entry in entries:
                comp = re.search(r'"component"\s*:\s*"([^"]+)"', entry)
                reason = re.search(r'"reason"\s*:\s*"([^"]+)"', entry)
                if not comp:
                    continue
                component_value = comp.group(1)
                finding = {"component": component_value}
                if reason:
                    finding["reason"] = reason.group(1)
                finding_items.append(finding)
                file_part = component_value.split("::", 1)[0]
                if file_part:
                    file_items.append(_entry_from_name(file_part, "file"))
                    module_items.append(_entry_from_name(component_value, "module"))
            if finding_items:
                sections["findings"] = finding_items
                if file_items:
                    sections["found_files"] = file_items
                if module_items:
                    sections["found_modules"] = module_items
        return sections

    parsed_from_notes = []
    for note in raw_output:
        note_str = note.strip()
        if not note_str.startswith("{") or not note_str.endswith("}"):
            continue
        note_str = re.sub(
            r"\\x([0-9a-fA-F]{2})",
            lambda m: f"\\u00{m.group(1)}",
            note_str,
        )
        try:
            parsed = json.loads(note_str)
        except Exception:
            sanitized = _escape_invalid_json_escapes(note_str)
            try:
                parsed = json.loads(sanitized)
            except Exception:
                try:
                    parsed = ast.literal_eval(note_str)
                except Exception:
                    pseudo = _extract_from_blob(note_str)
                    if pseudo:
                        parsed = pseudo
                    else:
                        continue
        if not isinstance(parsed, dict):
            continue
        parsed_from_notes.append(parsed)

    for payload in parsed_from_notes:
        for key in candidate_keys:
            value = payload.get(key)
            if not value:
                continue
            if isinstance(value, dict):
                value = [value]
            candidates.extend(value)
        payload_files = _normalize_location_list(payload.get("found_files"), kind="file")
        if payload_files:
            found_files = payload_files
        payload_modules = _normalize_location_list(payload.get("found_modules"), kind="module")
        if payload_modules:
            found_modules = payload_modules
        payload_entities = _normalize_location_list(payload.get("found_entities"), kind="entity")
        if payload_entities:
            found_entities = payload_entities
        payload_entities_alt = _normalize_location_list(payload.get("functions"), kind="entity")
        if payload_entities_alt:
            found_entities = payload_entities_alt

    modules_from_cand, entities_from_cand, docs_from_cand = _extract_module_entity_info(
        candidates if isinstance(candidates, list) else []
    )
    if docs_from_cand:
        raw_output.extend(doc for doc in docs_from_cand if doc)
    modules_from_cand_norm = _normalize_location_list(modules_from_cand, kind="module")
    if modules_from_cand_norm:
        if found_modules:
            found_modules = _dedupe_preserve_order(found_modules + modules_from_cand_norm)
        else:
            found_modules = modules_from_cand_norm
    entities_from_cand_norm = _normalize_location_list(entities_from_cand, kind="entity")
    if entities_from_cand_norm:
        if found_entities:
            found_entities = _dedupe_preserve_order(found_entities + entities_from_cand_norm)
        else:
            found_entities = entities_from_cand_norm
    if found_entities:
        derived_files, derived_modules = _derive_from_functions(found_entities)
        if derived_files:
            if found_files:
                found_files = _dedupe_preserve_order(found_files + derived_files)
            else:
                found_files = derived_files
        if derived_modules:
            if found_modules:
                found_modules = _dedupe_preserve_order(found_modules + derived_modules)
            else:
                found_modules = derived_modules
    for payload in parsed_from_notes:
        for key in candidate_keys:
            value = payload.get(key)
            if not value:
                continue
            if isinstance(value, dict):
                value = [value]
            candidates.extend(value)
        payload_files = _normalize_location_list(payload.get("found_files"), kind="file")
        if payload_files:
            found_files = payload_files
        payload_modules = _normalize_location_list(payload.get("found_modules"), kind="module")
        if payload_modules:
            found_modules = payload_modules
        payload_entities = _normalize_location_list(payload.get("found_entities"), kind="entity")
        if payload_entities:
            found_entities = payload_entities
        payload_entities_alt = _normalize_location_list(payload.get("functions"), kind="entity")
        if payload_entities_alt:
            found_entities = payload_entities_alt
        raw_output_loc_val = payload.get("raw_output_loc")
        if isinstance(raw_output_loc_val, list):
            raw_output.extend(str(item).strip() for item in raw_output_loc_val if str(item).strip())
        elif isinstance(raw_output_loc_val, str):
            raw_output.append(raw_output_loc_val)
    if not found_files:
        found_files = _normalize_location_list(item_files, kind="file")
    if not found_modules:
        found_modules = _normalize_location_list(item_modules, kind="module")
    if not found_entities:
        found_entities = _normalize_location_list(item_entities, kind="entity")

    result["found_files"] = found_files
    result["found_modules"] = found_modules
    result["found_entities"] = found_entities
    result["raw_output_loc"] = raw_output
    return result


def postprocess_structured_output(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(path)
    raw_text = path.read_text(encoding="utf-8")
    parsed = _parse_json_with_codeblock_fallback(raw_text)
    normalized = normalize_localize_output(parsed)
    path.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    return normalized


def run_codex_task(
    instance: dict,
    repo_dir: Optional[Path],
    prompt: str,
    *,
    annotation_mode: bool,
    save_trace: bool,
    dataset_key: str,
    structured_override: Optional[str] = None,
    trace_override: Optional[str] = None,
    pred_override: Optional[str] = None,
    structured_base_dir: Optional[Path] = None,
    trace_base_dir: Optional[Path] = None,
    predictions_base_dir: Optional[Path] = None,
    preserve_uncommitted: bool = False,
) -> dict:
    if shutil.which("codex") is None:
        raise RuntimeError("codex CLI not found. Please install/authenticate it first.")
    repo_dir = Path(repo_dir) if repo_dir else None
    structured_path = build_structured_output_path(
        instance["instance_id"],
        annotation_mode,
        dataset_key,
        override=structured_override,
        base_dir=structured_base_dir,
    )
    trace_path: Optional[Path] = None
    if save_trace:
        trace_path = build_trace_path(
            instance["instance_id"],
            annotation_mode,
            dataset_key,
            override=trace_override,
            base_dir=trace_base_dir,
        )
    cmd = [
        "codex",
        "exec",
        prompt,
        "-o",
        str(structured_path),
        "--json",
        "--sandbox",
        "workspace-write",
    ]
    repo_cwd = str(repo_dir) if repo_dir else None
    orig_head, did_stash, should_reset = _prepare_repo_state(
        repo_dir,
        stash_if_dirty=not preserve_uncommitted,
    )
    try:
        if save_trace and trace_path:
            proc = run_and_stream_stdout(
                cmd,
                trace_path=str(trace_path),
                cwd=repo_cwd,
                echo_stdout=False,
                echo_stderr=False,
            )
        else:
            proc = subprocess.run(
                cmd,
                cwd=repo_cwd,
                capture_output=True,
                text=True,
            )
        if proc.returncode != 0:
            stderr_text = getattr(proc, "stderr", "") or ""
            stdout_text = getattr(proc, "stdout", "") or ""
            raise RuntimeError(f"codex exec failed ({proc.returncode}):\n{stdout_text}\n{stderr_text}")
        raw_text = structured_path.read_text(encoding="utf-8")
        try:
            parsed = _parse_json_with_codeblock_fallback(raw_text)
        except Exception:
            parsed = {"raw_output_loc": [raw_text.strip()]}
        normalized = normalize_localize_output(parsed)
        structured_path.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        _cleanup_repo_state(repo_dir, orig_head, did_stash, should_reset)
    pred_path = write_prediction_record(
        instance["instance_id"],
        normalized,
        annotation_mode=annotation_mode,
        dataset_key=dataset_key,
        override=pred_override,
        predictions_base_dir=predictions_base_dir,
    )
    return {
        "structured_path": structured_path,
        "trace_path": trace_path,
        "pred_path": pred_path,
        "data": normalized,
    }


def format_ground_truth(instance_id: str, gt_lookup: Dict[str, dict]) -> str:
    gt = gt_lookup.get(instance_id)
    if not gt:
        return "No ground-truth metadata available."
    files = gt.get("gt_files") or []
    funcs = gt.get("gt_functions") or []
    return "\n".join(
        [
            f"Ground-truth files   : {', '.join(files) if files else 'N/A'}",
            f"Ground-truth functions: {', '.join(funcs) if funcs else 'N/A'}",
        ]
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run Codex localization for SWE-bench Lite, Verified, or LocBench.")
    parser.add_argument(
        "--dataset",
        choices=["swe-bench-lite", "swe-bench-verified", "loc-bench"],
        default="swe-bench-lite",
    )
    parser.add_argument("--split", default="test", help="Dataset split to load (only used for SWE-bench Lite).")
    parser.add_argument("--index", type=int, default=0, help="Index of the instance within the split.")
    parser.add_argument("--instance-id", help="Optional explicit instance_id to run.")
    parser.add_argument("--prompt-mode", choices=["locbench", "swebenchlite"], default="locbench")
    parser.add_argument("--task-mode", choices=["localize"], default="localize")
    parser.add_argument("--print-prompt", action="store_true", help="Print the constructed prompt before execution.")
    parser.add_argument("--show-gt", action="store_true", help="Print ground-truth files/functions if available.")
    parser.add_argument("--postprocess-only", help="Path to a structured Codex JSON to normalize/overwrite.")
    parser.add_argument(
        "--trace-to-output",
        help="Parse an existing Codex trace JSONL and regenerate structured/prediction outputs without rerunning Codex.",
    )
    parser.add_argument(
        "--structured-out",
        help="Override structured JSON output path (used with --trace-to-output or direct runs).",
    )
    parser.add_argument(
        "--trace-out",
        help="Override trace JSONL path when saving traces.",
    )
    parser.add_argument(
        "--pred-out",
        help="Override predictions JSONL path (used with --trace-to-output or direct runs).",
    )
    parser.add_argument("--annotation-mode", dest="annotation_mode", action="store_true")
    parser.add_argument("--no-annotation-mode", dest="annotation_mode", action="store_false")
    parser.add_argument("--save-trace", dest="save_trace", action="store_true")
    parser.add_argument("--no-save-trace", dest="save_trace", action="store_false")
    parser.add_argument("--prefer-local-annotation", dest="prefer_local_annotation", action="store_true")
    parser.add_argument("--no-prefer-local-annotation", dest="prefer_local_annotation", action="store_false")
    parser.add_argument(
        "--annotation-root",
        choices=["legacy", "easy", "full", "auto"],
        default="legacy",
        help="Which annotated repo root to prioritize when --prefer-local-annotation is enabled (legacy/annotated_repos, easy/annotated_easy, full/annotated_full_repos, or auto to try multiple).",
    )
    parser.add_argument(
        "--outputs-root",
        help="Override base directory (per dataset) for structured outputs (defaults to outputs*/<dataset>).",
    )
    parser.add_argument(
        "--trace-root",
        help="Override base directory for trace files (defaults to outputs root if not provided).",
    )
    parser.add_argument(
        "--predictions-root",
        help="Override base directory for predictions JSONL files (defaults to predictions*/<dataset>).",
    )
    parser.add_argument(
        "--callgraph-mcp",
        action="store_true",
        help="Add callgraph MCP usage instructions to the prompt.",
    )
    parser.add_argument(
        "--callgraph-json-root",
        help="Directory containing <instance_id>.json callgraph files (passed to the prompt hint).",
    )
    parser.add_argument("--checkout-if-missing", dest="checkout_if_missing", action="store_true")
    parser.add_argument("--no-checkout-if-missing", dest="checkout_if_missing", action="store_false")
    parser.set_defaults(
        annotation_mode=True,
        save_trace=True,
        prefer_local_annotation=True,
        checkout_if_missing=True,
        annotation_root="legacy",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    outputs_base = Path(args.outputs_root).resolve() if args.outputs_root else None
    trace_base = Path(args.trace_root).resolve() if args.trace_root else outputs_base
    predictions_base = Path(args.predictions_root).resolve() if args.predictions_root else None
    if args.postprocess_only:
        normalized = postprocess_structured_output(Path(args.postprocess_only))
        print(f"Rewrote structured output with normalized localization fields at {args.postprocess_only}")
        print(json.dumps(normalized, ensure_ascii=False, indent=2))
        return
    if args.trace_to_output:
        if not args.instance_id:
            raise ValueError("--instance-id is required when using --trace-to-output")
        dataset_key = DATASET_ALIASES.get(args.dataset, args.dataset)
        artifacts = regenerate_outputs_from_trace(
            Path(args.trace_to_output),
            args.instance_id,
            annotation_mode=args.annotation_mode,
            dataset_key=dataset_key,
            structured_override=args.structured_out,
            pred_override=args.pred_out,
            structured_base_dir=outputs_base,
            predictions_base_dir=predictions_base,
        )
        print(f"Structured output -> {artifacts['structured_path']}")
        if artifacts.get("pred_path"):
            print(f"Predictions -> {artifacts['pred_path']}")
        print(json.dumps(artifacts["data"], ensure_ascii=False, indent=2))
        return
    dataset_key = DATASET_ALIASES.get(args.dataset, args.dataset)
    instances = load_instances(dataset_key, args.split)
    target_instance = select_instance(instances, args.index, args.instance_id)
    prompt = build_prompt_for_mode(target_instance, args.prompt_mode)
    if args.callgraph_mcp:
        prompt = append_callgraph_hint(
            prompt,
            target_instance["instance_id"],
            args.callgraph_json_root,
        )
        
    repo_dir, repo_kind = resolve_repo_location(
        target_instance,
        dataset_key,
        prefer_local_annotation=args.prefer_local_annotation,
        checkout_if_missing=args.checkout_if_missing,
        annotation_root_preference=args.annotation_root,
    )
    print(f"Instance: {target_instance['instance_id']} | Repo: {repo_dir} ({repo_kind})")
    if args.print_prompt:
        print("\n=== Prompt ===")
        print(prompt)
        print("=== End Prompt ===\n")
    if args.show_gt:
        gt_lookup = load_ground_truth_lookup(dataset_key)
        print(format_ground_truth(target_instance["instance_id"], gt_lookup))
    artifacts = run_codex_task(
        target_instance,
        repo_dir,
        prompt,
        annotation_mode=args.annotation_mode,
        save_trace=args.save_trace,
        dataset_key=dataset_key,
        structured_override=args.structured_out,
        trace_override=args.trace_out,
        pred_override=args.pred_out,
        structured_base_dir=outputs_base,
        trace_base_dir=trace_base,
        predictions_base_dir=predictions_base,
        preserve_uncommitted=(repo_kind == "annotated"),
    )
    print(f"Structured output -> {artifacts['structured_path']}")
    if artifacts.get("trace_path"):
        print(f"Trace -> {artifacts['trace_path']}")
    if artifacts.get("pred_path"):
        print(f"Predictions -> {artifacts['pred_path']}")
    print(json.dumps(artifacts["data"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
