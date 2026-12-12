#!/usr/bin/env python3
import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, Optional, List, Tuple
import re
import unicodedata
import threading

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_HF_CACHE = ROOT / "workspace" / "shared" / "datasets" / "hf_datasets"
DEFAULT_MANIFEST = ROOT / "dataset" / "annotated_repo_pairs.json"
MODEL_NAME = "codex-cli"

DATASET_CONFIGS = {
    "loc_bench": {
        "hf_dataset": "czlll/Loc-Bench_V1",
        "manifest_key": "loc_bench",
        "annotation_root": ROOT / "workspace" / "loc_bench" / "annotated_repos",
        "task": "localize",
        "default_mode": "plan",
        "output_subdir": "locbench",
    },
    "swe_bench_lite": {
        "hf_dataset": "czlll/SWE-bench_Lite",
        "manifest_key": "swe_bench_lite",
        "annotation_root": ROOT / "workspace" / "swe_bench_lite" / "annotated_repos",
        "task": "patch",
        "default_mode": "patch",
        "output_subdir": "swebenchlite",
    },
}


def _dataset_output_subdir(dataset_name: str) -> str:
    config = DATASET_CONFIGS.get(dataset_name)
    if config and config.get("output_subdir"):
        return config["output_subdir"]
    return dataset_name.replace("-", "_")


def _outputs_root(annotation_flag: bool, dataset_name: str) -> str:
    base = "outputs_annotation" if annotation_flag else "outputs"
    return os.path.join(base, _dataset_output_subdir(dataset_name))


def _predictions_root(annotation_flag: bool, dataset_name: str) -> str:
    base = "predictions_annotations" if annotation_flag else "predictions"
    return os.path.join(base, _dataset_output_subdir(dataset_name))


def parse_index_range(spec: str) -> List[int]:
    """Expand `N` or `start..end` range specifiers into an explicit list of indices."""
    if ".." not in spec:
        try:
            value = int(spec)
        except ValueError:
            raise argparse.ArgumentTypeError(f"Invalid index range '{spec}'")
        return [value]
    start_str, end_str = spec.split("..", 1)
    try:
        start = int(start_str)
        end = int(end_str)
    except ValueError:
        raise argparse.ArgumentTypeError(f"Invalid index range '{spec}'")
    if end < start:
        raise argparse.ArgumentTypeError(f"Range '{spec}' must have end >= start")
    return list(range(start, end + 1))


def run_batch_targets(targets: List[Tuple[str, str]], args, config) -> None:
    """Run run_single_target concurrently for every requested index/instance."""
    filtered: List[Tuple[str, str]] = []

    if not args.overwrite and args.output is None:
        for kind, value in targets:
            if kind != "index":
                filtered.append((kind, value))
                continue
            row = load_hf_instance(
                config["hf_dataset"],
                args.split,
                int(value),
                None,
                args.max_chars,
            )
            base_outputs_dir = _outputs_root(getattr(args, "annotation", False), args.dataset)
            default_out = os.path.join(base_outputs_dir, "structured", f"codex_{row['instance_id'].replace('/', '__')}.json")
            if os.path.exists(default_out):
                print(f"[skip] index {value} already has {default_out}; use --overwrite to rerun.")
                continue
            filtered.append((kind, value))
    else:
        filtered = list(targets)

    if not filtered:
        print("[batch] Nothing to run (all instances skipped).")
        return

    worker_count = max(1, min(args.num_workers or 1, len(filtered)))

    def launch(spec: tuple[str, str]) -> None:
        kind, value = spec
        index = int(value) if kind == "index" else None
        instance = value if kind != "index" else None
        label = "index" if index is not None else "instance_id"
        print(f"[batch] Launching run_codex for {label}={value}")
        run_single_target(args, config, index=index, instance_id=instance)

    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        list(executor.map(launch, filtered))


