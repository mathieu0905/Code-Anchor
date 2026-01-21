# LocAgent – GhostTag Localization & Evaluation

> 中文使用说明参见 [README.zh.md](README.zh.md)。

LocAgent implements the GhostTag prompting strategy (explicit call/inherit topology +
optional data-flow annotations) for SWE-bench Lite/Verified. It ships with tooling to
run the agent, collect traces/predictions, and reproduce four research questions (RQ1–RQ4).

---

## Repository Layout

```
.
├── evaluation/                 # evaluation scripts + aggregated outputs
├── predictions/, predictions_annotations/, predictions_annotation_full/
├── outputs/, outputs_annotation/, outputs_annotation_full/ (traces & structured logs)
├── RQ1.md ... RQ4.md           # documentation mixing summaries with raw results
├── scripts/                    # LFR analysis, plotting utilities
├── requirements.txt
└── run_codex.py, swe_bench_codex*.py
```

Dir naming:

| Directory                       | Meaning                                                        |
| --------------------------------| -------------------------------------------------------------- |
| `predictions/`                  | Baseline (original prompt) localization JSONL                 |
| `predictions_annotations/`      | GhostTag basic topology (annotated) results                   |
| `predictions_annotation_full/`  | GhostTag full (topology + data flow) results                  |
| `outputs*/trace/trace_*.jsonl`  | Per-instance traces for LFR / trajectory analysis             |
| `RQ4*/`                         | 10-run repeated evaluations with predictions/structured/traces |

---

## Environment Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

Install `graphviz` (`dot`) if you plan to render navigation trajectories.

---

## Running the Agent

| Mode             | Command example                                               |
| ---------------- | ------------------------------------------------------------- |
| Original prompt  | `python run_codex.py --mode normal --dataset swebenchlite`    |
| Annotated        | `python run_codex.py --mode annotated --dataset swebenchlite` |
| Annotated Full   | `python run_codex.py --mode annotated_full --dataset swebenchlite` |

Annotation flavors:

- **annotated (basic topology)** – inserts `@GhostTag` comments enumerating direct callees, parents (inheritance), sibling modules, and “breadcrumb” hints for cross-file navigation. Typical snippet:
  ```python
  # GhostTag: calls foo.bar.process, inherits BaseHandler, next files: utils.py|router.py
  ```
- **annotated_full** – starts from the basic tags, then adds richer semantics:
  - data-flow edges (definition → use / return value flow)
  - import alias resolution (`from pkg import Obj as Alias` becomes explicit)
  - global state / config propagation (e.g., settings objects, environment variables)
  - control/data dependencies that span helper layers
  This mode is heavier but captures implicit dependencies (configuration, shared state, tensor shapes, etc.).

Batch scripts (`scripts/run_codex_batch*.sh`) demonstrate multi-dataset sweeps. A run
produces predictions under `predictions*/<dataset>/` plus traces under `outputs*/<dataset>/`.

### Building annotated repositories yourself

Everything needed to inject GhostTag annotations is already in this repo; no external
tarball is required. The workflow is:

1. **Clone source repos**  
   - Lite：复用 `workspace/swe_bench_lite/cloned_repos/`（或按需自行 `git clone`）。  
   - Verified：`python scripts/prepare_verified_repos.py --dataset dataset/swe_bence_verified.jsonl --dest-root workspace/swe_bench_verified/repos_by_commit`
2. **Build dependency graphs (.pkl)**  
   ```bash
   python scripts/build_graphs_parallel.py \
       --repo_root workspace/swe_bench_verified/repos_by_commit \
       --output_dir index_data/SWE-bench_Verified/graph_index_v2.3 \
       --metadata_json dataset/swe_bence_verified.jsonl
   ```
3. **Export graph JSON + annotate**（调用 `dependency_graph.annotate_repo_with_graph` 的包装脚本）  
   ```bash
   python scripts/process_repos_serial.py \
       --metadata_json dataset/swe_bence_verified.jsonl \
       --src_root workspace/swe_bench_verified/repos_by_commit \
       --graph_dir index_data/SWE-bench_Verified/graph_index_v2.3 \
       --json_dir index_data/SWE-bench_Verified/graph_index_v2.3_json \
       --dest_root workspace/swe_bench_verified/annotated_repos
   ```
