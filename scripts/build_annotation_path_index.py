#!/usr/bin/env python3
"""Generate a dataset that pairs annotated repos with their original snapshots."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional


ROOT = Path(__file__).resolve().parents[1]
REQUIRED_FIELDS = ("instance_id", "repo", "base_commit")
ANNOTATE_SCRIPT = ROOT / "dependency_graph" / "annotate_repo_with_graph.py"


@dataclass
class RepairConfig:
    clone_original: bool = False
    annotate: bool = False
    repo_cache: Path = ROOT / "workspace" / "shared" / "repos_cache"
    loc_graph_dir: Path = ROOT / "index_data" / "Loc-Bench_V1" / "graph_index_v2.3_json"
    swe_graph_dir: Path = ROOT / "index_data" / "SWE-bench_Lite" / "graph_index_v2.3_json"

    @property
    def enabled(self) -> bool:
        return self.clone_original or self.annotate


def repo_slug_to_dir(repo_slug: str) -> str:
    return repo_slug.replace("/", "_")


def run_cmd(cmd: List[str], cwd: Optional[Path] = None) -> bool:
    try:
        subprocess.run(cmd, cwd=cwd, check=True)
        return True
    except subprocess.CalledProcessError as exc:
        print(
            f"[repair] command failed ({' '.join(cmd)}): return code {exc.returncode}",
            file=sys.stderr,
        )
        return False


def clone_repo_snapshot(repo_slug: str, commit: str, dest: Path, cache_root: Path) -> Optional[Path]:
    repo_url = f"https://github.com/{repo_slug}.git"
    dest.parent.mkdir(parents=True, exist_ok=True)
    cache_root.mkdir(parents=True, exist_ok=True)
    cache_dir = cache_root / repo_slug_to_dir(repo_slug)

    if dest.exists():
        return dest

    if not cache_dir.exists():
        print(f"[repair] Cloning cache for {repo_slug} -> {cache_dir}", file=sys.stderr)
        if not run_cmd(["git", "clone", repo_url, str(cache_dir)]):
            return None
    else:
        run_cmd(["git", "-C", str(cache_dir), "fetch", "origin"])

    run_cmd(["git", "-C", str(cache_dir), "fetch", "origin", commit])
    run_cmd(["git", "-C", str(cache_dir), "worktree", "prune"])

    print(f"[repair] Creating worktree for {repo_slug}@{short_sha(commit)}", file=sys.stderr)
    if run_cmd(["git", "-C", str(cache_dir), "worktree", "add", str(dest), commit]):
        return dest if dest.exists() else None

    if dest.exists():
        shutil.rmtree(dest)

    print(f"[repair] Falling back to direct clone for {repo_slug}", file=sys.stderr)
    if not run_cmd(["git", "clone", repo_url, str(dest)]):
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        return None
    if not run_cmd(["git", "-C", str(dest), "checkout", commit]):
        shutil.rmtree(dest, ignore_errors=True)
        return None
    return dest


def annotate_repo(
    instance_id: str,
    commit: str,
    src_repo: Path,
    dest_root: Path,
    graph_dir: Path,
) -> Optional[Path]:
    graph_path = graph_dir / f"{instance_id}.json"
    if not graph_path.exists():
        print(f"[repair] Graph JSON missing for {instance_id}: {graph_path}", file=sys.stderr)
        return None

    dest_root.mkdir(parents=True, exist_ok=True)
    dest_repo = dest_root / f"{instance_id}__{short_sha(commit)}"
    cmd = [
        sys.executable,
        str(ANNOTATE_SCRIPT),
        "--graph_json",
        str(graph_path),
        "--src_repo",
        str(src_repo),
        "--dest_repo",
        str(dest_repo),
        "--overwrite",
    ]
    print(f"[repair] Annotating {instance_id} -> {dest_repo}", file=sys.stderr)
    if run_cmd(cmd):
        return dest_repo if dest_repo.exists() else None
    return None


def short_sha(sha: str, length: int = 7) -> str:
    return sha[:length]


def find_dir_with_commit(root: Path, prefix: str, commit_sha: str) -> Optional[Path]:
    """Return the directory that matches the prefix and commit fingerprint."""

    candidate = root / f"{prefix}{short_sha(commit_sha)}"
    if candidate.exists():
        return candidate

    # Fallback: look for directories that start with the prefix and whose suffix
    # matches the beginning of the full commit. This is slower but more robust if
    # a different short SHA length was used when the directory was created.
    for path in root.glob(f"{prefix}*"):
        suffix = path.name[len(prefix) :]
        if not suffix:
            continue
        if commit_sha.startswith(suffix):
            return path
    return None


def ensure_dir(
    path: Optional[Path], description: str, allow_missing: bool, context: str
) -> Optional[Path]:
    """Validate that the path exists unless missing entries are allowed."""

    if path and path.exists():
        return path

    if allow_missing:
        msg = f"[WARN] Missing {description} for {context}: {path}"
        print(msg, file=sys.stderr)
        return None

    raise FileNotFoundError(f"Missing {description} for {context}: {path}")


def normalize_metadata(rows: Iterable[Dict[str, str]], label: str) -> List[Dict[str, str]]:
    normalized: List[Dict[str, str]] = []
    for row in rows:
        record: Dict[str, str] = {}
        for field in REQUIRED_FIELDS:
            try:
                value = row[field]
            except KeyError as exc:
                raise KeyError(
                    f"{label} entry missing required field '{field}': {row}"
                ) from exc
            record[field] = str(value)
        normalized.append(record)
    return normalized


def load_metadata_from_json(path: Path, label: str) -> List[Dict[str, str]]:
    data = json.loads(path.read_text())
    return normalize_metadata(data, label)


def load_metadata_from_hf(
    dataset_name: str, split: str, cache_dir: Path, label: str
) -> List[Dict[str, str]]:
    try:
        from datasets import load_dataset  # type: ignore
        from datasets.features.features import _FEATURE_TYPES, Sequence  # type: ignore

        current = _FEATURE_TYPES.get("List")
        if current is None or getattr(current, "__module__", "").startswith("typing"):
            _FEATURE_TYPES["List"] = Sequence
    except ImportError as exc:
        raise RuntimeError(
            "The 'datasets' package is required to download metadata from HuggingFace. "
            "Install it via `pip install datasets` or provide --{}_metadata_json."
            .format(label.replace("_", "-"))
        ) from exc
    cache_dir.mkdir(parents=True, exist_ok=True)
    ds = load_dataset(dataset_name, split=split, cache_dir=str(cache_dir))
    return normalize_metadata(ds, label)


def resolve_metadata(
    label: str,
    metadata_json: Optional[Path],
    dataset_name: str,
    split: str,
    cache_dir: Path,
) -> List[Dict[str, str]]:
    if metadata_json:
        return load_metadata_from_json(metadata_json, label)
    return load_metadata_from_hf(dataset_name, split, cache_dir, label)


def build_loc_bench_entries(
    metadata: List[Dict[str, str]], allow_missing: bool, repair: RepairConfig
) -> List[Dict[str, str]]:
    dataset_root = ROOT / "workspace" / "loc_bench"
    annotated_dir = dataset_root / "annotated_repos"
    repos_dir = dataset_root / "repos_by_commit"
    repos_dir.mkdir(parents=True, exist_ok=True)

    records: List[Dict[str, str]] = []
    for entry in metadata:
        commit = entry["base_commit"]
        original_prefix = entry["repo"].replace("/", "_") + "__"
        original = find_dir_with_commit(repos_dir, original_prefix, commit)
        if not original and repair.clone_original:
            target = repos_dir / f"{original_prefix}{short_sha(commit)}"
            original = clone_repo_snapshot(entry["repo"], commit, target, repair.repo_cache)
        original = ensure_dir(
            original,
            "loc_bench original repo",
            allow_missing,
            entry["instance_id"],
        )

        annotated = ensure_dir(
            find_dir_with_commit(annotated_dir, f"{entry['instance_id']}__", commit),
            "loc_bench annotated repo",
            allow_missing,
            entry["instance_id"],
        )
        if not annotated and repair.annotate and original:
            annotated = annotate_repo(
                entry["instance_id"],
                commit,
                original,
                annotated_dir,
                repair.loc_graph_dir,
            )
            annotated = ensure_dir(
                annotated,
                "loc_bench annotated repo",
                allow_missing,
                entry["instance_id"],
            )

        if not annotated and not allow_missing:
            # ensure_dir would have raised already; this guard keeps type checker happy.
            raise AssertionError("Annotated repo missing")

        if annotated and original:
            records.append(
                {
                    "dataset": "loc_bench",
                    "instance_id": entry["instance_id"],
                    "repo": entry["repo"],
                    "base_commit": commit,
                    "annotated_path": str(annotated.resolve()),
                    "original_path": str(original.resolve()),
                }
            )
    return records


def build_swe_bench_entries(
    metadata: List[Dict[str, str]], allow_missing: bool, repair: RepairConfig
) -> List[Dict[str, str]]:
    dataset_root = ROOT / "workspace" / "swe_bench_lite"
    annotated_dir = dataset_root / "annotated_repos"
    commits_dir = dataset_root / "repos_by_commit"
    cloned_dir = dataset_root / "cloned_repos"
    cloned_dir.mkdir(parents=True, exist_ok=True)

    use_commits_dir = commits_dir.exists()
    if use_commits_dir:
        commits_dir.mkdir(parents=True, exist_ok=True)

    records: List[Dict[str, str]] = []
    for entry in metadata:
        commit = entry["base_commit"]
        annotated = ensure_dir(
            find_dir_with_commit(annotated_dir, f"{entry['instance_id']}__", commit),
            "swe_bench annotated repo",
            allow_missing,
            entry["instance_id"],
        )

        original: Optional[Path] = None
        original_prefix = entry["repo"].replace("/", "_") + "__"
        if use_commits_dir:
            original = find_dir_with_commit(commits_dir, original_prefix, commit)
        if not original:
            candidate = cloned_dir / entry["instance_id"]
            original = candidate if candidate.exists() else None

        if not original and repair.clone_original:
            if use_commits_dir:
                target = commits_dir / f"{original_prefix}{short_sha(commit)}"
            else:
                target = cloned_dir / entry["instance_id"]
            original = clone_repo_snapshot(entry["repo"], commit, target, repair.repo_cache)

        original = ensure_dir(
            original,
            "swe_bench original repo",
            allow_missing,
            entry["instance_id"],
        )

        if not annotated and repair.annotate and original:
            annotated = annotate_repo(
                entry["instance_id"],
                commit,
                original,
                annotated_dir,
                repair.swe_graph_dir,
            )
            annotated = ensure_dir(
                annotated,
                "swe_bench annotated repo",
                allow_missing,
                entry["instance_id"],
            )

        if annotated and original:
            records.append(
                {
                    "dataset": "swe_bench_lite",
                    "instance_id": entry["instance_id"],
                    "repo": entry["repo"],
                    "base_commit": commit,
                    "annotated_path": str(annotated.resolve()),
                    "original_path": str(original.resolve()),
                }
            )
    return records


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Create a manifest that pairs annotated repos with their unannotated copies "
            "for Loc-Bench and SWE-bench_Lite."
        )
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "dataset" / "annotated_repo_pairs.json",
        help="Destination file for the generated dataset (JSON array).",
    )
    parser.add_argument(
        "--relative",
        action="store_true",
        help="Store repository paths relative to the repository root.",
    )
    parser.add_argument(
        "--allow-missing",
        action="store_true",
        help="Skip entries that are missing either the annotated or original repo.",
    )
    parser.add_argument(
        "--repair-missing",
        action="store_true",
        help="Attempt to download missing original repos and regenerate annotated copies.",
    )
    parser.add_argument(
        "--repair-original",
        action="store_true",
        help="Clone/check out missing original repos when possible.",
    )
    parser.add_argument(
        "--repair-annotated",
        action="store_true",
        help="Regenerate annotated repos from graph JSON when possible.",
    )
    parser.add_argument(
        "--hf-cache",
        type=Path,
        default=ROOT / "workspace" / "shared" / "datasets" / "hf_datasets",
        help="Cache directory for HuggingFace datasets (will be created if missing).",
    )
    parser.add_argument(
        "--loc-bench-dataset",
        default="czlll/Loc-Bench_V1",
        help="Dataset identifier for Loc-Bench on HuggingFace.",
    )
    parser.add_argument(
        "--loc-bench-split",
        default="test",
        help="Dataset split to download for Loc-Bench.",
    )
    parser.add_argument(
        "--loc-bench-metadata-json",
        type=Path,
        help="Optional metadata JSON to use instead of downloading Loc-Bench from HuggingFace.",
    )
    parser.add_argument(
        "--swe-bench-dataset",
        default="princeton-nlp/SWE-bench_Lite",
        help="Dataset identifier for SWE-bench_Lite on HuggingFace.",
    )
    parser.add_argument(
        "--swe-bench-split",
        default="test",
        help="Dataset split to download for SWE-bench_Lite.",
    )
    parser.add_argument(
        "--swe-bench-metadata-json",
        type=Path,
        help="Optional metadata JSON to use instead of downloading SWE-bench_Lite from HuggingFace.",
    )
    parser.add_argument(
        "--repo-cache",
        type=Path,
        default=ROOT / "workspace" / "shared" / "repos_cache",
        help="Cache location for git clones when repairing original repos.",
    )
    parser.add_argument(
        "--loc-bench-graph-dir",
        type=Path,
        default=ROOT / "index_data" / "Loc-Bench_V1" / "graph_index_v2.3_json",
        help="Graph JSON directory used to regenerate Loc-Bench annotations.",
    )
    parser.add_argument(
        "--swe-bench-graph-dir",
        type=Path,
        default=ROOT / "index_data" / "SWE-bench_Lite" / "graph_index_v2.3_json",
        help="Graph JSON directory used to regenerate SWE-bench annotations.",
    )
    return parser.parse_args()


def maybe_make_relative(records: List[Dict[str, str]]) -> None:
    for record in records:
        annotated = Path(record["annotated_path"])
        original = Path(record["original_path"])
        try:
            annotated = annotated.relative_to(ROOT)
            original = original.relative_to(ROOT)
        except ValueError:
            # Fall back to the absolute path if the repo lives outside the project root.
            pass
        record["annotated_path"] = str(annotated)
        record["original_path"] = str(original)


def main() -> None:
    args = parse_args()
    if args.repair_missing:
        args.repair_original = True
        args.repair_annotated = True

    repair = RepairConfig(
        clone_original=args.repair_original,
        annotate=args.repair_annotated,
        repo_cache=args.repo_cache,
        loc_graph_dir=args.loc_bench_graph_dir,
        swe_graph_dir=args.swe_bench_graph_dir,
    )
    loc_metadata = resolve_metadata(
        "loc_bench",
        args.loc_bench_metadata_json,
        args.loc_bench_dataset,
        args.loc_bench_split,
        args.hf_cache,
    )
    swe_metadata = resolve_metadata(
        "swe_bench",
        args.swe_bench_metadata_json,
        args.swe_bench_dataset,
        args.swe_bench_split,
        args.hf_cache,
    )

    records = build_loc_bench_entries(loc_metadata, args.allow_missing, repair)
    records += build_swe_bench_entries(swe_metadata, args.allow_missing, repair)

    if args.relative:
        maybe_make_relative(records)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w") as f:
        json.dump(records, f, indent=2)
        f.write("\n")

    print(f"Wrote {len(records)} entries to {args.output}")


if __name__ == "__main__":
    main()
