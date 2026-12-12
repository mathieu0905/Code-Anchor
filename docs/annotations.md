# CodeAnchor annotation guide

Run commands from the repository root after the [local setup](../README.md#try-codeanchor-locally).
The v2.3 graph builder incorporates work from [LocAgent](https://github.com/gersteinlab/LocAgent).
See [LICENSE](../LICENSE). Only load pickle files from trusted sources.

## Generate annotations for a snapshot

Use a disposable copy of the source at the desired revision under snapshots/INSTANCE_ID. Each record in the metadata JSON array needs instance_id and repo (owner/name). For benchmark tasks include base_commit. For example, place one SWE-bench Lite checkout under snapshots/ with its exact instance ID and save its corresponding record from dataset/lite.json as a one-element array in one.json.

```sh
python -m scripts.process_repos_serial --metadata_json one.json \
  --src_root snapshots --skip_checkout --graph_dir run/pickle \
  --json_dir run/graphs --dest_root workspace/swe_bench_lite/annotated_full_repos
```

With base_commit the output folder is INSTANCE_ID__FIRST7SHA. The command trusts the supplied revision. Without --skip_checkout the historical script can force a Git checkout. Use fresh output directories to avoid stale caches or destructive overwrites. For independent trials start from the same clean base. For a sequential study we recommend rebuilding from the actual unannotated code after each change, preserving the agent's edits in a separate snapshot. This is a suggested extension, not a verified historical checkpoint protocol.

The public swe_bench_codex.py runner distinguishes full, legacy and easy trees. Use --annotation-mode --prefer-local-annotation --annotation-root full with the full tree in the runner's workspace for the corresponding dataset. The default root is legacy. See scripts/build_legacy_annotations.py for removing behavior fields and scripts/build_annotated_easy.py for further filtering. Use python -m scripts.build_graphs_parallel --help for parallel construction and python -m scripts.build_annotation_path_index --help for indexing existing trees. The optional prepare_verified_repos.py consumes JSONL, unlike the serial builder.

## What the code represents

* dependency_graph/build_graph.py uses Python ast and NetworkX. It records contains, inherits, invokes and imports, with heuristic call resolution. An invokes edge points from caller to candidate callee. Multiple candidates can match. Behavior fields such as attribute reads and writes are node metadata.
* dependency_graph/annotate_repo_with_graph.py inserts file summaries near the top and symbol blocks before decorators or definitions. In symbol blocks, incoming callers (used by) take precedence over outgoing calls (invokes). The renderer has no explicit fixed top-k relation limit. See gather_file_facts, build_annotation_text and build_symbol_block for exact selection and formatting.
* This path directly renders graph JSON. It does not require llm_comments.jsonl, relations_scalpel.jsonl or apply_annotation_plans.py from the older run_codex.py path. The original JSONL files and historical plan applier are unavailable. This edition provides a compatible reimplementation and synthetic examples below. We have not verified a separate PyCG patch, data-flow or configuration extractor, or equivalence to every reported run.
* dataset/annotated_repo_pairs.json contains 300 SWE-bench Lite and 559 Loc-bench mappings with relative paths. dataset/lite.json is the Lite subset. dataset/lite_graph_inventory.txt lists the 138 Lite IDs found in the archived graph directory. These are inventories only. No benchmark checkouts, binary graph caches, or agent traces are bundled.

## Apply JSONL plans to Python files

This separate compatibility path reconstructs the input format from surviving documentation and example records. It does not recreate the original generator or establish that the original renderer produced identical text.

```sh
cp -R example/source/demo plan-demo
python scripts/apply_annotation_plans.py --dest plan-demo --inputs example/plans/*.jsonl --dry-run
python scripts/apply_annotation_plans.py --dest plan-demo --inputs example/plans/*.jsonl
python -m unittest discover -s tests -p '*_test.py'
```

Each JSONL record names a relative file_path. semantic.file.comment and semantic.functions[].comment contain text. Identify symbols with name or qualname_hint such as Class.method. relations.file contains lists of strings. relations.functions[] uses qualname and list fields such as calls, called_by and called_by_tests. Use `<module>` for module-level calls. The applier preserves the supplied relation directions and applies no additional top-k filtering.

Use clean, disposable worktrees. Supply all plans together on every invocation. For each referenced file the tool replaces its own paired CodeAnchor Plan Annotation comment blocks. It rejects symlinks, unknown or ambiguous targets, and malformed records before writing. Each changed file is replaced atomically. This is not a transaction across files.

The older runner `scripts/run_codex.py` reads ANNOTATION_ROOT/INSTANCE_ID/{llm_comments,relations_scalpel}.jsonl in annotation mode. ANNOTATION_ROOT defaults to annotation. Use the graph workflow above for v2.3 JSON.

## Rebuild the 138 inventoried Lite graphs

Install requirements-demo.txt and Git. Run from the repository root. Only the first command is offline.

```sh
python -m scripts.rebuild_lite_graphs --list
python -m scripts.rebuild_lite_graphs --instance django__django-10914
python -m scripts.rebuild_lite_graphs
```

The script fetches pinned Git commits from GitHub, creates temporary detached worktrees, then saves JSON and pickle files under lite-rebuild/default/INSTANCE_ID/. It keeps Git objects for reuse. Rerunning skips completed directories. Supply a new --output directory for a fresh build. Set GRAPH_PROGRESS=1 for detailed progress. The optional --global-import mode uses a separate output directory.

The inventory contains 6 Astropy, 114 Django and 18 Matplotlib tasks. We validated the 138 ID-to-commit mappings offline and rebuilt django__django-10914 from e7fd69d051eaa67cb17f172a39b57253e9cb831a. The default uses the released builder's global_import=False. Exact equivalence with all archived binary caches has not been verified.