4. **更新 manifest**（`dataset/annotated_repo_pairs.json`）  
   ```bash
   python scripts/build_annotation_path_index.py \
       --output dataset/annotated_repo_pairs.json \
       --repair-annotated \
       --relative
   ```

Use `scripts/report_progress.py` to monitor progress (`cloned -> graph -> json -> annotated`). The same commands work
for Lite by swapping metadata/paths. After these steps, the agent will automatically load annotations from the new directories.

---

## Evaluation Entry Points

### RQ1/RQ2: `evaluation/swe_bench_codex_eval.py`

```
cd evaluation
python swe_bench_codex_eval.py
```

Outputs aggregated file@k/function@k, token usage, avg rounds (see
`evaluation/swe_bench_codex_eval.out` & `evaluation/function_localization_summary_*.md`).

### RQ3 (Navigation)

1. LFR stats:
   ```bash
   python scripts/analyze_navigation.py lfr \
       --group ghost=outputs_annotation/swebenchlite/trace \
       --group base=outputs/swebenchlite/trace \
       --save-csv RQ3/swebenchlite/rq3_lfr.csv
   ```
2. Trajectory visualization:
   ```bash
   python scripts/analyze_navigation.py trajectory \
       --run ghost=outputs_annotation/swebenchlite/trace/trace_<case>.jsonl \
       --run base=outputs/swebenchlite/trace/trace_<case>.jsonl \
       --output outputs/rq3_traj_<case>.dot
   ```
3. Batch plotting: `python scripts/plot_rq3_figs.py --dataset swebenchlite --lfr-csv RQ3/swebenchlite/rq3_lfr.csv`

### RQ4 (Repeated runs)

`evaluation/rq4_eval_summary.json` lists results from 10 repeated runs per mode. Aggregate stats:

```bash
python evaluation/analyze_rq4_statistics.py \
    --summary-json evaluation/rq4_eval_summary.json \
    --out evaluation/rq4_summary.txt
```

---

## RQ Documentation

| File   | Focus                                                         | Data dependency                                    |
| ------ | --------------------------------------------------------------| ---------------------------------------------------|
| `RQ1.md` | Annotated vs Original (Lite + Verified)                     | `evaluation/swe_bench_codex_eval.py`               |
| `RQ2.md` | Annotated vs Annotated_Full (diminishing returns + subset) | same as above + `dataset/*.jsonl` case studies     |
| `RQ3.md` | Navigation metrics/plots                                    | `scripts/analyze_navigation.py`, `scripts/plot_rq3_figs.py` |
| `RQ4.md` | Repeated runs stability/cost                                | `evaluation/rq4_eval_summary.json`, `evaluation/rq4_summary.txt` |

Each RQ mixes narrative and raw snippets (terminal output, JSON extracts) to ease verification.

---

## FAQ

1. **“Path not found”** – ensure `DEFAULT_*_LOCATIONS` in `swe_bench_codex_eval.py` points to the actual `predictions_*` directories.
2. **Graphviz errors** – install `graphviz` and expose `dot`. Otherwise, keep the `.dot` file and render elsewhere.
3. **RQ4 metadata mismatches** – check `RQ4/*/metadata.json` to confirm the same instance sets are used across batches.
4. **API keys / model configs** – managed via `switch_codex_key.py` or environment variables (not provided in repo).

---

## Contributing

- Follow `requirements.txt` and the coding style in `CONTRIBUTING.md`.
- Include reproduction notes (scripts, configs) when adding new evaluation data.
- Run relevant tests (`python -m pytest`) if you modify shared logic.
- Update both English (`README.md`) and Chinese (`README.zh.md`) docs when changing core workflows.

PRs/issues covering new datasets, heuristics for switching “Full” mode, or improved visualizations are welcome!
