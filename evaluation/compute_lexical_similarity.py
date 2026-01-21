#!/usr/bin/env python3
"""
Compute lexical similarity between visited files and ground-truth files.

This script analyzes agent trajectories to measure whether agents move toward
ground-truth files based on lexical similarity (TF-IDF cosine similarity),
providing an alternative metric that does not rely on the analysis graph.
"""

import json
import re
import argparse
from pathlib import Path
from collections import defaultdict, Counter
import math
import numpy as np
from typing import List, Dict, Tuple, Set


def extract_visited_files_from_trace(trace_path: Path) -> List[str]:
    """
    Extract the sequence of files visited from a trace file.
    Looks for sed/rg commands that indicate file access.
    """
    visited = []
    with open(trace_path, 'r') as f:
        for line in f:
            try:
                event = json.loads(line)
                if event.get('type') == 'item.completed':
                    item = event.get('item', {})
                    if item.get('type') == 'command_execution':
                        cmd = item.get('command', '')

                        # Extract file from sed command: sed -n "1,220p" django/utils/http.py
                        sed_match = re.search(r'sed\s+-n\s+"[^"]+"\s+([^\s]+)', cmd)
                        if sed_match:
                            filepath = sed_match.group(1)
                            if filepath and not filepath.startswith('-'):
                                visited.append(filepath)
                                continue

                        # Extract file from rg with specific file: rg "pattern" file.py
                        rg_match = re.search(r'rg\s+[^/]+\s+([a-zA-Z_][a-zA-Z0-9_/.-]+\.py)', cmd)
                        if rg_match:
                            filepath = rg_match.group(1)
                            visited.append(filepath)
                            continue

            except json.JSONDecodeError:
                continue

    # Deduplicate while preserving order
    seen = set()
    result = []
    for f in visited:
        if f not in seen:
            seen.add(f)
            result.append(f)
    return result


def read_file_content(repo_path: Path, filepath: str) -> str:
    """Read file content from repository."""
    full_path = repo_path / filepath
    if not full_path.exists():
        return ""
    try:
        with open(full_path, 'r', encoding='utf-8', errors='ignore') as f:
            return f.read()
    except:
        return ""


def tokenize(text: str) -> List[str]:
    """Simple tokenization: split on whitespace and punctuation."""
    # Remove comments and strings to focus on code structure
    text = re.sub(r'#.*', '', text)  # Python comments
    text = re.sub(r'""".*?"""', '', text, flags=re.DOTALL)  # Docstrings
    text = re.sub(r"'''.*?'''", '', text, flags=re.DOTALL)
    text = re.sub(r'"[^"]*"', '', text)  # String literals
    text = re.sub(r"'[^']*'", '', text)

    # Split on non-alphanumeric
    tokens = re.findall(r'\b[a-zA-Z_][a-zA-Z0-9_]*\b', text.lower())
    return tokens


def compute_tfidf_vectors(documents: List[List[str]]) -> List[Dict[str, float]]:
    """Compute TF-IDF vectors for documents."""
    # Compute document frequency
    df = Counter()
    for doc in documents:
        unique_terms = set(doc)
        for term in unique_terms:
            df[term] += 1

    n_docs = len(documents)
    idf = {term: math.log(n_docs / count) for term, count in df.items()}

    # Compute TF-IDF vectors
    vectors = []
    for doc in documents:
        tf = Counter(doc)
        total = len(doc)
        if total == 0:
            vectors.append({})
            continue

        vector = {}
        for term, count in tf.items():
            tf_val = count / total
            tfidf_val = tf_val * idf.get(term, 0)
            if tfidf_val > 0:
                vector[term] = tfidf_val
        vectors.append(vector)

    return vectors


def cosine_similarity(vec1: Dict[str, float], vec2: Dict[str, float]) -> float:
    """Compute cosine similarity between two TF-IDF vectors."""
    if not vec1 or not vec2:
        return 0.0

    # Compute dot product
    common_terms = set(vec1.keys()) & set(vec2.keys())
    dot_product = sum(vec1[term] * vec2[term] for term in common_terms)

    # Compute magnitudes
    mag1 = math.sqrt(sum(v * v for v in vec1.values()))
    mag2 = math.sqrt(sum(v * v for v in vec2.values()))

    if mag1 == 0 or mag2 == 0:
        return 0.0

    return dot_product / (mag1 * mag2)


