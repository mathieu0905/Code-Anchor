"""Build a graph and annotate a copy of a local Python source tree."""
import argparse
import json
from pathlib import Path

from dependency_graph.annotate_repo_with_graph import annotate_single_graph
from dependency_graph.build_graph import build_graph
from dependency_graph.export_graph_json import graph_to_json_dict


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Unannotated Python project")
    parser.add_argument("output", type=Path, help="New directory outside the source tree")
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    if not source.is_dir():
        parser.error(f"Missing source directory: {source}")
    if output.exists() or source in output.parents:
        parser.error("Choose a new output directory outside the source tree")
    data = graph_to_json_dict(build_graph(str(source)))
    if not data["statistics"]["node_counts"].get("file"):
        parser.error("No Python source files found")
    data["repo_name"] = source.name
    output.mkdir(parents=True)
    graph = output / "graph.json"
    graph.write_text(json.dumps(data), encoding="utf-8")
    status, message = annotate_single_graph(graph, source, output / "annotated")
    if status != "ok":
        parser.error(message)
    print(f"Graph: {graph}")
    print(f"Annotated copy: {output / 'annotated'}")


if __name__ == "__main__":
    main()
