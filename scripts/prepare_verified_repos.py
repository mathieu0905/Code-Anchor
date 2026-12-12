#!/usr/bin/env python3
"""Clone SWE-bench Verified repos (repo+commit) into workspace for analysis."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET = REPO_ROOT / "dataset" / "swe_bence_verified.jsonl"
DEFAULT_DEST = REPO_ROOT / "workspace" / "swe_bench_verified" / "repos_by_commit"


@dataclass(frozen=True)
class RepoSpec:
    repo: str
    base_commit: str

    @property
    def owner(self) -> str:
        return self.repo.split("/", 1)[0]

    @property
    def name(self) -> str:
        return self.repo.split("/", 1)[1]

    @property
    def slug(self) -> str:
        # owner_repo__commit7
        commit_short = self.base_commit[:7]
        return f"{self.repo.replace('/', '_')}__{commit_short}"

    @property
    def url(self) -> str:
        return f"https://github.com/{self.repo}.git"


def run(cmd: List[str], cwd: Optional[Path] = None) -> None:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )


def parse_dataset(path: Path) -> List[RepoSpec]:
    records: Dict[Tuple[str, str], RepoSpec] = {}
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            data = json.loads(line)
            repo = data.get("repo")
            base_commit = data.get("base_commit")
            if not repo or not base_commit:
                continue
            key = (repo, base_commit)
            records.setdefault(key, RepoSpec(repo=repo, base_commit=base_commit))
    return sorted(records.values(), key=lambda item: item.repo)


def clone_repo(spec: RepoSpec, dest: Path, overwrite: bool = False) -> str:
    target = dest / spec.slug
    if target.exists():
        if overwrite:
            shutil.rmtree(target)
        else:
            return "skip"
    target.parent.mkdir(parents=True, exist_ok=True)
    print(f"[clone] {spec.repo}@{spec.base_commit} -> {target}", flush=True)
    run(["git", "clone", "--filter=blob:none", spec.url, str(target)])
    run(["git", "checkout", spec.base_commit], cwd=target)
    run(["git", "reset", "--hard", spec.base_commit], cwd=target)
    return "ok"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Clone SWE-bench Verified repos into workspace/swe_bench_verified."
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET,
        help="Path to swe_bence_verified.jsonl",
    )
    parser.add_argument(
        "--dest-root",
        type=Path,
        default=DEFAULT_DEST,
        help="Destination root (default: workspace/swe_bench_verified/repos_by_commit)",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Remove existing repo directories and reclone.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        help="Process only the first N unique repo+commit pairs.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=min(8, os.cpu_count() or 4),
        help="Maximum concurrent git operations (default: min(8, cpu_count)).",
    )
    args = parser.parse_args()

    dataset_path: Path = args.dataset
    if not dataset_path.exists():
        raise SystemExit(f"Dataset not found: {dataset_path}")

    specs = parse_dataset(dataset_path)
    if not specs:
        raise SystemExit(f"No repo entries found in {dataset_path}")
    if args.limit:
        specs = specs[: args.limit]

    ok = skip = err = 0
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        future_map = {
            executor.submit(
                clone_repo, spec, args.dest_root, args.overwrite
            ): spec
            for spec in specs
        }
        for future in as_completed(future_map):
            spec = future_map[future]
            try:
                status = future.result()
                if status == "skip":
                    skip += 1
                else:
                    ok += 1
            except Exception as exc:
                err += 1
                print(
                    f"[error] {spec.repo}@{spec.base_commit}: {exc}",
                    file=sys.stderr,
                )

    total = ok + skip + err
    print(
        f"Processed {total} repos (ok={ok}, skip={skip}, err={err}) -> {args.dest_root}"
    )


if __name__ == "__main__":
    main()
