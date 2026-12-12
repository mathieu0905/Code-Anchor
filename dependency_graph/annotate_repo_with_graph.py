"""Copy a repo and embed LocAgent graph metadata as structured comments."""

from __future__ import annotations

import argparse
import ast
import json
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

FILE_ANNOTATION_MARKER = "# === File Annotation ==="
CLASS_ANNOTATION_MARKER = "# === Class Annotation ==="
FUNCTION_ANNOTATION_MARKER = "# === Function Annotation ==="
ANNOTATION_MARKERS = {
    FILE_ANNOTATION_MARKER,
    CLASS_ANNOTATION_MARKER,
    FUNCTION_ANNOTATION_MARKER,
}
DEFAULT_METADATA_PATH = Path("dataset/loc_bench_test_metadata.json")
BEHAVIOR_FIELDS = (
    "attr_reads",
    "attr_writes",
    "global_reads",
    "raises",
    "handles",
    "returns",
    "contexts",
    "decorators",
)


class ProgressBar:
    def __init__(self, total: int, width: int = 40) -> None:
        self.total = max(total, 1)
        self.width = width
        self.last_length = 0

    def update(self, current: int, stats: Counter) -> None:
        ratio = min(current / self.total, 1.0)
        filled = int(self.width * ratio)
        bar = "#" * filled + "-" * (self.width - filled)
        miss = sum(stats.get(key, 0) for key in ("missing_src", "missing_meta", "missing_commit"))
        errs = stats.get("error", 0) + stats.get("checkout_error", 0)
        dry = stats.get("dry_run", 0)
        message = (
            f"[{bar}] {current}/{self.total} ({ratio * 100:5.1f}%) "
            f"ok={stats.get('ok', 0)} skip={stats.get('skipped_existing', 0)} "
            f"miss={miss} err={errs}"
        )
        if dry:
            message += f" dry={dry}"
        padding = " " * max(0, self.last_length - len(message))
        sys.stdout.write("\r" + message + padding)
        sys.stdout.flush()
        self.last_length = len(message)

    def close(self) -> None:
        sys.stdout.write("\n")
        sys.stdout.flush()


def load_graph_json(path: Path):
    data = json.loads(path.read_text())
    nodes = {n["id"]: n for n in data.get("nodes", [])}
    relations: Dict[str, List[dict]] = {
        r_type: list(edges) for r_type, edges in data.get("relations", {}).items()
    }
    return nodes, relations


def iter_graph_jsons(graph_dir: Path) -> Iterable[Path]:
    return sorted(path for path in graph_dir.glob("*.json") if path.is_file())


def load_instance_metadata(path: Path) -> Dict[str, dict]:
    data = json.loads(path.read_text())
    return {entry["instance_id"]: entry for entry in data}


def slug_to_dir_name(repo_slug: str) -> str:
    return repo_slug.replace("/", "_")


def symbol_name(node_id: str) -> str:
    return node_id.split(":", 1)[-1] if ":" in node_id else node_id


