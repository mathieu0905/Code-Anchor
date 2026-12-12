"""Export dependency graphs to JSON summaries.

This utility loads the pickle graphs created by
``dependency_graph/batch_build_graph.py`` and emits one JSON file per repo
capturing the structured annotations (files/classes/functions and their
relationships).
"""

from __future__ import annotations

import argparse
import json
import pickle
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, Iterable, List

import networkx as nx  # noqa: F401 - required for pickle loading

# Ensure the repository root is on sys.path so we can import dependency_graph
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dependency_graph.build_graph import (  # noqa: E402
    EDGE_TYPE_CONTAINS,
    EDGE_TYPE_IMPORTS,
    EDGE_TYPE_INHERITS,
    EDGE_TYPE_INVOKES,
    NODE_TYPE_CLASS,
    NODE_TYPE_DIRECTORY,
    NODE_TYPE_FILE,
    NODE_TYPE_FUNCTION,
    VERSION,
    BEHAVIOR_KEYS,
)


def graph_to_json_dict(graph) -> Dict[str, object]:
    """Convert a NetworkX MultiDiGraph into a JSON-serialisable dict."""

    node_entries: List[Dict[str, object]] = []
    node_type_counts = Counter()
    for node_id, attrs in graph.nodes(data=True):
        entry = {
            "id": node_id,
            "type": attrs.get("type"),
        }
        for key in ("start_line", "end_line"):
            if key in attrs:
                entry[key] = attrs[key]
        for key in BEHAVIOR_KEYS:
            if key in attrs and attrs[key]:
                value = attrs[key]
                if isinstance(value, set):
                    entry[key] = sorted(value)
                elif isinstance(value, list):
                    entry[key] = sorted(value)
                else:
                    entry[key] = value
        node_entries.append(entry)
        node_type_counts[entry["type"]] += 1

    relation_entries: Dict[str, List[Dict[str, object]]] = defaultdict(list)
    edge_type_counts = Counter()
    for src, dst, attrs in graph.edges(data=True):
        edge_type = attrs.get("type")
        payload = {
            "source": src,
            "target": dst,
        }
        if "alias" in attrs and attrs["alias"] is not None:
            payload["alias"] = attrs["alias"]
        relation_entries[edge_type].append(payload)
        edge_type_counts[edge_type] += 1

    return {
        "version": VERSION,
        "nodes": node_entries,
        "relations": {k: v for k, v in relation_entries.items()},
        "statistics": {
            "node_counts": dict(node_type_counts),
            "edge_counts": dict(edge_type_counts),
        },
    }


class ProgressBar:
    def __init__(self, total: int, width: int = 40) -> None:
        self.total = max(total, 1)
        self.width = width
        self.last_length = 0

    def update(self, current: int, exported: int, skipped: int) -> None:
        ratio = min(current / self.total, 1.0)
        filled = int(self.width * ratio)
        bar = "#" * filled + "-" * (self.width - filled)
        message = (
            f"Exporting graphs [{bar}] {current}/{self.total} "
            f"({ratio * 100:5.1f}%) | exported={exported} skipped={skipped}"
        )
        padding = " " * max(0, self.last_length - len(message))
        sys.stdout.write("\r" + message + padding)
        sys.stdout.flush()
        self.last_length = len(message)

    def close(self) -> None:
        sys.stdout.write("\n")
        sys.stdout.flush()


def iter_graph_files(graph_dir: Path) -> Iterable[Path]:
    return sorted(path for path in graph_dir.glob("*.pkl") if path.is_file())


def export_graph(graph_path: Path, output_dir: Path, overwrite: bool = False) -> bool:
    output_path = output_dir / f"{graph_path.stem}.json"
    if not overwrite and output_path.exists():
        return False

    with graph_path.open("rb") as f:
        graph = pickle.load(f)

    out_data = graph_to_json_dict(graph)
    out_data["repo_name"] = graph_path.stem

    with output_path.open("w", encoding="utf-8") as f:
        json.dump(out_data, f, ensure_ascii=False)
    return True


def main(args):
    graph_dir = Path(args.graph_dir)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    graph_files = list(iter_graph_files(graph_dir))
    if args.limit is not None:
        graph_files = graph_files[: args.limit]

    total = len(graph_files)
    exported = 0
    skipped = 0
    processed = 0
    show_progress = not args.no_progress_bar and total > 0
    progress_bar = ProgressBar(total) if show_progress else None

    for graph_path in graph_files:
        processed += 1
        wrote = export_graph(graph_path, output_dir, overwrite=args.overwrite)
        if wrote:
            exported += 1
        else:
            skipped += 1

        if progress_bar:
            progress_bar.update(processed, exported, skipped)

    if progress_bar:
        progress_bar.close()

    print(
        f"Exported {exported} graphs (skipped {skipped} existing) -> {output_dir}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Export dependency graphs to JSON")
    parser.add_argument(
        "--graph_dir",
        type=str,
        default="index_data/Loc-Bench_V1/graph_index_%s" % VERSION,
        help="Directory holding *.pkl graphs produced by batch_build_graph.py",
    )
    parser.add_argument(
        "--output_dir",
        type=str,
        default="index_data/Loc-Bench_V1/graph_index_%s_json" % VERSION,
        help="Directory to write per-repo JSON files",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional max number of graphs to export (useful for smoke tests)",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Re-export graphs even if the JSON already exists",
    )
    parser.add_argument(
        "--no_progress_bar",
        action="store_true",
        help="Disable the console progress bar",
    )
    parsed_args = parser.parse_args()
    main(parsed_args)
