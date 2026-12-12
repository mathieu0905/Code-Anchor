# CodeAnchor

Public artifact for the ISSTA 2026 paper on CodeAnchor. CodeAnchor studies
whether lightweight static structure, inserted as plain-text annotations, can
make LLM code agents more stable and effective on SWE-bench style localization
and repair tasks.

## Try CodeAnchor locally

Build a dependency graph and annotate a small Python project without API keys,
a model, or a benchmark download. Use Python 3.11 and run the following commands.

```bash
git clone https://github.com/mathieu0905/Code-Anchor.git
cd Code-Anchor
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-demo.txt
sh demo.sh
```

The demo compares generated files with the checked-in reference and prints
the output paths. Compare [source](example/source/demo/pricing.py) with
[annotated code](example/annotated/example_demo/pricing.py) or inspect the
[example graph](example/graph.json).

### Annotate your own Python project

Choose a clean source directory and a new destination outside it.

```bash
python -m scripts.annotate_repo /path/to/project /path/to/result
```

Open `result/graph.json` and `result/annotated/`. The annotated copy includes
the source directory's contents, so avoid including large environments or secrets.

See the [annotation guide](docs/annotations.md) for benchmark preparation,
[rebuilding 138 Lite graphs](docs/annotations.md#rebuild-the-138-inventoried-lite-graphs),
and [applying JSONL plans](docs/annotations.md#apply-jsonl-plans-to-python-files).
The [v2 archive](https://github.com/mathieu0905/Code-Anchor/releases/tag/annotations-v2)
remains available as a standalone download.

## What Is Included

```text
.
├── assets/                 # Paper/artifact figures
├── dependency_graph/       # Graph extraction, export and annotation
├── dataset/                # Benchmark manifests and graph inventory
├── example/                # Source, graph, expected annotations and JSONL plans
├── docs/examples/          # Example prompts and usage notes
├── evaluation/             # Metrics, statistical tests, summaries, repair helpers
├── scripts/                # Annotation tools and experiment runners
├── requirements.txt        # Python environment used by the artifact scripts
├── README.md
└── LICENSE
```

The main entry points are:

| File | Purpose |
| --- | --- |
| `scripts/swe_bench_codex.py` | Run one localization task and write structured JSON plus prediction JSONL. |
| `scripts/swe_bench_codex_batch.py` | Dispatch many localization tasks in parallel. |
| `scripts/run_codex.py` | Older patch/localization runner used during the paper experiments. |
| `evaluation/swe_bench_codex_eval.py` | Evaluate localization predictions. |
| `evaluation/analyze_rq4_statistics.py` | Analyze repeated-run stability summaries. |

## Set up agent experiments

```bash
git clone https://github.com/mathieu0905/Code-Anchor.git
cd Code-Anchor
python -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

The runners call the Codex CLI and read the usual authentication/configuration
from your local environment. At minimum, make sure your Codex/OpenAI credentials
are configured before launching new agent runs.

## Run localization experiments

Run one SWE-bench Lite localization instance:

```bash
python scripts/swe_bench_codex.py \
  --dataset swe-bench-lite \
  --split test \
  --index 0 \
  --prompt-mode swebenchlite \
  --no-annotation-mode \
  --save-trace
```

Run the annotated CodeAnchor condition:

```bash
python scripts/swe_bench_codex.py \
  --dataset swe-bench-lite \
  --split test \
  --index 0 \
  --prompt-mode swebenchlite \
  --annotation-mode \
  --prefer-local-annotation \
  --annotation-root auto \
  --save-trace
```

Outputs are written to ignored directories:

```text
outputs*/<dataset>/structured/     # normalized localization JSON
outputs*/<dataset>/trace/          # Codex event traces
predictions*/<dataset>/            # JSONL records for evaluation
```

## Batch Runs

Run a small batch with four workers:

```bash
python scripts/swe_bench_codex_batch.py \
  --dataset swe-bench-lite \
  --split test \
  --prompt-mode swebenchlite \
  --index-range 0:20 \
  --max-workers 4 \
  --annotation-root auto
```

By default, the batch runner skips instances whose prediction files already
exist. Add `--no-skip-existing` to force a rerun.

## CodeAnchor Inputs

The [manifest](dataset/annotated_repo_pairs.json) lists paths and base commits.
Prepare the [annotated worktrees](docs/annotations.md#generate-annotations-for-a-snapshot)
before running the annotated condition. The runner can fall back to an original
checkout when no annotated tree exists. Check the selected path in the run log.

The example prompt in `docs/examples/callgraph_prompt_example.txt` shows how
the callgraph-MCP condition was expressed for one task.

## Evaluation

Evaluate localization outputs:

```bash
python evaluation/swe_bench_codex_eval.py
```

Analyze repeated-run stability:

```bash
python evaluation/analyze_rq4_statistics.py \
  --summary-json evaluation/rq4_eval_summary.json \
  --out evaluation/rq4_summary.txt
```

Run lexical-similarity analysis:

```bash
bash evaluation/run_lexical_similarity_lite.sh
```

Repair submission helpers live in `evaluation/repair/`. They expect generated
prediction files and local SWE-bench/SB-CLI tooling.

## Reproducing Raw Outputs

To regenerate the raw artifacts omitted from git:

1. Install the Python dependencies.
2. Configure Codex/OpenAI credentials.
3. Prepare SWE-bench worktrees or annotated repositories.
4. Run `scripts/swe_bench_codex.py` or `scripts/swe_bench_codex_batch.py`.
5. Re-run the evaluation scripts over the generated `outputs*` and
   `predictions*` directories.

The `.gitignore` keeps regenerated traces, worktrees, predictions, indexes, and
logs out of version control so the release stays small.

## Citation

If you use this artifact, please cite the corresponding ISSTA 2026 paper. The
final BibTeX entry will be added after proceedings metadata is available.
