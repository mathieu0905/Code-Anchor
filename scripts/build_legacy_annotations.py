#!/usr/bin/env python3
"""Convert annotated_full_repos into legacy annotated_repos by stripping behavior lines."""

from __future__ import annotations

import argparse
import shutil
from collections import Counter
from pathlib import Path
import re
from typing import Iterable

ANNOTATION_MARKERS = {
    "# === File Annotation ===",
    "# === Class Annotation ===",
    "# === Function Annotation ===",
}
BEHAVIOR_RE = re.compile(
    r"#\s*(?:reads|writes|globals|raises|handles|returns|contexts|decorators)\s*:"
)


def strip_behavior_annotations(text: str) -> tuple[str, bool]:
    """Remove behavior lines that only exist in the 'full' annotations."""
    lines = text.splitlines(keepends=True)
    if not lines:
        return text, False

    active_marker: str | None = None
    changed = False
    output: list[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped in ANNOTATION_MARKERS:
            if active_marker == stripped:
                active_marker = None
            else:
                active_marker = stripped
            output.append(line)
            continue

        if active_marker and BEHAVIOR_RE.match(line.lstrip()):
            changed = True
            continue

        output.append(line)

    result = "".join(output)
    return (result, True) if changed and result != text else (text, False)


def copy_file_with_strip(src: Path, dst: Path, stats: Counter) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)

    if src.suffix.lower() == ".py":
        try:
            content = src.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            shutil.copy2(src, dst)
            stats["copied_binary_py"] += 1
            return dst

        stripped, changed = strip_behavior_annotations(content)
        if changed:
            dst.write_text(stripped, encoding="utf-8")
            shutil.copystat(src, dst, follow_symlinks=False)
            stats["stripped_py"] += 1
            return dst

    shutil.copy2(src, dst)
    stats["copied"] += 1
    return dst


def iter_repos(src_root: Path, instances: set[str] | None) -> Iterable[Path]:
    for path in sorted(src_root.iterdir()):
        if not path.is_dir():
            continue
        if instances and path.name not in instances:
            continue
        yield path


def process_repo(src_repo: Path, dest_repo: Path, overwrite: bool) -> Counter:
    stats = Counter()
    if dest_repo.exists():
        if overwrite:
            shutil.rmtree(dest_repo)
        else:
            stats["skipped_existing"] += 1
            return stats

    def _copy(src: str, dst: str):
        return copy_file_with_strip(Path(src), Path(dst), stats)

    shutil.copytree(src_repo, dest_repo, symlinks=True, copy_function=_copy)
    stats["repos_copied"] += 1
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create legacy-style annotated repos from annotated_full_repos."
    )
    parser.add_argument("--src-root", type=Path, required=True, help="Source annotated_full_repos root.")
    parser.add_argument("--dest-root", type=Path, required=True, help="Destination annotated_repos root.")
    parser.add_argument(
        "--instances",
        nargs="+",
        help="Optional list of repo directory names to process (default: all).",
    )
    parser.add_argument("--limit", type=int, help="Process at most N repos.")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite destination repos when they exist.")
    args = parser.parse_args()

    src_root = args.src_root.resolve()
    dest_root = args.dest_root.resolve()
    if not src_root.exists():
        raise FileNotFoundError(f"Source root not found: {src_root}")
    dest_root.mkdir(parents=True, exist_ok=True)

    instances = set(args.instances or [])
    repos = list(iter_repos(src_root, instances if instances else None))
    if args.limit is not None:
        repos = repos[: args.limit]

    overall = Counter()
    for idx, repo in enumerate(repos, 1):
        dest_repo = dest_root / repo.name
        stats = process_repo(repo, dest_repo, overwrite=args.overwrite)
        overall.update(stats)
        if stats.get("repos_copied"):
            print(f"[{idx}/{len(repos)}] copied {repo.name} -> {dest_repo}")
        elif stats.get("skipped_existing"):
            print(f"[{idx}/{len(repos)}] skipped existing {dest_repo}")

    summary = ", ".join(f"{k}={v}" for k, v in sorted(overall.items()))
    print(f"Done. {summary if summary else 'no work performed.'}")


if __name__ == "__main__":
    main()