def gather_file_facts(nodes: Dict[str, dict], relations: Dict[str, List[dict]]):
    files: Dict[str, Dict[str, object]] = {}
    for node_id, meta in nodes.items():
        if meta.get("type") == "file" and node_id.endswith(".py"):
            files[node_id] = {
                "classes": {},
                "functions": {},
                "imports": set(),
                "imported_by": set(),
            }

    parent_map = {edge["target"]: edge["source"] for edge in relations.get("contains", [])}

    def populate_behavior(entry: Dict[str, object], meta: dict):
        for field in BEHAVIOR_FIELDS:
            values = meta.get(field)
            if not values:
                entry[field] = set()
            elif isinstance(values, set):
                entry[field] = set(values)
            else:
                entry[field] = set(values)

    def ensure_class(file_id: str, class_node: str):
        if class_node not in files[file_id]["classes"]:
            meta = nodes.get(class_node, {})
            files[file_id]["classes"][class_node] = {
                "name": symbol_name(class_node),
                "node_id": class_node,
                "start_line": meta.get("start_line"),
                "inherits": set(),
                "invokes": set(),
                "invoked_by": set(),
                "methods": {},
            }
            populate_behavior(files[file_id]["classes"][class_node], meta)
        return files[file_id]["classes"][class_node]

    def ensure_function(file_id: str, func_node: str, parent_cls: str | None = None):
        meta = nodes.get(func_node, {})
        entry = {
            "name": symbol_name(func_node),
            "node_id": func_node,
            "start_line": meta.get("start_line"),
            "invokes": set(),
            "invoked_by": set(),
        }
        if parent_cls:
            entry["parent_class"] = symbol_name(parent_cls)
            ensure_class(file_id, parent_cls)["methods"][func_node] = entry
        else:
            files[file_id]["functions"].setdefault(func_node, entry)
        populate_behavior(entry, meta)
        return entry

    symbol_lookup = {}

    for node_id, meta in nodes.items():
        node_type = meta.get("type")
        if node_type not in {"class", "function"}:
            continue
        file_id = node_id.split(":", 1)[0]
        if file_id not in files:
            continue
        if node_type == "class":
            entry = ensure_class(file_id, node_id)
            symbol_lookup[node_id] = ("class", entry)
        else:
            parent = parent_map.get(node_id)
            if parent and nodes.get(parent, {}).get("type") == "class":
                entry = ensure_function(file_id, node_id, parent)
                symbol_lookup[node_id] = ("method", entry)
            else:
                entry = ensure_function(file_id, node_id)
                symbol_lookup[node_id] = ("function", entry)

    for r_type, edges in relations.items():
        for edge in edges:
            src = edge["source"]
            dst = edge["target"]
            src_file = src.split(":", 1)[0]
            if src_file not in files:
                continue
            if r_type == "imports":
                alias = edge.get("alias")
                label = f"{dst}" if not alias else f"{dst} as {alias}"
                files[src_file]["imports"].add(label)
                target_file = dst.split(":", 1)[0]
                if target_file in files:
                    files[target_file]["imported_by"].add(src_file)
                continue

            kind_entry = symbol_lookup.get(src)
            if not kind_entry:
                continue
            kind, entry = kind_entry
            target_name = symbol_name(dst)
            if r_type == "inherits" and kind == "class":
                entry["inherits"].add(target_name)
            elif r_type == "invokes":
                entry["invokes"].add(target_name)
                dst_entry = symbol_lookup.get(dst)
                if dst_entry:
                    _, target_entry = dst_entry
                    target_entry["invoked_by"].add(symbol_name(src))

    return files


def repo_dir_name_from_instance(instance_id: str) -> str:
    """Infer the cloned repo directory name from a Loc-Bench instance id."""
    repo_part = instance_id.rsplit("-", 1)[0] if "-" in instance_id else instance_id
    return repo_part.replace("__", "_")


def discover_repo_dirs(repo_root: Path) -> Dict[str, List[Path]]:
    """Build a map from repo directory name -> possible checkout paths."""
    repo_index: Dict[str, List[Path]] = defaultdict(list)
    if not repo_root or not repo_root.exists():
        return repo_index
    for git_dir in repo_root.glob("**/.git"):
        repo_dir = git_dir.parent
        names = {repo_dir.name}
        if "__" in repo_dir.name:
            names.add(repo_dir.name.split("__", 1)[0])
        for name in names:
            repo_index[name].append(repo_dir)
    return repo_index