def run_single_target(args, config, *, index: Optional[int], instance_id: Optional[str]) -> None:
    """Execute the main Codex pipeline for exactly one benchmark target."""
    row = load_hf_instance(
        config["hf_dataset"],
        args.split,
        index,
        instance_id,
        args.max_chars,
    )
    
    print(row)

    effective_mode = args.mode or config.get("default_mode", "patch")
    task_type = config.get("task", "patch")

    base_outputs_dir = _outputs_root(getattr(args, "annotation", False), args.dataset)
    default_out = os.path.join(base_outputs_dir, "structured", f"codex_{row['instance_id'].replace('/', '__')}.json")
    out_path = args.output or default_out
    if not os.path.isabs(out_path):
        out_path = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    if not args.overwrite and os.path.exists(out_path):
        print(f"[skip] Structured output already exists at {out_path}; use --overwrite to rerun.")
        return

    annotation_roots: List[str] = []
    env_root = os.getenv("ANNOTATION_WORKTREES_ROOT")
    if env_root:
        annotation_roots.append(os.path.abspath(env_root))
    dataset_anno_root = config.get("annotation_root")
    if dataset_anno_root:
        annotation_roots.append(os.path.abspath(str(dataset_anno_root)))
    annotation_roots.append(os.path.abspath("annotation_worktrees"))

    manifest_index = load_manifest_index(args.manifest)
    manifest_dataset = config.get("manifest_key")
    manifest_entry = None
    if manifest_index:
        manifest_entry = manifest_index.get(manifest_dataset, {}).get(row["instance_id"])

    repo_cwd = None
    repo_dir = None
    manifest_repo_kind = None
    if args.repo_cwd:
        repo_dir = os.path.abspath(args.repo_cwd)
        repo_cwd = repo_dir
    else:
        if manifest_entry:
            annotated_path = manifest_entry.get("annotated_path")
            original_path = manifest_entry.get("original_path")
            candidates = []
            if annotated_path:
                candidates.append(("annotated", annotated_path))
            if original_path:
                candidates.append(("original", original_path))
            for kind, candidate in candidates:
                if not candidate:
                    continue
                abs_path = os.path.abspath(candidate)
                if os.path.isdir(abs_path):
                    repo_dir = abs_path
                    manifest_repo_kind = kind
                    print(f"Using {kind} repo from manifest: {repo_dir}")
                    if args.run_in_repo:
                        repo_cwd = repo_dir
                    break
        if repo_dir is None and getattr(args, "annotation", False):
            for root in annotation_roots:
                anno_dir = os.path.abspath(os.path.join(root, row["instance_id"]))
                if os.path.isdir(anno_dir) and os.listdir(anno_dir):
                    print(f"Using annotated repo at {anno_dir} (annotation mode)")
                    repo_dir = anno_dir
                    if args.run_in_repo:
                        repo_cwd = anno_dir
                    break
        if repo_dir is None and args.checkout:
            repo_dir = os.path.join(args.repo_root, row["instance_id"])
            print(f"Checking out repo {row['repo']} at {row['base_commit']} -> {repo_dir}")
            ensure_repo_checked_out(row["repo"], row["base_commit"], repo_dir, protocol=args.protocol, submodules=args.submodules)
            if args.run_in_repo:
                repo_cwd = repo_dir

    repo_abs = os.path.abspath(repo_cwd) if repo_cwd else None
    annotation_match = False
    if repo_abs:
        annotation_match = any(
            repo_abs == root or repo_abs.startswith(root + os.sep)
            for root in annotation_roots
        )
        if manifest_repo_kind == "annotated":
            annotation_match = True
    is_annotation_repo = bool(getattr(args, "annotation", False) and repo_abs and annotation_match)

    if task_type == "localize":
        prompt = build_localize_prompt(row)
    else:
        prompt = build_patch_prompt(row)

    # Ensure codex CLI exists
    if not shutil.which("codex"):
        raise SystemExit("Codex CLI not found. Please install and authenticate 'codex'.")

    # If running inside a repo, prepare a clean baseline commit so we can capture a patch
    orig_head = None
    baseline_commit = None
    did_stash = False
    if repo_cwd:
        try:
            # Record original HEAD and stash any pre-existing worktree changes (including untracked)
            orig_head = run(["git", "rev-parse", "HEAD"], cwd=repo_cwd).stdout.strip()
            status_pre = run(["git", "status", "--porcelain"], cwd=repo_cwd).stdout.strip()
            if status_pre:
                run(["git", "stash", "push", "-u", "-m", "pre-codex-stash"], cwd=repo_cwd, check=False)
                did_stash = True
            # Ensure local identity for commits
            run(["git", "config", "user.email", "codex@example.com"], cwd=repo_cwd, check=False)
            run(["git", "config", "user.name", "codex"], cwd=repo_cwd, check=False)
            if effective_mode == "patch":
                # Create an empty baseline commit to anchor the diff
                run(["git", "commit", "--allow-empty", "-m", "codex: baseline before changes"], cwd=repo_cwd, check=False)
                baseline_commit = run(["git", "rev-parse", "HEAD"], cwd=repo_cwd).stdout.strip()
        except Exception:
            # Non-fatal; we'll still attempt to run and best-effort patch capture later
            pass

    # Step (annotation mode): apply structured annotations to aid navigation (only in annotation_worktrees)
    if repo_cwd and is_annotation_repo:
        try:
            ann_root = os.getenv("ANNOTATION_ROOT", "annotation")
            base_name = row["instance_id"]
            cand = [
                os.path.abspath(os.path.join(ann_root, base_name, "llm_comments.jsonl")),
                os.path.abspath(os.path.join(ann_root, base_name, "relations_scalpel.jsonl")),
            ]
            inputs = [p for p in cand if os.path.exists(p)]
            if inputs:
                cmd_apply = [sys.executable, str(ROOT / "scripts" / "apply_annotation_plans.py"), "--dest", repo_cwd, "--inputs", *inputs]
                print("Applying structured annotations:", " ".join(cmd_apply))
                print(run(cmd_apply).stdout.strip())
            else:
                print("[Annotation] No plan files found under 'annotation/<id>/', skip applying.")
        except Exception as exc:
            raise RuntimeError(f"Failed to apply structured annotations: {exc}") from exc

    print("Running Codex .....")

    # Full mode follows (schema, output, post-processing, predictions, optional apply-check/eval)
    cmd = [
        "codex", "exec", prompt,
        "-o", out_path, "--json",
        "--sandbox", "workspace-write",
    ]

    print(f"Running: {' '.join(cmd[:-3])} ... -> {out_path}")
    # Determine trace path if saving
    trace_default_dir = os.path.join(base_outputs_dir, "trace")
    trace_path = args.trace_out or os.path.abspath(os.path.join(trace_default_dir, f"trace_{row['instance_id'].replace('/', '__')}.jsonl"))

    if args.save_trace:
        # Stream JSONL events to file (no console echo)
        proc = run_and_stream_stdout(
            cmd,
            trace_path=trace_path,
            cwd=repo_cwd,
            echo_stdout=False,
            echo_stderr=False,
        )
        print("Trace JSONL written to:", trace_path)
        if proc.returncode != 0:
            # Include stderr for debugging
            if proc.stderr:
                print(proc.stderr)
            raise SystemExit(f"codex exec failed with exit code {proc.returncode}")
    else:
        # No trace requested; run normally and surface errors
        proc = run(cmd, check=False, cwd=repo_cwd)
        if proc.returncode != 0:
            print(proc.stdout)
            raise SystemExit(f"codex exec failed with exit code {proc.returncode}")

    # Validate and post-process JSON output, then derive a patch from in-repo edits
    try:
        raw_json_text = Path(out_path).read_text(encoding="utf-8")
    except Exception as e:
        print(f"Warning: failed to read Codex output {out_path}: {e}")
        raw_json_text = ""
        data = {"instance_id": row["instance_id"]}
    else:
        try:
            data = _parse_json_with_codeblock_fallback(raw_json_text)
        except Exception as e:
            print(f"Warning: could not parse Codex output JSON: {e}")
            data = {"instance_id": row["instance_id"]}

    if task_type == "localize":
        data = normalize_localize_output(data)

    try:
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        print(f"Warning: failed to rewrite structured output {out_path}: {exc}")

    pred_path = None
    if effective_mode == "patch":
        base_preds_dir = _predictions_root(getattr(args, "annotation", False), args.dataset)
        pred_path = args.predictions_out or os.path.abspath(os.path.join(base_preds_dir, f"codex-{row['instance_id'].replace('/', '__')}.jsonl"))
        os.makedirs(os.path.dirname(pred_path), exist_ok=True)
    data.setdefault("instance_id", row["instance_id"])

    # Build patch from edits: commit changes against baseline, diff, and (optionally) validate via git apply --check
    patch_text = ""
    if repo_cwd and baseline_commit and effective_mode == "patch":
        # Stage and commit any changes made by Codex
        run(["git", "add", "-A"], cwd=repo_cwd, check=False)
        commit_res = run(["git", "commit", "-m", "codex: changes"], cwd=repo_cwd, check=False)
        if commit_res.returncode == 0:
            clean_for_patch = bool(manifest_repo_kind == "annotated" or is_annotation_repo)
            patch_text = build_patch_text(repo_cwd, baseline_commit, clean_for_patch)

            # Optional apply-check (skip when patch generated from sanitized copy)
            if args.check_apply and patch_text.strip() and not clean_for_patch:
                applycheck_base = _outputs_root(getattr(args, "annotation", False), args.dataset)
                applycheck_path = os.path.abspath(os.path.join(applycheck_base, "applycheck", f"applycheck_{row['instance_id'].replace('/', '__')}.txt"))
                os.makedirs(os.path.dirname(applycheck_path), exist_ok=True)
                tmp_patch = os.path.join(os.path.dirname(out_path), "_tmp_gitdiff.patch")
                try:
                    with open(tmp_patch, "w", encoding="utf-8") as tf:
                        tf.write(patch_text)
                    # Reset to baseline tree and check patch applies there
                    run(["git", "reset", "--hard", baseline_commit], cwd=repo_cwd, check=False)
                    chk = run(["git", "apply", "--check", tmp_patch], cwd=repo_cwd, check=False)
                    if chk.returncode != 0:
                        print("git apply --check failed for captured diff. Not writing predictions.")
                        try:
                            with open(applycheck_path, "w", encoding="utf-8") as af:
                                af.write("FAILED\n")
                                af.write(chk.stdout or "")
                        except Exception:
                            pass
                        try:
                            fail_path = os.path.abspath(os.path.join(os.path.dirname(out_path), f"captured_patch_{row['instance_id'].replace('/', '__')}.diff"))
                            with open(fail_path, "w", encoding="utf-8") as af:
                                af.write(patch_text)
                            print(f"Saved captured patch to: {fail_path}")
                        except Exception:
                            pass
                        try:
                            os.remove(out_path)
                        except OSError:
                            pass
                        raise SystemExit(2)
                    else:
                        print("git apply --check: OK")
                        try:
                            with open(applycheck_path, "w", encoding="utf-8") as af:
                                af.write("OK\n")
                        except Exception:
                            pass
                finally:
                    try:
                        os.remove(tmp_patch)
                    except OSError:
                        pass

    if repo_cwd:
        try:
            if orig_head:
                run(["git", "reset", "--hard", orig_head], cwd=repo_cwd, check=False)
        except Exception:
            pass
        try:
            if did_stash:
                run(["git", "stash", "pop", "-q"], cwd=repo_cwd, check=False)
        except Exception:
            pass

    if pred_path and effective_mode == "patch":
        with open(pred_path, "w", encoding="utf-8") as pf:
            pf.write(json.dumps({
                "instance_id": data["instance_id"],
                "model_patch": patch_text,
                "model_name_or_path": MODEL_NAME,
            }, ensure_ascii=False) + "\n")
        print("Predictions JSONL written to:", pred_path)
    print("Structured output written to:", out_path)


