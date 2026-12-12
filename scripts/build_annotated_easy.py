import argparse
import os
import re
import shutil
from pathlib import Path
from typing import Iterable, List, Set


DROP_PATTERNS = [
    re.compile(r"^\s*#\s*invokes:\s*", re.IGNORECASE),
    re.compile(r"^\s*#\s*imports:\s*", re.IGNORECASE),
    re.compile(r"^\s*#\s*calls?:\s*", re.IGNORECASE),
]

SKIP_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".tox",
    "node_modules",
    "venv",
    ".venv",
}


def should_drop(line: str) -> bool:
    return any(p.match(line) for p in DROP_PATTERNS)


def filter_py_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    out_lines: List[str] = []
    current_block: str | None = None  # 'file', 'class', 'function', or None
    current_symbol: str | None = None
    marker_re = re.compile(r"^#\s*===\s*(File|Class|Function) Annotation", re.IGNORECASE)
    skip_content_re = re.compile(
        r"^#\s*(methods:|classes:|functions:|imports:|imported by:|invokes:|calls?:)", re.IGNORECASE
    )
    class_line_re = re.compile(r"^#\s*class\s+(.+)$", re.IGNORECASE)
    func_line_re = re.compile(r"^#\s*(method|function)\s+(.+)$", re.IGNORECASE)
    used_by_re = re.compile(r"^#\s*used by:\s*(.*)", re.IGNORECASE)
    parent_re = re.compile(r"^#\s*parent:", re.IGNORECASE)
    magic_skip = {
        "__iter__",
        "__len__",
        "__str__",
        "__repr__",
        "__eq__",
        "__ne__",
        "__lt__",
        "__le__",
        "__gt__",
        "__ge__",
        "__bool__",
        "__getitem__",
        "__setitem__",
        "__delitem__",
        "__contains__",
        "__call__",
        "__enter__",
        "__exit__",
        "__hash__",
        "__int__",
        "__float__",
        "__bytes__",
        "__index__",
        "__iter__",
        "__next__",
    }
    with src.open("r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            marker = marker_re.match(line)
            if marker:
                marker_type = marker.group(1).lower()  # file/class/function
                # Toggle block boundaries
                if current_block == marker_type:
                    current_block = None
                    current_symbol = None
                    # closing marker: only keep if we are in class/function and saw used_by
                    continue
                else:
                    current_block = marker_type
                    current_symbol = None
                    # opening marker: defer emission until we see used_by
                    continue

            # Skip everything inside file-level annotation blocks
            if current_block == "file":
                continue

            # Track current symbol name for class/function blocks
            if current_block in {"class", "function"}:
                m_class = class_line_re.match(line)
                m_func = func_line_re.match(line)
                if m_class:
                    current_symbol = m_class.group(1).strip()
                elif m_func:
                    current_symbol = m_func.group(2).strip()

            # Handle used by: keep all, skip dunder symbols and test refs
            m_used = used_by_re.match(line)
            if m_used:
                target_name = current_symbol or ""
                leaf = target_name.split(".")[-1]
                if leaf in magic_skip:
                    continue
                if leaf.startswith("__") and leaf.endswith("__"):
                    continue  # skip used_by for dunder-like symbols
                items = [x.strip() for x in m_used.group(1).split(",") if x.strip()]
                items = [x for x in items if "test" not in x.lower()]
                if not items:
                    continue
                # Emit opening marker + class/function line if we have one to keep
                if current_block in {"class", "function"}:
                    if current_symbol:
                        block_marker = f"# === {current_block.capitalize()} Annotation ===\n"
                        out_lines.append(block_marker)
                        # recreate the class/function line based on last seen symbol
                        if current_block == "class":
                            out_lines.append(f"# class {current_symbol}\n")
                        else:
                            out_lines.append(f"# method {current_symbol}\n")
                    out_lines.append("# used by: " + ", ".join(items) + "\n")
                    # closing marker
                    out_lines.append(f"# === {current_block.capitalize()} Annotation ===\n")
                else:
                    # Fallback: just emit used_by line
                    out_lines.append("# used by: " + ", ".join(items) + "\n")
                continue

            # Drop parent lines entirely
            if parent_re.match(line):
                continue

            if should_drop(line):
                continue
            if current_block in {"class", "function"} and skip_content_re.match(line):
                # drop methods/classes/functions/imports/invokes lists inside class/function blocks
                continue
            # Outside of used_by, we drop all other class/function annotation content
            if current_block in {"class", "function"}:
                continue
            out_lines.append(line)
    with dst.open("w", encoding="utf-8") as fh:
        fh.writelines(out_lines)


def copy_other(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_symlink():
        # Preserve symlinks if any
        target = os.readlink(src)
        if dst.exists():
            dst.unlink()
        os.symlink(target, dst)
        return
    shutil.copy2(src, dst)


def iter_repos(src_root: Path, only: Set[str] | None = None) -> Iterable[Path]:
    for child in sorted(src_root.iterdir()):
        if not child.is_dir():
            continue
        if only and child.name not in only:
            continue
        yield child


def process_repo(src_repo: Path, dst_repo: Path) -> None:
    for dirpath, dirs, files in os.walk(src_repo):
        # prune noisy dirs
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            src = Path(dirpath) / name
            rel = src.relative_to(src_repo)
            dst = dst_repo / rel
            if src.suffix == ".py":
                filter_py_file(src, dst)
            else:
                copy_other(src, dst)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create a passive-only annotated copy (drop invokes/imports/calls) of annotated_repos."
    )
    parser.add_argument("--src", type=Path, default=Path("workspace/swe_bench_lite/annotated_repos"))
    parser.add_argument("--dst", type=Path, default=Path("workspace/swe_bench_lite/annotated_easy"))
    parser.add_argument(
        "--repos",
        nargs="*",
        help="Optional list of repo directory names to process (defaults to all under src).",
    )
    args = parser.parse_args()

    if not args.src.exists():
        parser.error(f"Source directory not found: {args.src}")

    to_process = set(args.repos) if args.repos else None
    args.dst.mkdir(parents=True, exist_ok=True)

    for repo in iter_repos(args.src, to_process):
        dst_repo = args.dst / repo.name
        print(f"[INFO] Processing {repo} -> {dst_repo}")
        process_repo(repo, dst_repo)


if __name__ == "__main__":
    main()
