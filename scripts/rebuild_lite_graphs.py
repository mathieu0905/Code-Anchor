"""Rebuild the archived Lite subset from pinned Git commits, one snapshot at a time."""
import argparse
import json
import pickle
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from dependency_graph.build_graph import build_graph
from dependency_graph.export_graph_json import graph_to_json_dict

DATA = Path(__file__).resolve().parents[1] / "dataset"


def inventory():
    rows = json.loads((DATA / "lite.json").read_text())
    by_id = {r["instance_id"]: r for r in rows}
    ids = (DATA / "lite_graph_inventory.txt").read_text().splitlines()
    if len(ids) != len(set(ids)) or len(by_id) != len(rows):
        raise ValueError("Duplicate inventory or manifest ID")
    for name in ids:
        row = by_id[name]
        if not (re.fullmatch(r"[\w.-]+__[\w.-]+-\d+", name)
                and re.fullmatch(r"[\w.-]+/[\w.-]+", row["repo"])
                and re.fullmatch("[0-9a-f]{40}", row["base_commit"])):
            raise ValueError(f"Invalid manifest entry {name}")
        yield row


def snapshot(cache, row, dest):
    repo = row["repo"]
    sha = row["base_commit"]
    mirror = cache / repo.replace("/", "__")
    if not mirror.exists():
        subprocess.run(["git", "init", "--bare", "-q", mirror], check=True)
    git = ["git", "-C", mirror]
    if subprocess.run(git + ["cat-file", "-e", sha + "^{commit}"],
                      stderr=subprocess.DEVNULL).returncode:
        subprocess.run(git + ["fetch", "--depth=1", "https://github.com/" + repo + ".git", sha], check=True)
    subprocess.run(git + ["worktree", "add", "--detach", "-q", dest, sha], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("lite-rebuild"))
    parser.add_argument("--instance", action="append", help="Repeat to select multiple IDs")
    parser.add_argument("--list", action="store_true", help="Validate and list IDs offline")
    parser.add_argument("--global-import", action="store_true")
    args = parser.parse_args()
    rows = list(inventory())
    if args.instance:
        missing = set(args.instance) - {r["instance_id"] for r in rows}
        if missing:
            parser.error(f"Unknown IDs: {sorted(missing)}")
        rows = [r for r in rows if r["instance_id"] in args.instance]
    if args.list:
        for row in rows:
            print(row["instance_id"], row["repo"], row["base_commit"])
        return
    root = args.output.resolve()
    cache = root / "git"
    cache.mkdir(parents=True, exist_ok=True)
    out = root / ("global" if args.global_import else "default")
    out.mkdir(exist_ok=True)
    for row in rows:
        name = row["instance_id"]
        target = out / name
        if target.exists():
            if not all((target / (name + ext)).is_file() for ext in (".json", ".pkl")):
                raise ValueError(f"Incomplete output: {target}")
            continue
        with TemporaryDirectory(dir=root) as tmp:
            src = Path(tmp) / "src"
            snapshot(cache, row, src)
            try:
                graph = build_graph(str(src), global_import=args.global_import)
            finally:
                subprocess.run(["git", "-C", src, "worktree", "remove", "--force", src], check=True)
            data = graph_to_json_dict(graph)
            data["repo_name"] = name
            if not data["statistics"]["node_counts"].get("file"):
                raise ValueError(f"Empty graph for {name}")
            stage = Path(tmp) / "result"
            stage.mkdir()
            (stage / (name + ".pkl")).write_bytes(pickle.dumps(graph))
            (stage / (name + ".json")).write_text(json.dumps(data), encoding="utf-8")
            stage.rename(target)
            print(name, data["statistics"], flush=True)


if __name__ == "__main__":
    main()