# Provide a toggle-style boolean flag that supports --foo / --no-foo on all Python versions
class ToggleAction(argparse.Action):
    """Argparse action that mirrors store_true/store_false via --foo/--no-foo pairs."""
    def __init__(self, option_strings, dest, nargs=0, **kwargs):
        # Make this a zero-argument flag action (like store_true/false)
        super().__init__(option_strings, dest, nargs=0, **kwargs)

    def __call__(self, parser, namespace, values=None, option_string=None):
        # If option starts with --no-*, set False; otherwise True
        val = True
        if option_string and option_string.startswith("--no-"):
            val = False
        setattr(namespace, self.dest, val)


def run(cmd, cwd=None, check=True):
    """Convenience wrapper around subprocess.run returning stdout/stderr combined."""
    proc = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(cmd)}\n{proc.stdout}")
    return proc


def run_with_separate_streams(cmd, cwd=None, check=True):
    """Run a command capturing stdout and stderr separately.
    Returns CompletedProcess; use .stdout for JSONL when calling codex with --json.
    """
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(
            "Command failed: "
            + " ".join(cmd)
            + "\nSTDOUT:\n"
            + (proc.stdout or "")
            + "\nSTDERR:\n"
            + (proc.stderr or "")
        )
    return proc


def run_and_stream_stdout(cmd, trace_path: str, cwd=None, *, echo_stdout: bool = True, echo_stderr: bool = True) -> subprocess.CompletedProcess:
    """Run a command and stream its stdout to both console and a file in real time.
    Stderr is streamed to console. Returns a CompletedProcess-like object with
    returncode, stdout (empty), and aggregated stderr (for error reporting).
    """
    # Ensure directory exists for trace file
    os.makedirs(os.path.dirname(os.path.abspath(trace_path)), exist_ok=True)
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,  # line-buffered
    )

    stderr_buf = []

    def pump_stdout():
        try:
            with open(trace_path, "w", encoding="utf-8") as tf:
                for line in proc.stdout or []:
                    # write to file
                    tf.write(line)
                    tf.flush()
                    # echo to console if enabled
                    if echo_stdout:
                        try:
                            sys.stdout.write(line)
                            sys.stdout.flush()
                        except Exception:
                            pass
        except Exception:
            # do not crash on streaming errors
            pass

    def pump_stderr():
        try:
            for line in proc.stderr or []:
                if echo_stderr:
                    try:
                        sys.stderr.write(line)
                        sys.stderr.flush()
                    except Exception:
                        pass
                stderr_buf.append(line)
        except Exception:
            pass

    t_out = threading.Thread(target=pump_stdout, daemon=True)
    t_err = threading.Thread(target=pump_stderr, daemon=True)
    t_out.start()
    t_err.start()

    proc.wait()
    t_out.join(timeout=0.25)
    t_err.join(timeout=0.25)

    # Create a minimal CompletedProcess-like object for compatibility
    completed = subprocess.CompletedProcess(cmd, proc.returncode)
    completed.stdout = ""  # content was streamed
    completed.stderr = "".join(stderr_buf)
    return completed


