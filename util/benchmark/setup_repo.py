import argparse
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from datasets import load_dataset

from util.benchmark.git_repo_manager import (
    checkout_commit,
    get_repo_dir_name,
    setup_github_repo,
)

LOGGER = logging.getLogger(__name__)
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LOC_BENCH_CACHE = REPO_ROOT / "workspace" / "loc_bench" / "repos_by_commit"
DEFAULT_SWE_BENCH_COMMIT_CACHE = (
    REPO_ROOT / "workspace" / "swe_bench_lite" / "repos_by_commit"
)
DEFAULT_SWE_BENCH_CLONES = (
    REPO_ROOT / "workspace" / "swe_bench_lite" / "cloned_repos"
)


def load_instances(
    dataset_name: str = "princeton-nlp/SWE-bench_Lite", split: str = "test"
):
    data = load_dataset(dataset_name, split=split)
    return {d["instance_id"]: d for d in data}


def load_instance(
    instance_id: str,
    dataset_name: str = "princeton-nlp/SWE-bench_Lite",
    split: str = "test",
):
    data = load_instances(dataset_name, split=split)
    return data[instance_id]


def _dataset_looks_like_loc_bench(dataset: Optional[str]) -> bool:
    if not dataset:
        return False
    return "loc-bench" in dataset.lower()


def _dataset_looks_like_swe_bench(dataset: Optional[str]) -> bool:
    if not dataset:
        return False
    normalized = dataset.replace("_", "-").lower()
    return "swe-bench" in normalized


def _iter_local_repo_roots(dataset: Optional[str]):
    seen: set[Path] = set()

    for env_var in ("LOC_BENCH_REPO_ROOT", "SWE_BENCH_REPO_ROOT"):
        env_root = os.environ.get(env_var)
        if not env_root:
            continue
        path = Path(env_root)
        if path.exists() and path not in seen:
            seen.add(path)
            yield path

    if _dataset_looks_like_loc_bench(dataset) and DEFAULT_LOC_BENCH_CACHE.exists():
        if DEFAULT_LOC_BENCH_CACHE not in seen:
            seen.add(DEFAULT_LOC_BENCH_CACHE)
            yield DEFAULT_LOC_BENCH_CACHE

    if _dataset_looks_like_swe_bench(dataset):
        for path in (DEFAULT_SWE_BENCH_COMMIT_CACHE, DEFAULT_SWE_BENCH_CLONES):
            if path.exists() and path not in seen:
                seen.add(path)
                yield path


def _resolve_cached_repo(instance_data: dict, root: Path) -> Optional[Path]:
    repo_name = get_repo_dir_name(instance_data["repo"])
    base_commit = (instance_data.get("base_commit") or "").strip()
    instance_id = instance_data.get("instance_id")

    candidates: list[Path] = []
    if instance_id:
        candidates.append(root / instance_id)
        safe_instance = instance_id.replace("/", "__")
        if safe_instance != instance_id:
            candidates.append(root / safe_instance)
        candidates.append(root / f"{repo_name}__{instance_id}")

    if base_commit:
        candidates.append(root / f"{repo_name}__{base_commit}")
        if len(base_commit) >= 12:
            candidates.append(root / f"{repo_name}__{base_commit[:12]}")
        if len(base_commit) >= 10:
            candidates.append(root / f"{repo_name}__{base_commit[:10]}")
        if len(base_commit) >= 7:
            candidates.append(root / f"{repo_name}__{base_commit[:7]}")

    candidates.append(root / repo_name)

    for candidate in candidates:
        if candidate and candidate.is_dir():
            return candidate

    if base_commit:
        prefix = base_commit[:7]
        pattern = f"{repo_name}__{prefix}*"
        for candidate in sorted(root.glob(pattern)):
            if candidate.is_dir():
                return candidate
    return None