def checkout_repo_to_commit(repo_path: Path, commit: str) -> Tuple[bool, str]:
    cmds = [
        ["git", "-C", str(repo_path), "reset", "--hard"],
        ["git", "-C", str(repo_path), "clean", "-fdx"],
        ["git", "-C", str(repo_path), "checkout", "--force", commit],
        ["git", "-C", str(repo_path), "clean", "-fdx"],
    ]
    try:
        subprocess.run(
            ["git", "-C", str(repo_path), "rev-parse", "--verify", commit],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except subprocess.CalledProcessError as exc:
        return False, exc.stderr.decode().strip()

    for cmd in cmds:
        try:
            subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except subprocess.CalledProcessError as exc:
            return False, exc.stderr.decode().strip()

    return True, ""


def annotate_single_graph(
    graph_json: Path,
    src_repo: Path,
    dest_repo: Path,
    overwrite: bool = False,
    dry_run: bool = False,
) -> Tuple[str, str]:
    """Annotate one repo using a specific graph JSON file."""
    if not src_repo.exists():
        return "missing_src", f"Source repo not found: {src_repo}"

    if dest_repo.exists():
        if overwrite:
            if dest_repo.is_dir():
                shutil.rmtree(dest_repo)
            else:
                dest_repo.unlink()
        else:
            return "skipped_existing", f"Destination already exists: {dest_repo}"

    if dry_run:
        return "dry_run", f"Would annotate {src_repo} -> {dest_repo}"

    dest_repo.parent.mkdir(parents=True, exist_ok=True)

    try:
        nodes, relations = load_graph_json(graph_json)
        copy_and_annotate(src_repo, dest_repo, nodes, relations)
    except Exception as exc:
        return "error", f"Failed to annotate {graph_json.name}: {exc}"
    return "ok", f"Annotated {graph_json.name} -> {dest_repo}"


def build_definition_index(source: str) -> Dict[str, int]:
    class DefinitionVisitor(ast.NodeVisitor):
        def __init__(self):
            self.stack = []
            self.locations: Dict[str, int] = {}
            self.decorator_heads: Dict[str, int] = {}

        def _fullname(self, name: str) -> str:
            if not self.stack:
                return name
            return ".".join(self.stack + [name])

        def visit_ClassDef(self, node: ast.ClassDef):
            fullname = self._fullname(node.name)
            self.locations[fullname] = node.lineno
            if node.decorator_list:
                first_deco = min(dec.lineno for dec in node.decorator_list)
                self.decorator_heads[fullname] = first_deco
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        def visit_FunctionDef(self, node: ast.FunctionDef):
            fullname = self._fullname(node.name)
            self.locations[fullname] = node.lineno
            if node.decorator_list:
                first_deco = min(dec.lineno for dec in node.decorator_list)
                self.decorator_heads[fullname] = first_deco
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef):
            fullname = self._fullname(node.name)
            self.locations[fullname] = node.lineno
            if node.decorator_list:
                first_deco = min(dec.lineno for dec in node.decorator_list)
                self.decorator_heads[fullname] = first_deco
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

    index = DefinitionVisitor()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {"defs": {}, "decorators": {}}
    index.visit(tree)
    return {"defs": index.locations, "decorators": index.decorator_heads}


def format_behavior_lines(entry: Dict[str, object], indent: str) -> List[str]:
    ordered = [
        ("reads", entry.get("attr_reads")),
        ("writes", entry.get("attr_writes")),
        ("globals", entry.get("global_reads")),
        ("raises", entry.get("raises")),
        ("handles", entry.get("handles")),
        ("returns", entry.get("returns")),
        ("contexts", entry.get("contexts")),
        ("decorators", entry.get("decorators")),
    ]
    lines: List[str] = []
    for label, values in ordered:
        if not values:
            continue
        formatted = ", ".join(sorted(values))
        lines.append(f"{indent}{label}: {formatted}")
    return lines


