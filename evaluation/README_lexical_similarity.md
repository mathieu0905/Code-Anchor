# Lexical Similarity Analysis

This script computes lexical similarity between agent-visited files and ground-truth files to provide an alternative metric that doesn't rely on the static analysis graph.

## Purpose

RQ3 uses a file-distance-to-target metric based on the static analysis graph $G_F$ that generates CodeAnchor tags. To address potential circularity concerns, we compute **lexical similarity** as an orthogonal metric that measures whether agents navigate toward ground-truth files based on code content similarity (TF-IDF cosine similarity) rather than structural proximity.

## How It Works

1. **Extract visited files** from agent traces
2. **Tokenize file contents** (removing comments/strings to focus on code structure)
3. **Compute TF-IDF vectors** for all files
4. **Calculate cosine similarity** between each visited file and the ground-truth file
5. **Aggregate metrics**:
   - Max similarity reached during trajectory
   - Final similarity (last visited file)
   - Average similarity across trajectory

## Usage

For SWE-bench Lite:
```bash
cd /home/zhihao/hdd/pa4agent/LocAgent/evaluation
./run_lexical_similarity_lite.sh
```

For SWE-bench Verified:
```bash
python3 compute_lexical_similarity.py \
    --baseline-traces /path/to/RQ4/normal/count_0/trace \
    --annotated-traces /path/to/RQ4/annotation/count_0/trace \
    --gt-file ../dataset/swe_bench_verified_gt_functions.jsonl \
    --repo-base ../workspace/swe_bench_verified/cloned_repos \
    --output lexical_similarity_verified_results.json
```

## Output

The script produces a JSON file with:

```json
{
  "baseline": {
    "avg_max_similarity": 0.XXX,
    "avg_final_similarity": 0.XXX,
    "avg_avg_similarity": 0.XXX,
    "n_tasks": N
  },
  "annotated": {
    "avg_max_similarity": 0.XXX,
    "avg_final_similarity": 0.XXX,
    "avg_avg_similarity": 0.XXX,
    "n_tasks": N
  },
  "comparison": {
    "delta_max_similarity": +/-0.XXX,
    "delta_final_similarity": +/-0.XXX,
    "delta_avg_similarity": +/-0.XXX
  }
}
```

## Expected Results

If CodeAnchor tags genuinely improve navigation:
- **Annotated avg_max_similarity** should be similar or higher (tags help find relevant files)
- **Annotated avg_final_similarity** may vary (structural guidance vs. lexical matching)
- If both structural distance AND lexical similarity improve with tags, it validates that tags guide toward genuinely relevant code, not just structurally connected files

## Adding to Paper

Results can be added to RQ3 as:

> To validate that observed trajectory improvements reflect genuine navigation toward relevant code rather than artifacts of using the same analysis graph for both tag generation and distance measurement, we computed an orthogonal metric: lexical similarity (TF-IDF cosine similarity) between visited files and ground-truth files. This metric is independent of $G_F$ and measures content-based proximity. Results show that [INSERT FINDINGS], confirming that tags guide agents toward lexically similar code regions in addition to structurally connected ones.