def _clone_from_local_cache(
    instance_data: dict,
    repo_base_dir: str,
    dataset: Optional[str],
    prefer_direct: bool = False,
) -> Optional[str]:
    for root in _iter_local_repo_roots(dataset):
        try:
            candidate = _resolve_cached_repo(instance_data, root)
        except Exception as exc:  # pragma: no cover - defensive logging
            LOGGER.warning("Failed to inspect cached repo root %s: %s", root, exc)
            continue
        if not candidate:
            continue

        repo_name = get_repo_dir_name(instance_data["repo"])
        if prefer_direct:
            LOGGER.info("Reusing cached repo in place %s", candidate)
            git_dir = candidate / ".git"
            if git_dir.exists() and _is_git_repository(candidate):
                checkout_commit(candidate, instance_data["base_commit"])
            else:
                LOGGER.info(
                    "Cached repo %s lacks usable Git metadata; assuming snapshot already at %s",
                    candidate,
                    instance_data["base_commit"],
                )
            return str(candidate)

        dest_dir = os.path.join(repo_base_dir, repo_name)
        os.makedirs(repo_base_dir, exist_ok=True)
        if os.path.exists(dest_dir):
            shutil.rmtree(dest_dir)
        LOGGER.info("Reusing cached repo %s -> %s", candidate, dest_dir)
        try:
            shutil.copytree(candidate, dest_dir, symlinks=True)
        except Exception as exc:
            LOGGER.warning(
                "Copying cached repo %s failed: %s; falling back to GitHub",
                candidate,
                exc,
            )
            shutil.rmtree(dest_dir, ignore_errors=True)
            continue
        return dest_dir
    return None


def _is_git_repository(repo_path: str | Path) -> bool:
    try:
        subprocess.run(
            ["git", "-C", str(repo_path), "rev-parse", "--is-inside-work-tree"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return True
    except subprocess.CalledProcessError:
        return False


def setup_repo(
    instance_data: Optional[dict] = None,
    instance_id: str = None,
    repo_base_dir: Optional[str] = None,
    dataset: str = "princeton-nlp/SWE-bench_Lite",
    split: str = "test",
    prefer_direct: bool = False,
) -> str:
    assert (
        instance_data or instance_id
    ), "Either instance_data or instance_id must be provided"
    if not instance_data:
        instance_data = load_instance(instance_id, dataset, split)

    if not repo_base_dir:
        repo_base_dir = os.getenv("REPO_DIR", "/tmp/repos")

    # Try to reuse a locally cached repo snapshot if available.
    local_repo_dir = None
    try:
        local_repo_dir = _clone_from_local_cache(
            instance_data,
            repo_base_dir,
            dataset,
            prefer_direct=prefer_direct,
        )
        if local_repo_dir:
            git_dir = Path(local_repo_dir) / ".git"
            if git_dir.exists() and _is_git_repository(local_repo_dir):
                checkout_commit(local_repo_dir, instance_data["base_commit"])
            else:
                LOGGER.info(
                    "Cached repo %s lacks usable Git metadata; assuming snapshot already at %s",
                    local_repo_dir,
                    instance_data["base_commit"],
                )
            return local_repo_dir
    except subprocess.CalledProcessError as exc:
        LOGGER.warning(
            "Failed to reuse cached repo for %s@%s: %s; falling back to GitHub",
            instance_data.get("repo"),
            instance_data.get("base_commit"),
            exc,
        )
        if local_repo_dir:
            shutil.rmtree(local_repo_dir, ignore_errors=True)

    if dataset == "princeton-nlp/SWE-bench_Lite" and split == "test":
        repo_dir_name = instance_data["repo"].replace("/", "__")
        github_repo_path = f"swe-bench/{repo_dir_name}"
    else:
        github_repo_path = instance_data["repo"]
    return setup_github_repo(
        repo=github_repo_path,
        base_commit=instance_data["base_commit"],
        base_dir=repo_base_dir,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=str, default="princeton-nlp/SWE-bench_Lite")
    parser.add_argument("--split", type=str, default="test")
    parser.add_argument("--repo_base_dir", type=str, default='/tmp/repos')
    parser.add_argument("--eval_n_limit", type=int, default=1)

    args = parser.parse_args()

    swe_bench_data = load_dataset("princeton-nlp/SWE-bench_Lite", split="test")
    if args.eval_n_limit:
        swe_bench_data = swe_bench_data.select(range(args.eval_n_limit))

    for instance in swe_bench_data:
        # repo_base_dir = os.path.join(args.repo_base_dir, instance['instance_id'])
        path = setup_repo(
            instance_data=instance,
            repo_base_dir=args.repo_base_dir,
            dataset=args.dataset,
            split=args.split,
        )
        print(instance['instance_id'], path)
