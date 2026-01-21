#!/usr/bin/env python3
"""Extract micro-patterns from trace pairs by finding divergence points."""
import json
import re
from pathlib import Path
from collections import defaultdict, Counter
from typing import Dict, List, Tuple, Any

def load_trace(trace_path: str) -> List[Dict]:
    """Load trace from JSONL file."""
    steps = []
    with open(trace_path) as f:
        for line in f:
            steps.append(json.loads(line))
    return steps

def extract_command_steps(trace: List[Dict]) -> List[Dict]:
    """Extract command execution steps with normalized signatures."""
    steps = []
    for entry in trace:
        if entry.get('type') == 'item.completed':
            item = entry.get('item', {})
            if item.get('type') == 'command_execution' and item.get('status') == 'completed':
                cmd = item.get('command', '')
                output = item.get('aggregated_output', '')
                exit_code = item.get('exit_code', 0)

                # Classify tool type
                tool_type = 'other'
                if any(x in cmd for x in ['rg ', 'grep ']):
                    tool_type = 'search'
                elif any(x in cmd for x in ['cat ', 'head ', 'tail ', 'less ', 'sed -n']):
                    tool_type = 'read'
                elif any(x in cmd for x in ['sed ', 'awk ', 'patch ', 'echo >']):
                    tool_type = 'edit'
                elif any(x in cmd for x in ['pytest', 'python -m pytest', 'tox', 'python test']):
                    tool_type = 'test'

                # Normalize command signature
                cmd_sig = re.sub(r'/[^\s]+', '<path>', cmd)
                cmd_sig = re.sub(r'\d+', '<num>', cmd_sig)
                cmd_sig = re.sub(r'"[^"]*"', '<str>', cmd_sig)
                cmd_sig = re.sub(r"'[^']*'", '<str>', cmd_sig)

                steps.append({
                    'tool_type': tool_type,
                    'command': cmd,
                    'command_sig': cmd_sig,
                    'exit_code': exit_code,
                    'output_size': len(output),
                    'output_lines': output.count('\n'),
                    'failed': exit_code != 0
                })
    return steps

def compute_prefix_metrics(steps: List[Dict], t: int) -> Dict:
    """Compute prefix metrics up to step t."""
    prefix = steps[:t+1]
    tool_counts = Counter(s['tool_type'] for s in prefix)

    # Repetition metrics
    cmd_sigs = [s['command_sig'] for s in prefix]
    repeated_cmds = sum(1 for i, sig in enumerate(cmd_sigs) if sig in cmd_sigs[:i])

    # Recent window (last 5 steps)
    window = prefix[-5:] if len(prefix) >= 5 else prefix
    recent_tools = [s['tool_type'] for s in window]
    recent_failed = sum(1 for s in window if s['failed'])

    return {
        'total_steps': len(prefix),
        'search_count': tool_counts.get('search', 0),
        'read_count': tool_counts.get('read', 0),
        'edit_count': tool_counts.get('edit', 0),
        'test_count': tool_counts.get('test', 0),
        'repeated_cmd_count': repeated_cmds,
        'recent_tool_sequence': '->'.join(recent_tools),
        'recent_failed_count': recent_failed,
        'avg_output_size': sum(s['output_size'] for s in prefix) / len(prefix) if prefix else 0
    }