def compute_lexical_similarity_trajectory(
    visited_files: List[str],
    gt_file: str,
    repo_path: Path
) -> List[float]:
    """
    Compute lexical similarity at each step of the trajectory.
    Returns a list of similarity scores, one per visited file.
    """
    if not visited_files:
        return []

    # Read all file contents
    all_files = visited_files + [gt_file]
    contents = [read_file_content(repo_path, f) for f in all_files]
    tokens = [tokenize(content) for content in contents]

    # Compute TF-IDF vectors
    vectors = compute_tfidf_vectors(tokens)

    # Ground truth vector is the last one
    gt_vector = vectors[-1]

    # Compute similarities
    similarities = []
    for i in range(len(visited_files)):
        sim = cosine_similarity(vectors[i], gt_vector)
        similarities.append(sim)

    return similarities


def analyze_configuration(
    trace_dir: Path,
    gt_file: Path,
    repo_base: Path,
    config_name: str
) -> Dict:
    """Analyze all traces for a configuration."""

    # Load ground truth
    gt_data = {}
    with open(gt_file, 'r') as f:
        for line in f:
            entry = json.loads(line)
            instance_id = entry['instance_id']
            gt_files = entry.get('gt_files', [])
            if gt_files:
                gt_data[instance_id] = gt_files[0]  # Use first GT file

    results = []

    # Process all trace files
    for trace_path in trace_dir.glob('trace_*.jsonl'):
        instance_id = trace_path.stem.replace('trace_', '')

        if instance_id not in gt_data:
            continue

        gt_file = gt_data[instance_id]
        visited_files = extract_visited_files_from_trace(trace_path)

        if not visited_files:
            continue

        # In cloned_repos, directories are named by instance_id
        repo_path = repo_base / instance_id

        if not repo_path.exists():
            continue

        # Compute lexical similarity trajectory
        similarities = compute_lexical_similarity_trajectory(
            visited_files, gt_file, repo_path
        )

        if similarities:
            results.append({
                'instance_id': instance_id,
                'visited_files': visited_files,
                'gt_file': gt_file,
                'similarities': similarities,
                'max_similarity': max(similarities),
                'final_similarity': similarities[-1],
                'avg_similarity': sum(similarities) / len(similarities)
            })

    return {
        'config': config_name,
        'n_tasks': len(results),
        'results': results,
        'avg_max_similarity': np.mean([r['max_similarity'] for r in results]) if results else 0,
        'avg_final_similarity': np.mean([r['final_similarity'] for r in results]) if results else 0,
        'avg_avg_similarity': np.mean([r['avg_similarity'] for r in results]) if results else 0
    }


def main():
    parser = argparse.ArgumentParser(description='Compute lexical similarity metrics')
    parser.add_argument('--baseline-traces', type=Path, required=True,
                       help='Path to baseline trace directory (e.g., RQ4/normal/count_0/trace)')
    parser.add_argument('--annotated-traces', type=Path, required=True,
                       help='Path to annotated trace directory (e.g., RQ4/annotation/count_0/trace)')
    parser.add_argument('--gt-file', type=Path, required=True,
                       help='Path to ground truth JSONL file')
    parser.add_argument('--repo-base', type=Path, required=True,
                       help='Base path to repository workspaces')
    parser.add_argument('--output', type=Path, default=Path('lexical_similarity_results.json'),
                       help='Output JSON file')

    args = parser.parse_args()

    print("Analyzing baseline configuration...")
    baseline_results = analyze_configuration(
        args.baseline_traces,
        args.gt_file,
        args.repo_base,
        'Baseline'
    )

    print("Analyzing annotated configuration...")
    annotated_results = analyze_configuration(
        args.annotated_traces,
        args.gt_file,
        args.repo_base,
        'Annotated'
    )

    # Compute summary
    summary = {
        'baseline': baseline_results,
        'annotated': annotated_results,
        'comparison': {
            'delta_max_similarity': annotated_results['avg_max_similarity'] - baseline_results['avg_max_similarity'],
            'delta_final_similarity': annotated_results['avg_final_similarity'] - baseline_results['avg_final_similarity'],
            'delta_avg_similarity': annotated_results['avg_avg_similarity'] - baseline_results['avg_avg_similarity']
        }
    }

    # Save results
    with open(args.output, 'w') as f:
        json.dump(summary, f, indent=2)

    print(f"\nResults saved to {args.output}")
    print(f"\nSummary:")
    print(f"  Baseline avg max similarity:   {baseline_results['avg_max_similarity']:.4f}")
    print(f"  Annotated avg max similarity:  {annotated_results['avg_max_similarity']:.4f}")
    print(f"  Delta:                         {summary['comparison']['delta_max_similarity']:+.4f}")
    print(f"\n  Baseline avg final similarity:  {baseline_results['avg_final_similarity']:.4f}")
    print(f"  Annotated avg final similarity: {annotated_results['avg_final_similarity']:.4f}")
    print(f"  Delta:                          {summary['comparison']['delta_final_similarity']:+.4f}")


if __name__ == '__main__':
    main()