def build_annotation_text(file_id: str, facts: Dict[str, object]) -> str:
    lines: List[str] = [FILE_ANNOTATION_MARKER, f"# file: {file_id}"]

    class_entries = facts["classes"]
    if class_entries:
        lines.append("# classes:")
        for _, data in sorted(class_entries.items(), key=lambda item: item[1]["name"]):
            inherits = f" (inherits: {', '.join(sorted(data['inherits']))})" if data["inherits"] else ""
            lines.append(f"#   - {data['name']}{inherits}")
            if data["methods"]:
                method_names = [m_entry["name"].split(".")[-1] for m_entry in data["methods"].values()]
                lines.append("#       methods: " + ", ".join(sorted(method_names)))
            if data["invoked_by"]:
                lines.append("#       used by: " + ", ".join(sorted(data["invoked_by"])))
            elif data["invokes"]:
                lines.append("#       invokes: " + ", ".join(sorted(data["invokes"])))
            lines.extend(format_behavior_lines(data, "#       "))

    func_entries = facts["functions"]
    if func_entries:
        lines.append("# functions:")
        for _, entry in sorted(func_entries.items(), key=lambda item: item[1]["name"]):
            inv = entry["invokes"]
            used_by = entry["invoked_by"]
            if used_by:
                suffix = f" (used by: {', '.join(sorted(used_by))})"
            elif inv:
                suffix = f" (invokes: {', '.join(sorted(inv))})"
            else:
                suffix = ""
            lines.append(f"#   - {entry['name']}{suffix}")
            lines.extend(format_behavior_lines(entry, "#       "))

    imports = facts["imports"]
    if imports:
        lines.append("# imports:")
        for imp in sorted(imports):
            lines.append(f"#   - {imp}")

    imported_by = facts["imported_by"]
    if imported_by:
        lines.append("# imported by:")
        for src in sorted(imported_by):
            lines.append(f"#   - {src}")

    lines.append(FILE_ANNOTATION_MARKER)
    lines.append("")
    return "\n".join(lines)


def build_symbol_block(kind: str, entry: Dict[str, object]) -> str:
    marker = CLASS_ANNOTATION_MARKER if kind == "class" else FUNCTION_ANNOTATION_MARKER
    lines = [marker]
    if kind == "class":
        inherits = f" (inherits: {', '.join(sorted(entry['inherits']))})" if entry["inherits"] else ""
        lines.append(f"# class {entry['name']}{inherits}")
        if entry["methods"]:
            method_names = [m_entry["name"].split(".")[-1] for m_entry in entry["methods"].values()]
            lines.append("# methods: " + ", ".join(sorted(method_names)))
        if entry["invoked_by"]:
            lines.append("# used by: " + ", ".join(sorted(entry["invoked_by"])))
        elif entry["invokes"]:
            lines.append("# invokes: " + ", ".join(sorted(entry["invokes"])))
    else:
        label = "method" if kind == "method" else "function"
        lines.append(f"# {label} {entry['name']}")
        if entry.get("parent_class"):
            lines.append(f"# parent: {entry['parent_class']}")
        if entry["invoked_by"]:
            lines.append("# used by: " + ", ".join(sorted(entry["invoked_by"])))
        elif entry["invokes"]:
            lines.append("# invokes: " + ", ".join(sorted(entry["invokes"])))
    lines.extend(format_behavior_lines(entry, "# "))
    lines.append(marker)
    lines.append("")
    return "\n".join(lines)


def insert_file_header(content: str, header_block: str) -> str:
    head_lines = content.splitlines()[:6]
    if any(FILE_ANNOTATION_MARKER in line for line in head_lines):
        return content
    lines = content.splitlines(keepends=True)
    idx = 0
    if idx < len(lines) and lines[idx].startswith("#!"):
        idx += 1
    if idx < len(lines):
        stripped = lines[idx].lstrip()
        if stripped.startswith("#") and "coding" in stripped.lower():
            idx += 1
    prefix = "".join(lines[:idx])
    suffix = "".join(lines[idx:])
    return prefix + header_block + suffix