def find_divergence_point(low_steps: List[Dict], high_steps: List[Dict]) -> Tuple[int, Dict]:
    """Find earliest divergence point between two traces."""
    min_len = min(len(low_steps), len(high_steps))

    # Compare prefix metrics at each step
    divergence_scores = []
    for t in range(min_len):
        low_metrics = compute_prefix_metrics(low_steps, t)
        high_metrics = compute_prefix_metrics(high_steps, t)

        # Compute divergence score
        score = 0
        if high_metrics['repeated_cmd_count'] > low_metrics['repeated_cmd_count'] + 2:
            score += 3
        if high_metrics['recent_failed_count'] > low_metrics['recent_failed_count']:
            score += 2
        if high_metrics['search_count'] > low_metrics['search_count'] + 3:
            score += 2
        if high_metrics['test_count'] > low_metrics['test_count'] + 2:
            score += 2

        divergence_scores.append(score)

    # Find first significant divergence
    t_star = 0
    for t, score in enumerate(divergence_scores):
        if score >= 3:
            t_star = t
            break

    # Extract window around t_star
    window_start = max(0, t_star - 3)
    window_end = min(min_len, t_star + 1)

    low_window = low_steps[window_start:window_end]
    high_window = high_steps[window_start:window_end]

    return t_star, {
        'window_start': window_start,
        'window_end': window_end,
        'low_window': low_window,
        'high_window': high_window,
        'low_metrics': compute_prefix_metrics(low_steps, t_star) if t_star < len(low_steps) else {},
        'high_metrics': compute_prefix_metrics(high_steps, t_star) if t_star < len(high_steps) else {}
    }

def main():
    pairs_path = Path('rq4_trace_inefficiency_out/comparisons/pairs.jsonl')
    output_dir = Path('rq4_trace_inefficiency_out/pattern_effi/mining')
    output_dir.mkdir(parents=True, exist_ok=True)

    divergences = []
    pattern_signatures = defaultdict(list)

    print(f"Processing pairs from {pairs_path}...")
    with open(pairs_path) as f:
        for i, line in enumerate(f):
            if i % 100 == 0:
                print(f"  Processed {i} pairs...")

            pair = json.loads(line)
            instance_id = pair['instance_id']

            try:
                low_trace = load_trace(pair['low']['trace_path'])
                high_trace = load_trace(pair['high']['trace_path'])

                low_steps = extract_command_steps(low_trace)
                high_steps = extract_command_steps(high_trace)

                if not low_steps or not high_steps:
                    continue

                t_star, divergence_info = find_divergence_point(low_steps, high_steps)

                # Extract pattern signature from high window
                high_window = divergence_info['high_window']
                pattern_sig = '->'.join(s['tool_type'] for s in high_window)
                pattern_signatures[pattern_sig].append(instance_id)

                divergences.append({
                    'instance_id': instance_id,
                    'low_run_id': pair['low']['run_id'],
                    'high_run_id': pair['high']['run_id'],
                    't_star': t_star,
                    'pattern_signature': pattern_sig,
                    'low_metrics': divergence_info['low_metrics'],
                    'high_metrics': divergence_info['high_metrics'],
                    'window_start': divergence_info['window_start'],
                    'window_end': divergence_info['window_end']
                })
            except Exception as e:
                print(f"  Error processing {instance_id}: {e}")
                continue

    # Write divergences
    divergences_path = output_dir / 'pair_divergences.jsonl'
    with open(divergences_path, 'w') as f:
        for div in divergences:
            f.write(json.dumps(div) + '\n')

    print(f"\nWrote {len(divergences)} divergences to {divergences_path}")

    # Write summary
    summary_path = output_dir / 'divergence_summary.md'
    with open(summary_path, 'w') as f:
        f.write("# Divergence Point Analysis\n\n")
        f.write(f"Total pairs analyzed: {len(divergences)}\n\n")

        if divergences:
            f.write("## t* Distribution\n\n")
            t_stars = [d['t_star'] for d in divergences]
            f.write(f"- Mean: {sum(t_stars)/len(t_stars):.1f}\n")
            f.write(f"- Median: {sorted(t_stars)[len(t_stars)//2]}\n")
            f.write(f"- Min: {min(t_stars)}, Max: {max(t_stars)}\n\n")

            f.write("## Top Pattern Signatures\n\n")
            sorted_patterns = sorted(pattern_signatures.items(), key=lambda x: len(x[1]), reverse=True)
            for pattern, instances in sorted_patterns[:20]:
                f.write(f"- `{pattern}`: {len(instances)} occurrences\n")
        else:
            f.write("No divergences found.\n")

    print(f"Wrote summary to {summary_path}")

if __name__ == '__main__':
    main()
