#!/usr/bin/env python3
"""Serial pipeline to build graphs, export JSON, and annotate repos one by one."""

from __future__ import annotations

import argparse
import json
import pickle
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from math import ceil
from pathlib import Path

from dependency_graph.build_graph import build_graph, VERSION
from dependency_graph.export_graph_json import graph_to_json_dict
from dependency_graph import annotate_repo_with_graph as annot


def load_metadata(path: Path) -> list[dict]:
    data = json.loads(path.read_text())
    if isinstance(data, list):
        return data
    raise ValueError(f"Metadata file {path} must contain a JSON array")


def ensure_graph(repo_path: Path, graph_path: Path, overwrite: bool, global_import: bool) -> bool:
    if graph_path.exists() and not overwrite:
        return True
    graph = build_graph(str(repo_path), global_import=global_import)
    graph_path.parent.mkdir(parents=True, exist_ok=True)
    with graph_path.open("wb") as f:
        pickle.dump(graph, f)
    return True


def ensure_json(graph_path: Path, json_path: Path, overwrite: bool) -> bool:
    if json_path.exists() and not overwrite:
        return True
    with graph_path.open("rb") as f:
        graph = pickle.load(f)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    data = graph_to_json_dict(graph)
    data["repo_name"] = graph_path.stem
    json_path.write_text(json.dumps(data))
    return True


def pick_repo_path(instance_id: str, repo_name: str, src_root: Path, repo_index: dict) -> Path | None:
    direct = src_root / instance_id
    if direct.exists():
        return direct
    candidates = repo_index.get(repo_name)
    if not candidates:
        return None
    return min(candidates, key=lambda p: len(p.parts))


def handle_entry(
    entry: dict,
    args,
    src_root: Path,
    graph_dir: Path,
    json_dir: Path,
    dest_root: Path,
    repo_index: dict,
) -> str:
    instance_id = entry.get("instance_id")
    repo_slug = entry.get("repo")
    commit = entry.get("base_commit")
    if not instance_id or not repo_slug:
        print(f"[skip] invalid entry {entry}")
        return "skip"
    repo_name = annot.slug_to_dir_name(repo_slug)
    src_repo = pick_repo_path(instance_id, repo_name, src_root, repo_index)
    if not src_repo:
        print(f"[missing_repo] {instance_id}: {repo_name}")
        return "missing_repo"

    if commit and not args.skip_checkout:
        ok, msg = annot.checkout_repo_to_commit(src_repo, commit)
        if not ok:
            print(f"[checkout_error] {instance_id}: {msg}")
            return "checkout_error"

    graph_path = graph_dir / f"{instance_id}.pkl"
    try:
        ensure_graph(src_repo, graph_path, args.overwrite_graph, args.global_import)
    except Exception as exc:
        print(f"[graph_error] {instance_id}: {exc}")
        return "graph_error"

    json_path = json_dir / f"{instance_id}.json"
    try:
        ensure_json(graph_path, json_path, args.overwrite_json)
    except Exception as exc:
        print(f"[json_error] {instance_id}: {exc}")
        return "json_error"

    dest_name = f"{instance_id}__{commit[:7]}" if commit else repo_name
    dest_repo = dest_root / dest_name
    if dest_repo.exists() and not args.overwrite_dest:
        print(f"[annotate_skip] {dest_repo}")
        return "annotate_skip"
    status, message = annot.annotate_single_graph(
        json_path,
        src_repo,
        dest_repo,
        overwrite=True,
        dry_run=False,
    )
    if status == "ok":
        print(f"[ok] {instance_id}")
        return "ok"
    else:
        print(f"[annotate_{status}] {instance_id}: {message}")
        return status


def process_chunk(
    entries,
    args,
    src_root: Path,
    graph_dir: Path,
    json_dir: Path,
    dest_root: Path,
    repo_index: dict,
):
    chunk_stats = Counter()
    for entry in entries:
        result = handle_entry(entry, args, src_root, graph_dir, json_dir, dest_root, repo_index)
        chunk_stats[result] += 1
    return chunk_stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Serially process SWE-bench Lite repositories")
    parser.add_argument("--metadata_json", required=True, help="JSON array with instance_id/repo/base_commit")
    parser.add_argument("--src_root", required=True, help="Directory containing cloned repos")
    parser.add_argument(
        "--graph_dir",
        default=f"index_data/SWE-bench_Lite/graph_index_{VERSION}_full",
        help="Directory to write graph pickle files",
    )
    parser.add_argument(
        "--json_dir",
        default=f"index_data/SWE-bench_Lite/graph_index_{VERSION}_full_json",
        help="Directory to write graph JSON files",
    )
    parser.add_argument(
        "--dest_root",
        default="workspace/swe_bench_lite/annotated_full_repos",
        help="Destination for annotated repositories",
    )
    parser.add_argument("--limit", type=int, help="Process at most N entries")
    parser.add_argument("--offset", type=int, default=0, help="Skip the first N entries")
    parser.add_argument("--overwrite_graph", action="store_true", help="Rebuild graph pickle even if it exists")
    parser.add_argument("--overwrite_json", action="store_true", help="Re-export JSON even if it exists")
    parser.add_argument("--overwrite_dest", action="store_true", help="Overwrite annotated repo if exists")
    parser.add_argument("--global_import", action="store_true", help="Pass --global_import to build_graph")
    parser.add_argument(
        "--skip_checkout",
        action="store_true",
        help="Do not attempt git checkout even if base_commit is provided (use when .git missing).",
    )
    parser.add_argument("--workers", type=int, default=1, help="Number of worker threads (default 1)")
    args = parser.parse_args()

    metadata = load_metadata(Path(args.metadata_json))
    if args.offset:
        metadata = metadata[args.offset :]
    if args.limit is not None:
        metadata = metadata[: args.limit]

    src_root = Path(args.src_root).resolve()
    graph_dir = Path(args.graph_dir).resolve()
    json_dir = Path(args.json_dir).resolve()
    dest_root = Path(args.dest_root).resolve()
    dest_root.mkdir(parents=True, exist_ok=True)

    repo_index = annot.discover_repo_dirs(src_root)

    if args.workers > 1 and not args.skip_checkout:
        raise ValueError("Concurrent checkout is unsafe. Use --skip_checkout when running with multiple workers.")

    stats = Counter()
    if args.workers <= 1 or len(metadata) == 1:
        stats += process_chunk(metadata, args, src_root, graph_dir, json_dir, dest_root, repo_index)
    else:
        chunk_size = ceil(len(metadata) / args.workers)
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = []
            for i in range(0, len(metadata), chunk_size):
                chunk = metadata[i : i + chunk_size]
                futures.append(
                    executor.submit(process_chunk, chunk, args, src_root, graph_dir, json_dir, dest_root, repo_index)
                )
            for future in as_completed(futures):
                stats += future.result()

    print("Summary:", dict(stats))


if __name__ == "__main__":
    main()