def insert_symbol_annotations(content: str, facts: Dict[str, object]) -> str:
    lines = content.splitlines()
    insertions: List[tuple] = []
    definition_index = build_definition_index(content)
    definition_lines = definition_index.get("defs", {})
    decorator_lines = definition_index.get("decorators", {})

    def resolve_line(entry):
        deco_line = decorator_lines.get(entry["name"])
        if deco_line:
            return deco_line
        return definition_lines.get(entry["name"], entry.get("start_line"))

    for entry in facts["classes"].values():
        line_no = resolve_line(entry)
        if line_no:
            insertions.append((line_no - 1, build_symbol_block("class", entry)))
        for method in entry["methods"].values():
            line_no = resolve_line(method)
            if line_no:
                insertions.append((line_no - 1, build_symbol_block("method", method)))

    for entry in facts["functions"].values():
        line_no = resolve_line(entry)
        if line_no:
            insertions.append((line_no - 1, build_symbol_block("function", entry)))

    if not insertions:
        return content

    insertions.sort(key=lambda item: item[0], reverse=True)

    for idx, block in insertions:
        insert_at = max(0, min(idx, len(lines)))
        look_start = max(0, insert_at - 3)
        snippet = "\n".join(lines[look_start:insert_at])
        if any(marker in snippet for marker in (CLASS_ANNOTATION_MARKER, FUNCTION_ANNOTATION_MARKER)):
            continue
        block_lines = block.rstrip("\n").split("\n")
        lines[insert_at:insert_at] = block_lines

    return "\n".join(lines) + "\n"


