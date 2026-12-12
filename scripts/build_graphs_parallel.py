#!/usr/bin/env python3
"""Build LocAgent dependency graphs without relying on multiprocessing.Manager."""

from __future__ import annotations

import argparse
import json
import multiprocessing
import pickle
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

from dependency_graph.build_graph import build_graph, VERSION


def _build_single(repo_path: str, output_dir: str, global_import: bool) -> Tuple[str, bool, str]:
    repo = Path(repo_path)
    try:
        graph = build_graph(str(repo), global_import=global_import)
    except Exception as exc:  # pragma: no cover - runtime diagnostics
        return repo.name, False, str(exc)

    out_file = Path(output_dir) / f"{repo.name}.pkl"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with out_file.open("wb") as f:
        pickle.dump(graph, f)
    return repo.name, True, ""


def iter_repo_dirs(repo_root: Path, names: Optional[Iterable[str]], limit: Optional[int]) -> List[Path]:
    if names:
        dirs = [repo_root / name for name in names]
    else:
        dirs = sorted(path for path in repo_root.iterdir() if path.is_dir())
    if limit is not None:
        dirs = dirs[:limit]
    return dirs


def load_names_from_metadata(metadata_path: Optional[Path]) -> Optional[List[str]]:
    if not metadata_path:
        return None
    data = json.loads(metadata_path.read_text())
    if isinstance(data, list):
        return [entry["instance_id"] for entry in data if entry.get("instance_id")]
    raise ValueError(f"Metadata file {metadata_path} must contain a JSON array")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build dependency graphs in parallel without Manager.")
    parser.add_argument("--repo_root", required=True, help="Directory containing cloned repos")
    parser.add_argument(
        "--output_dir",
        default=f"index_data/SWE-bench_Lite/graph_index_{VERSION}_full",
        help="Destination directory for graph pickle files",
    )
    parser.add_argument(
        "--metadata_json",
        help="Optional JSON (list) containing {'instance_id': ...}; limits processing to those repos",
    )
    parser.add_argument("--workers", type=int, default=max(1, multiprocessing.cpu_count() - 1))
    parser.add_argument("--limit", type=int, help="Optional limit on number of repos to process")
    parser.add_argument("--overwrite", action="store_true", help="Rebuild graphs even if pickle exists")
    parser.add_argument(
        "--global_import",
        action="store_true",
        help="Pass --global_import True to build_graph (mirrors batch_build_graph behavior)",
    )
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    metadata_path = Path(args.metadata_json).resolve() if args.metadata_json else None
    names = load_names_from_metadata(metadata_path)

    repo_dirs = iter_repo_dirs(repo_root, names, args.limit)
    if not repo_dirs:
        print("No repositories found to process.")
        return

    to_process = []
    for repo in repo_dirs:
        if not repo.exists():
            print(f"[missing] {repo}")
            continue
        out_file = output_dir / f"{repo.name}.pkl"
        if out_file.exists() and not args.overwrite:
            print(f"[skip] {repo.name}")
            continue
        to_process.append(repo)

    if not to_process:
        print("All repositories already processed.")
        return

    print(f"Processing {len(to_process)} repositories with {args.workers} worker(s)")
    success = 0
    failures = 0
    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(_build_single, str(repo), str(output_dir), args.global_import): repo.name
            for repo in to_process
        }
        for future in as_completed(futures):
            name = futures[future]
            ok = False
            msg = ""
            try:
                _, ok, msg = future.result()
            except Exception as exc:  # pragma: no cover - diagnostic
                msg = str(exc)
                ok = False
            if ok:
                success += 1
                print(f"[ok] {name}")
            else:
                failures += 1
                print(f"[error] {name}: {msg}")

    print(f"Done: success={success} error={failures}")


if __name__ == "__main__":
    main()