def strip_annotations_from_text(text: str) -> str:
    """Drop annotation scaffolding markers inserted in annotation repos."""
    if not text:
        return text
    lines = text.splitlines()
    stripped_lines: List[str] = []
    active_marker: Optional[str] = None
    for line in lines:
        marker = line.strip()
        if active_marker:
            if marker == active_marker:
                active_marker = None
            continue
        if marker.startswith("# ===") and marker.endswith("Annotation ==="):
            active_marker = marker
            continue
        stripped_lines.append(line)

    result = "\n".join(stripped_lines)
    if text.endswith("\n"):
        result += "\n" if not result.endswith("\n") else ""
    return result


def strip_annotations_in_dir(root: Path) -> None:
    """Walk a directory tree and strip annotation markers from each Python file."""
    if not root.exists():
        return
    for file_path in root.rglob("*.py"):
        if not file_path.is_file():
            continue
        content = file_path.read_text()
        stripped = strip_annotations_from_text(content)
        if stripped != content:
            file_path.write_text(stripped)


def export_clean_tree(repo_cwd: str, commit: str, dest: Path, clean_annotations: bool) -> None:
    """Export a git commit as a filesystem tree optionally purged of annotation markers."""
    dest.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["git", "archive", commit],
        cwd=repo_cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="ignore"))
    with tarfile.open(fileobj=io.BytesIO(proc.stdout)) as tar:
        tar.extractall(dest)
    if clean_annotations:
        strip_annotations_in_dir(dest)


