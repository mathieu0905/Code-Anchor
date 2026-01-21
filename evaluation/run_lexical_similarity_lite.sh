#!/bin/bash
# Run lexical similarity analysis for SWE-bench Lite

python3 /home/zhihao/hdd/pa4agent/LocAgent/evaluation/compute_lexical_similarity.py \
    --baseline-traces /home/zhihao/hdd/pa4agent/LocAgent/RQ4/normal/count_0/trace \
    --annotated-traces /home/zhihao/hdd/pa4agent/LocAgent/RQ4/annotation/count_0/trace \
    --gt-file /home/zhihao/hdd/pa4agent/LocAgent/dataset/swe_bench_lite_gt_functions.jsonl \
    --repo-base /home/zhihao/hdd/pa4agent/LocAgent/workspace/swe_bench_lite/cloned_repos \
    --output /home/zhihao/hdd/pa4agent/LocAgent/evaluation/lexical_similarity_lite_results.json