def copy_and_annotate(src_repo: Path, dest_repo: Path, nodes: Dict[str, dict], relations: Dict[str, List[dict]]):
    shutil.copytree(
        src_repo,
        dest_repo,
        symlinks=True,
        ignore_dangling_symlinks=True,
    )

    dest_repo = dest_repo.resolve()
    file_facts = gather_file_facts(nodes, relations)
    for rel_path, facts in file_facts.items():
        if not (facts["classes"] or facts["functions"] or facts["imports"]):
            continue
        target_file = dest_repo / rel_path
        # Preserve copied links without writing through them into the source tree.
        if not target_file.is_file() or target_file.resolve() != target_file or not target_file.is_relative_to(dest_repo):
            continue
        try:
            content = target_file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        annotated = insert_symbol_annotations(content, facts)
        header = build_annotation_text(rel_path, facts)
        annotated = insert_file_header(annotated, header)
        target_file.write_text(annotated, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Copy repo(s) and inject graph annotations")
    mode_group = parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument("--graph_json", help="JSON file from export_graph_json.py (single repo mode)")
    mode_group.add_argument("--graph_dir", help="Directory of graph JSON files for batch mode")
    parser.add_argument("--src_repo", help="Path to downloaded repo root (single repo mode)")
    parser.add_argument("--src_root", help="Root directory containing downloaded repos (batch mode)")
    parser.add_argument("--dest_repo", help="Destination directory for annotated copy (single repo mode)")
    parser.add_argument("--dest_root", help="Destination root for annotated copies (batch mode)")
    parser.add_argument("--limit", type=int, help="Maximum number of graphs to annotate in batch mode")
    parser.add_argument(
        "--metadata_json",
        type=str,
        default=str(DEFAULT_METADATA_PATH) if DEFAULT_METADATA_PATH.exists() else None,
        help="Path to metadata JSON produced from the Loc-Bench dataset (instance_id -> repo/base_commit)",
    )
    parser.add_argument("--overwrite", action="store_true", help="Overwrite destination if it already exists")
    parser.add_argument("--dry_run", action="store_true", help="List planned work without writing files")
    parser.add_argument(
        "--skip_checkout",
        action="store_true",
        help="Skip git checkout even if metadata provides base_commit (useful when repos lack .git data).",
    )
    args = parser.parse_args()

    metadata_by_id: Dict[str, dict] = {}
    if args.metadata_json:
        meta_path = Path(args.metadata_json)
        if meta_path.exists():
            metadata_by_id = load_instance_metadata(meta_path)
        else:
            print(f"Metadata file not found: {meta_path}")

    if args.graph_dir:
        graph_dir = Path(args.graph_dir)
        src_root = Path(args.src_root) if args.src_root else None
        dest_root = Path(args.dest_root) if args.dest_root else None
        if not graph_dir.exists():
            raise FileNotFoundError(f"graph_dir not found: {graph_dir}")
        if not src_root:
            raise ValueError("--src_root is required when using --graph_dir")
        if not src_root.exists():
            raise FileNotFoundError(f"src_root not found: {src_root}")
        if not dest_root:
            raise ValueError("--dest_root is required when using --graph_dir")
        dest_root.mkdir(parents=True, exist_ok=True)

        repo_index = discover_repo_dirs(src_root)
        stats = Counter()
        graph_paths = list(iter_graph_jsons(graph_dir))
        if args.limit is not None:
            graph_paths = graph_paths[: args.limit]
        if not graph_paths:
            print(f"No JSON files found under {graph_dir}")
            return

        progress_bar = None
        if not args.dry_run and len(graph_paths) > 1:
            progress_bar = ProgressBar(len(graph_paths))

        for graph_json in graph_paths:
            instance_id = graph_json.stem
            metadata_entry = metadata_by_id.get(instance_id) if metadata_by_id else None
            commit = None
            if metadata_by_id and not metadata_entry:
                stats["missing_meta"] += 1
                print(f"[missing_meta] {instance_id}: no metadata entry")
                continue

            if metadata_entry:
                repo_name = slug_to_dir_name(metadata_entry["repo"])
                commit = metadata_entry.get("base_commit")
                if not commit:
                    stats["missing_commit"] += 1
                    print(f"[missing_commit] {instance_id}: missing base_commit")
                    continue
            else:
                repo_name = repo_dir_name_from_instance(instance_id)

            direct_path = src_root / instance_id
            candidate_repos = []
            if direct_path.exists():
                candidate_repos = [direct_path]
            else:
                candidate_repos = repo_index.get(repo_name)
            if not candidate_repos:
                stats["missing_src"] += 1
                print(f"[missing] {instance_id}: no checkout found for {repo_name}")
                continue

            src_repo = min(candidate_repos, key=lambda p: len(p.parts))
            dest_dir_name = repo_name
            if metadata_entry:
                dest_dir_name = f"{instance_id}__{commit[:7]}"
                if not args.skip_checkout and not args.dry_run:
                    ok_checkout, checkout_msg = checkout_repo_to_commit(src_repo, commit)
                    if not ok_checkout:
                        stats["checkout_error"] += 1
                        print(f"[checkout_error] {instance_id}: {checkout_msg}")
                        continue

            dest_repo = dest_root / dest_dir_name
            status, message = annotate_single_graph(
                graph_json, src_repo, dest_repo, overwrite=args.overwrite, dry_run=args.dry_run
            )
            stats[status] += 1
            print(f"[{status}] {message}")
            if progress_bar:
                current = sum(stats.values())
                progress_bar.update(current, stats)

        if progress_bar:
            progress_bar.close()

        summary = ", ".join(f"{k}={v}" for k, v in sorted(stats.items())) if stats else "no work performed"
        print(f"Batch finished: {summary}")
        return

    if not (args.graph_json and args.src_repo and args.dest_repo):
        raise ValueError("Single repo mode requires --graph_json, --src_repo, and --dest_repo")

    graph_path = Path(args.graph_json)
    src_repo = Path(args.src_repo)
    if metadata_by_id:
        entry = metadata_by_id.get(graph_path.stem)
        if not entry:
            print(f"[warning] metadata for {graph_path.stem} not found in {args.metadata_json}")
        else:
            commit = entry.get("base_commit")
            if commit and not args.skip_checkout:
                if not args.dry_run:
                    ok_checkout, checkout_msg = checkout_repo_to_commit(src_repo, commit)
                    if not ok_checkout:
                        raise RuntimeError(f"Unable to checkout {commit} in {src_repo}: {checkout_msg}")
            else:
                print(f"[warning] metadata entry for {graph_path.stem} lacks base_commit")

    status, message = annotate_single_graph(
        graph_path,
        src_repo,
        Path(args.dest_repo),
        overwrite=args.overwrite,
        dry_run=args.dry_run,
    )
    print(f"[{status}] {message}")


if __name__ == "__main__":
    main()