def copy_dir_contents(src: Path, dest: Path) -> None:
    """Recursively copy files from src to dest while creating missing parent dirs."""
    for path in src.rglob("*"):
        rel = path.relative_to(src)
        target = dest / rel
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def build_patch_text(repo_cwd: str, baseline_commit: str, clean_annotations: bool) -> str:
    """Generate a git diff between baseline and HEAD, optionally removing annotations."""
    if not clean_annotations:
        diff_proc = subprocess.run(
            ["git", "diff", f"{baseline_commit}", "HEAD"],
            cwd=repo_cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        patch_bytes = diff_proc.stdout or b""
        patch_text = patch_bytes.decode("utf-8", errors="replace")
        if patch_text and not patch_text.endswith("\n"):
            patch_text += "\n"
        return patch_text

    with tempfile.TemporaryDirectory(prefix="codex_patch_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        base_dir = tmp_path / "base"
        head_dir = tmp_path / "head"
        export_clean_tree(repo_cwd, baseline_commit, base_dir, clean_annotations=True)
        export_clean_tree(repo_cwd, "HEAD", head_dir, clean_annotations=True)

        repo_dir = tmp_path / "repo"
        shutil.copytree(base_dir, repo_dir)
        run(["git", "init"], cwd=repo_dir)
        run(["git", "add", "-A"], cwd=repo_dir)
        run(["git", "commit", "--allow-empty", "-m", "base"], cwd=repo_dir)

        for item in repo_dir.iterdir():
            if item.name == ".git":
                continue
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()
        copy_dir_contents(head_dir, repo_dir)
        run(["git", "add", "-A"], cwd=repo_dir)
        run(["git", "commit", "--allow-empty", "-m", "head"], cwd=repo_dir)
        diff_proc = subprocess.run(
            ["git", "diff", "HEAD~1", "HEAD"],
            cwd=repo_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        patch_text = diff_proc.stdout.decode("utf-8", errors="replace")
        if patch_text and not patch_text.endswith("\n"):
            patch_text += "\n"
        return patch_text


def _truncate_long_fields(row: dict, max_chars: int) -> dict:
    """Clamp verbose text fields so prompts stay under HF/jsonl size limits."""
    def trunc(value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        if len(value) > max_chars:
            return value[:max_chars] + "…"
        return value

    return {
        **row,
        "problem_statement": trunc(row.get("problem_statement")),
        "hints_text": trunc(row.get("hints_text")),
        "patch": trunc(row.get("patch")),
        "test_patch": trunc(row.get("test_patch")),
    }


def _select_row(dset, split: str, index: Optional[int], instance_id: Optional[str]):
    """Return dataset row by explicit instance_id or by numeric index fallback."""
    if instance_id:
        for r in dset:
            if r.get("instance_id") == instance_id:
                return r
        raise SystemExit(f"instance_id '{instance_id}' not found in split '{split}'")
    idx = index if index is not None else 0
    return dset[idx]


def _patch_hf_feature_types() -> None:
    """datasets<>=2.16 renamed List -> Sequence; patch to keep legacy manifests working."""
    try:
        from datasets.features.features import _FEATURE_TYPES, Sequence  # type: ignore

        current = _FEATURE_TYPES.get("List")
        if current is None or getattr(current, "__module__", "").startswith("typing"):
            _FEATURE_TYPES["List"] = Sequence
    except Exception:
        pass


def load_hf_instance(
    dataset_name: str,
    split: str,
    index: Optional[int],
    instance_id: Optional[str],
    max_chars: int,
):
    """Load HF dataset row while gracefully handling legacy feature schemas."""
    try:
        _patch_hf_feature_types()
        from datasets import load_dataset
    except Exception:
        raise SystemExit("Please install dependencies: pip install datasets pyarrow")

    cache_dir = str(DEFAULT_HF_CACHE)
    ds = load_dataset(dataset_name, split=split, cache_dir=cache_dir)
    row = _select_row(ds, split, index, instance_id)
    return _truncate_long_fields(row, max_chars)


def load_manifest_index(path: Optional[Path]) -> Dict[str, Dict[str, dict]]:
    """Read annotated/original repo metadata from manifest into dataset->instance map."""
    if not path:
        return {}
    manifest_path = Path(path)
    if not manifest_path.exists():
        print(f"[warn] Manifest not found: {manifest_path}")
        return {}
    try:
        entries = json.loads(manifest_path.read_text())
    except Exception as exc:
        print(f"[warn] Failed to read manifest {manifest_path}: {exc}")
        return {}

    mapping: Dict[str, Dict[str, dict]] = {}
    for entry in entries:
        dataset_key = entry.get("dataset")
        instance_id = entry.get("instance_id")
        if not dataset_key or not instance_id:
            continue
        normalized_entry = dict(entry)
        for field in ("annotated_path", "original_path"):
            value = normalized_entry.get(field)
            if not value:
                continue
            p = Path(value)
            if not p.is_absolute():
                p = ROOT / p
            normalized_entry[field] = str(p)
        mapping.setdefault(dataset_key, {})[instance_id] = normalized_entry
    return mapping


def ensure_repo_checked_out(repo: str, commit: str, dest_dir: str, protocol: str = "https", submodules: bool = False):
    """Clone/fetch only the requested commit into dest_dir if not already available."""
    if protocol == "https":
        url = f"https://github.com/{repo}.git"
    elif protocol == "ssh":
        url = f"git@github.com:{repo}.git"
    else:
        raise ValueError("protocol must be 'https' or 'ssh'")

    os.makedirs(dest_dir, exist_ok=True)
    git_dir = os.path.join(dest_dir, ".git")
    if not os.path.isdir(git_dir) or not os.listdir(dest_dir):
        # fresh init and fetch only the required commit
        run(["git", "init"], cwd=dest_dir)
        run(["git", "remote", "add", "origin", url], cwd=dest_dir, check=False)
    # fetch target commit
    run(["git", "fetch", "--depth", "1", "origin", commit], cwd=dest_dir)
    # checkout detached at commit
    run(["git", "checkout", "--detach", commit], cwd=dest_dir)
    if submodules:
        run(["git", "submodule", "update", "--init", "--recursive", "--depth", "1"], cwd=dest_dir, check=False)


def build_patch_prompt(r: dict) -> str:
    """Render the patch-mode instructions consumed by codex exec."""
    problem = r.get("problem_statement") or ""
    hints = r.get("hints_text") or ""
    fail_tests = r.get("FAIL_TO_PASS") or "[]"
    pass_tests = r.get("PASS_TO_PASS") or "[]"

    prompt = f"""
You are operating at the repository root. Your job is to directly edit the files in this working tree to fix the issue below so that all tests in FAIL_TO_PASS pass while preserving behavior for PASS_TO_PASS.

Important rules:
- Make changes directly to files in the repo; do NOT output a unified diff and do not try to apply patches yourself. The system will capture a patch after your edits.
- Keep changes minimal and targeted. Prefer small, surgical fixes over large refactors.
- Do not run network operations. You may read and write files under the repo root.
- Avoid formatting-only changes. Only touch files necessary to resolve the issue.
- If you introduce new files, place them in appropriate existing packages/modules.

Context:
- FAIL_TO_PASS: {fail_tests}
- PASS_TO_PASS: {pass_tests}

Problem statement:
"""
    prompt += problem
    if hints.strip():
        prompt += "\n\nHints (issue comments prior to PR):\n" + hints

    prompt += """

Self-check before finishing:
- Re-open each modified file to ensure the edits are syntactically valid and import paths are correct.
- Verify that your changes align with the repository’s coding style and existing patterns.

Output requirements:
- Return ONLY a compact JSON object with any brief notes about what you changed, e.g. {"status": "done", "files_touched": ["path/to/file.py"], "notes": "short rationale"}.
- Do NOT include any diff text or code fences in your final answer.
"""
    return prompt.strip()


def build_localize_prompt(r: dict) -> str:
    """Render the localization-mode instructions consumed by codex exec."""
    problem = r.get("problem_statement") or ""
    hints = r.get("hints_text") or ""
    sections = [
        """
你是一名经验丰富的代码定位专家。请先吃透缺陷描述，形成调查计划，再通过搜索或浏览工具逐步圈定必须修改的文件、模块与函数。

工作流程（可以多轮，但必须覆盖全部步骤）：
1. 用自己的话总结失败场景，并推测最可能的子系统 / 关键词。
2. 立刻搜索这些高信号名词（函数、报错、配置等）。一旦命中，就深入分析相关文件，而不是在无关目录里随意游走。
3. 对候选位置进行“双向追踪”：既要查看它调用的函数或者使用的变量，也要上行查找调用者、调度逻辑或入口模块。必要时愿意追踪至少三跳（入口→helper→utility、
   或 helper→orchestrator→顶层流程），以覆盖完整的修复面。
4. 锁定高风险函数后，扩展到它使用的关键数据结构，比如，找到“这个值在哪里构造？”，“还有谁消费它？”。每个关键输入都要找到生产者与主要消费者。如此才能确保尽可能少遗漏！
5. 在推理中维护“visited”清单，记录已读的文件/函数。一旦确认理解，就标记该文件已完成，除非新证据出现，否则不要再次逐行阅读。
6. 当核心原因（例如具体 helper + 调用者）已经明确，就整理输出并停止额外命令，避免在同一文件反复打转。
7. 持续记录“为什么这个位置重要”的理由，保证最终答案完整呈现推理链。

Problem statement:
""".strip(),
        problem.strip(),
    ]
    if hints.strip():
        sections.append("\nAdditional context (hints / comments):\n" + hints.strip())

    sections.append(
        """
Guidance:
- 可以反复使用仓库搜索，但每次都要带着明确问题；命中高相关结果后要深入，不要继续漫无目的地浏览其他模块。
- 当某个符号 / 文件被提到时，顺便查看它的邻居（同目录 helper、覆写、测试等），确保影响范围被完整覆盖。
- 当某个文件/模块被其他组件 import 或调用时，必须反向搜它的使用者。
- 一旦定位到配置 / 接口 / 入口类文件（如 server.py、路由、websocket 初始化等），立刻沿着这些配置驱动的运行时代码追踪到真正的 handler（socket 事件、任务执行器等），不能在第一跳就停下。
- 如果缺陷涉及内部 helper / utility，务必往上追踪 orchestrator 或入口流程，弄清楚它的输出如何影响整体行为。
- 针对每个高置信候选，至少展开一次“向上 + 向下”的调用链追踪：找出调用它的代码以及它依赖的 helper / 数据构造器，并把新发现的组件写入 visited 记录，确认线索被扩展。
- 避免重复阅读同一段代码。提炼出关键信息后，就去探索新的依赖或更高层上下文。
- 在推理中显式维护 visited 列表，提醒自己换一个角度（例如寻找关键输入的来源），避免在同一文件来回横跳。
- 当确认已经掌握导致故障的链条（例如某 helper 以及它的调用者）时就收尾，直接准备答案，而不是继续运行新的命令。
- 给每个条目分配 0-1 的置信度并说明理由；置信度越高越要排在前面。
- 输出前再次检查，确保所有提及过的路径都写进 JSON，且路径是相对于仓库根目录的。
- found_function一定会有对应的found_modules, found_modules也一定会有对应的found_files。
- 所有 `found_files` / `found_modules` / `found_entities` 条目必须使用 `path/to/file.py:SymbolName` 形式（没有类名就写函数名，有类/方法时写 `ClassName.method`），禁止只写文件名或省略限定符。
- 为每个层级尽量提供 >=15 个候选（按重要度排序），确保 top-k 覆盖全部 GT；若某层候选不足，说明理由。
- 先定位到函数/方法级别，再据此回推模块和文件：如果某个文件下没有任何具体函数需要修改，就不要把它写入 `found_files`；`found_modules` 必须对应至少一个 `found_entities`。

Output format (JSON):
{
  "status": "done",
  "found_files": [
    {
      "path": "path/to/file.py",
      "confidence": 0.92,
      "confidence_reason": "directly implements buggy helper"
    },
    ...
  ],
  "found_modules": [
    {
      "path": "path/to/file.py:ClassName",
      "confidence": 0.90,
      "confidence_reason": "class orchestrates the affected helper"
    },
    ...
  ],
  "found_functions": [
    {
      "path": "path/to/file.py:function_name",
      "confidence": 0.88,
      "confidence_reason": "function invoked on the failing path"
    },
    ...
  ]
}

在输出 JSON 之前，请为所有可疑位置打出 0-1 的置信度并写出简短理由。
`suspected_files`、`found_files`、`found_modules`、`found_function` 都要按置信度
或重要度降序排列。确认 JSON 覆盖所有相关目标，并确保每个条目的路径都是以仓库根
目录为基准的完整路径。
""".strip()
    )
    return "\n\n".join(sections).strip()


def _coerce_string_list(items) -> List[str]:
    """Normalize varied manifest outputs (strings/dicts) into a flat list of strings."""
    if not items:
        return []
    result: List[str] = []
    for item in items:
        if isinstance(item, str):
            val = item.strip()
        elif isinstance(item, dict):
            val = item.get("path") or item.get("file") or item.get("name")
            val = str(val).strip() if val else ""
        else:
            val = str(item).strip()
        if val:
            result.append(val)
    return result


def _dedupe_preserve_order(values: List[str]) -> List[str]:
    seen = set()
    out: List[str] = []
    for val in values:
        if not val:
            continue
        if val in seen:
            continue
        seen.add(val)
        out.append(val)
    return out


def _strip_line_suffix(value: str, allow_colon_digits: bool) -> str:
    """Remove trailing '#L123', ':123', or ' line 123' fragments from localization paths."""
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


def _normalize_location_list(values, kind: str) -> List[str]:
    """Convert mixed JSON outputs into canonical repo-relative paths."""
    items = _coerce_string_list(values)
    cleaned: List[str] = []
    for item in items:
        norm = item.strip()
        if not norm:
            continue
        norm = norm.replace("\\", "/")
        allow_colon_digits = kind == "file"
        norm = _strip_line_suffix(norm, allow_colon_digits=allow_colon_digits)
        if kind == "file":
            norm = norm.split(":", 1)[0]
        cleaned.append(norm)
    return _dedupe_preserve_order(cleaned)


def _derive_from_functions(functions: List[str]):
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
            module_symbol = symbol.split(".")[0]
            module_loc = f"{file_path}:{module_symbol}"
            if module_loc not in modules:
                modules.append(module_loc)
    return files, modules


def _extract_module_entity_info(candidates: List[dict]):
    """Pull module/entity/symbol hints from localization candidate dictionaries."""
    modules: List[str] = []
    entities: List[str] = []
    docs: List[str] = []
    for cand in candidates or []:
        if not isinstance(cand, dict):
            continue
        path = cand.get("path") or cand.get("file") or cand.get("name")
        reason = cand.get("reason") or cand.get("notes")
        symbols = cand.get("symbols") or cand.get("functions") or cand.get("entities") or []
        if reason and path:
            docs.append(f"{path}: {reason}")
        for sym in symbols:
            sym_str = str(sym).strip()
            if not sym_str:
                continue
            prefix = f"{path}:{sym_str}" if path else sym_str
            modules.append(prefix)
            entities.append(prefix)
    return modules, entities, docs


def normalize_localize_output(data: dict) -> dict:
    """Fill localization outputs with consistent found_* fields regardless of model format."""
    result = dict(data)
    candidates = data.get("suspected_files") or data.get("candidates") or []
    if isinstance(candidates, dict):
        candidates = [candidates]

    found_files = _normalize_location_list(data.get("found_files"), kind="file")
    if not found_files:
        found_files = _normalize_location_list(candidates, kind="file")

    found_functions = _normalize_location_list(data.get("found_functions"), kind="entity")
    found_entities = _normalize_location_list(data.get("found_entities"), kind="entity")
    if not found_entities:
        found_entities = found_functions

    found_modules = _normalize_location_list(data.get("found_modules"), kind="module")

    if found_entities:
        derived_files, derived_modules = _derive_from_functions(found_entities)
        if derived_files:
            found_files = derived_files
        if derived_modules:
            found_modules = derived_modules

    modules_from_cand, entities_from_cand, docs_from_cand = _extract_module_entity_info(candidates if isinstance(candidates, list) else [])
    if not found_modules:
        found_modules = _normalize_location_list(modules_from_cand, kind="module")
    if not found_entities:
        found_entities = _normalize_location_list(entities_from_cand, kind="entity")

    raw_notes = data.get("raw_output_loc")
    if isinstance(raw_notes, str):
        raw_output = [raw_notes]
    elif isinstance(raw_notes, list):
        raw_output = [str(item).strip() for item in raw_notes if str(item).strip()]
    else:
        raw_output = []
    if docs_from_cand:
        raw_output.extend(doc for doc in docs_from_cand if doc)

    result["found_files"] = found_files
    result["found_modules"] = found_modules
    result["found_entities"] = found_entities
    result["raw_output_loc"] = raw_output
    return result

_ZW_CHARS = {
    "\u200b",  # ZERO WIDTH SPACE
    "\u200c",  # ZERO WIDTH NON-JOINER
    "\u200d",  # ZERO WIDTH JOINER
    "\ufeff",  # BOM / ZERO WIDTH NO-BREAK SPACE
}


def _normalize_unicode_whitespace(s: str) -> str:
    """Collapse odd whitespace/zero-width chars so logs remain ASCII-friendly."""
    out = []
    for ch in s:
        if ch in _ZW_CHARS:
            continue
        if unicodedata.category(ch) == "Zs":
            out.append(" ")
        else:
            out.append(ch)
    s2 = "".join(out)
    s2 = s2.replace("\r\n", "\n").replace("\r", "\n")
    if s2 and not s2.endswith("\n"):
        s2 += "\n"
    return s2


_JSON_BLOCK_PATTERN = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _parse_json_with_codeblock_fallback(raw_text: str) -> dict:
    """Parse Codex output even if extra commentary wraps the JSON."""
    try:
        return json.loads(raw_text)
    except Exception:
        pass

    matches = _JSON_BLOCK_PATTERN.findall(raw_text or "")
    for block in reversed(matches):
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

    raise ValueError("Unable to extract JSON payload from Codex output.")


def _rewrite_patch_with_patch_then_git_diff(repo_cwd: str, patch_text: str) -> Optional[str]:
    """Out-of-place repair: copy working tree (sans .git) to a temp dir, init a throwaway repo,
    apply patch with 'patch', commit, and build a canonical git diff. Original repo is untouched.
    """
    import tempfile
    import shutil as _shutil
    from pathlib import Path as _Path

    tmp_root = tempfile.mkdtemp(prefix="patch_repair_")
    temp_repo = os.path.join(tmp_root, "repo")
    try:
        # Copy working tree without VCS/virtualenv/build artifacts
        def _ignore(dir, names):
            patterns = {".git", ".hg", ".svn", "__pycache__", ".pytest_cache", ".mypy_cache", ".tox", "build", "dist", ".venv", "venv", "env", "site-packages"}
            return [n for n in names if n in patterns or n.endswith(".pyc") or n.endswith(".pyo") or n.endswith(".pyd") or n == ".DS_Store"]

        _shutil.copytree(repo_cwd, temp_repo, ignore=_ignore)

        # Initialize a new git repo snapshot
        run(["git", "init"], cwd=temp_repo, check=True)
        run(["git", "add", "-A"], cwd=temp_repo, check=True)
        run(["git", "commit", "-m", "base"], cwd=temp_repo, check=True)

        # Try applying patch fuzzily
        subprocess.run(["patch", "-p1", "--dry-run"], cwd=temp_repo, input=patch_text, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        ap = subprocess.run(["patch", "-p1", "--batch", "--forward"], cwd=temp_repo, input=patch_text, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if ap.returncode != 0:
            return None

        # Commit the applied changes and diff
        run(["git", "add", "-A"], cwd=temp_repo, check=True)
        run(["git", "commit", "-m", "applied"], cwd=temp_repo, check=True)
        gd = subprocess.run(
            ["git", "diff", "HEAD~1", "HEAD"],
            cwd=temp_repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        diff_bytes = gd.stdout or b""
        diff_text = diff_bytes.decode("utf-8", errors="replace")
        if not diff_text.strip():
            return None
        if not diff_text.endswith("\n"):
            diff_text += "\n"
        return diff_text
    except Exception:
        return None
    finally:
        try:
            _shutil.rmtree(tmp_root)
        except Exception:
            pass


def main():
    p = argparse.ArgumentParser(description="Run Codex CLI on a benchmark instance and output a structured plan or patch")
    p.add_argument("--dataset", choices=sorted(DATASET_CONFIGS.keys()), default="swe_bench_lite", help="Benchmark to load (controls HF dataset + manifest key)")
    p.add_argument("--split", default="test", choices=["dev", "test"], help="Dataset split")
    p.add_argument("--index", type=int, default=0, help="Row index within the chosen split")
    p.add_argument("--index-list", type=int, nargs="+", help="Run multiple indices (batch mode)")
    p.add_argument("--index-range", action="append", help="Range of indices in the form start..end (inclusive). Can be specified multiple times.")
    p.add_argument("--instance-ids", nargs="+", help="Run specific instance_id values (batch mode)")
    p.add_argument("--num-workers", type=int, default=8, help="Max parallel workers when using batch mode")
    p.add_argument("--max-chars", type=int, default=4000, help="Max chars for long text fields in prompt")
    p.add_argument("--mode", choices=["plan", "patch"], help="Output a plan (JSON) or a patch prediction (JSON)")
    p.add_argument("--schema", default="scripts/swebench_codex_schema.json", help="JSON schema file for structured output (auto-switches in patch mode if left as default)")
    p.add_argument(
        "--output",
        help=(
            "Path to save final JSON output; defaults to outputs_annotation/<dataset_subdir>/structured/"
            "codex_<instance_id>.json in annotation mode or outputs/<dataset_subdir>/structured/... otherwise "
            "(dataset_subdir is swebenchlite for SWE-bench Lite, locbench for LocBench)."
        ),
    )
    p.add_argument("--print-full", action="store_true", help="Also print the full structured JSON to stdout after saving")
    p.add_argument("--save-trace", "--no-save-trace", dest="save_trace", action=ToggleAction, default=True, help="Save Codex event stream as JSONL via --json")
    p.add_argument("--trace-out", help="Path to save Codex JSONL trace (used with --save-trace)")
    p.add_argument("--dry-run", action="store_true", help="Print the prompt and exit without calling codex exec")
    # output routing (annotation mode)
    p.add_argument(
        "--annotation",
        "--no-annotation",
        dest="annotation",
        action=ToggleAction,
        default=False,
        help=(
            "When enabled, default outputs route to predictions_annotations/<dataset_subdir> "
            "and outputs_annotation/<dataset_subdir>. "
            "Has no effect if explicit --predictions-out/--output/--trace-out are provided."
        ),
    )
    # repo checkout options
    p.add_argument("--checkout", "--no-checkout", dest="checkout", action=ToggleAction, default=True, help="Clone and checkout the target repository at base_commit before running Codex")
    p.add_argument("--repo-root", default="worktrees", help="Directory to place checked-out repositories (one subdir per instance)")
    p.add_argument("--protocol", default="https", choices=["https", "ssh"], help="Git protocol for checkout")
    p.add_argument("--submodules", action="store_true", help="Initialize submodules after checkout")
    p.add_argument("--run-in-repo", "--no-run-in-repo", dest="run_in_repo", action=ToggleAction, default=True, help="Run codex exec with CWD set to the checked-out repository")
    p.add_argument("--repo-cwd", help="If provided, run Codex with this directory as CWD (skips checkout)")
    # Patch-mode options
    # No model selection/annotation flags; we will annotate predictions with a fixed identifier
    p.add_argument("--predictions-out", help="Path to write JSONL predictions file (patch mode)")
    p.add_argument("--check-apply", "--no-check-apply", dest="check_apply", action=ToggleAction, default=True, help="After generating patch, run 'git apply --check' in the repo (requires --run-in-repo)")
    p.add_argument("--evaluate", action="store_true", help="Run swebench.harness.run_evaluation on the produced predictions (patch mode)")
    # Simple mode: minimal pipeline (checkout -> cd repo -> build prompt -> codex exec)
    p.add_argument("--simple", action="store_true", help="Use minimal flow: checkout (if needed), run in repo, build prompt, and invoke codex exec without post-processing")
    p.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST, help="JSON manifest with annotated/original repo paths")
    p.add_argument("--overwrite", action="store_true", help="Redo instance even if outputs already exist")
    args = p.parse_args()

    config = DATASET_CONFIGS[args.dataset]

    batch_targets: List[Tuple[str, str]] = []
    if args.index_list:
        batch_targets.extend(("index", str(idx)) for idx in args.index_list)
    if args.index_range:
        for spec in args.index_range:
            for idx in parse_index_range(spec):
                batch_targets.append(("index", str(idx)))
    if args.instance_ids:
        batch_targets.extend(("instance", inst) for inst in args.instance_ids)
    targets = list(batch_targets)
    if not targets:
        targets.append(("index", str(args.index)))

    if len(targets) > 1:
        run_batch_targets(targets, args, config)
        return

    kind, value = targets[0]
    run_single_target(
        args,
        config,
        index=int(value) if kind == "index" else None,
        instance_id=value if kind != "index" else None,
    )


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
