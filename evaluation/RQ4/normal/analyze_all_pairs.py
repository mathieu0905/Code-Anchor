#!/usr/bin/env python3
"""Enhanced pattern extraction with deeper trace analysis."""
import json
import re
from pathlib import Path
from collections import defaultdict, Counter
from typing import Dict, List, Any

def load_trace(trace_path: str) -> List[Dict]:
    """Load trace from JSONL file."""
    steps = []
    with open(trace_path) as f:
        for line in f:
            steps.append(json.loads(line))
    return steps

def extract_detailed_steps(trace: List[Dict]) -> List[Dict]:
    """Extract detailed command steps with full context."""
    steps = []
    for entry in trace:
        if entry.get('type') == 'item.completed':
            item = entry.get('item', {})
            if item.get('type') == 'command_execution' and item.get('status') == 'completed':
                cmd = item.get('command', '')
                output = item.get('aggregated_output', '')
                exit_code = item.get('exit_code', 0)

                # Extract command components
                cmd_parts = cmd.split()
                base_cmd = cmd_parts[-1] if cmd_parts else ''

                # Detailed tool classification
                tool_type = 'other'
                tool_subtype = 'unknown'

                if 'rg ' in cmd or 'grep ' in cmd:
                    tool_type = 'search'
                    if '-g ' in cmd or '--glob ' in cmd:
                        tool_subtype = 'scoped_search'
                    else:
                        tool_subtype = 'unscoped_search'
                elif 'sed -n' in cmd or 'head ' in cmd or 'tail ' in cmd:
                    tool_type = 'read'
                    tool_subtype = 'partial_read'
                elif 'cat ' in cmd:
                    tool_type = 'read'
                    tool_subtype = 'full_read'
                elif 'ls' in cmd or 'pwd' in cmd or 'cd ' in cmd:
                    tool_type = 'navigation'
                    tool_subtype = 'directory_nav'
                elif 'sed ' in cmd or 'awk ' in cmd or 'patch ' in cmd:
                    tool_type = 'edit'
                    tool_subtype = 'inline_edit'
                elif 'pytest' in cmd or 'python -m pytest' in cmd:
                    tool_type = 'test'
                    if '-k ' in cmd or '::' in cmd:
                        tool_subtype = 'focused_test'
                    else:
                        tool_subtype = 'broad_test'
                elif 'python ' in cmd and '.py' in cmd:
                    tool_type = 'execute'
                    tool_subtype = 'script_run'

                # Normalize command signature
                cmd_sig = re.sub(r'/[^\s]+', '<path>', cmd)
                cmd_sig = re.sub(r'\d+', '<N>', cmd_sig)
                cmd_sig = re.sub(r'"[^"]*"', '<STR>', cmd_sig)
                cmd_sig = re.sub(r"'[^']*'", '<STR>', cmd_sig)

                # Output analysis
                output_lines = output.count('\n')
                output_chars = len(output)
                has_error = exit_code != 0 or 'error' in output.lower() or 'traceback' in output.lower()

                steps.append({
                    'tool_type': tool_type,
                    'tool_subtype': tool_subtype,
                    'command': cmd,
                    'command_sig': cmd_sig,
                    'base_cmd': base_cmd,
                    'exit_code': exit_code,
                    'output_size': output_chars,
                    'output_lines': output_lines,
                    'failed': exit_code != 0,
                    'has_error': has_error,
                    'is_large_output': output_chars > 5000
                })
    return steps

def compute_detailed_metrics(steps: List[Dict], window_size: int = 10) -> Dict:
    """Compute detailed metrics over a window."""
    if not steps:
        return {}

    recent = steps[-window_size:] if len(steps) > window_size else steps

    # Tool usage
    tool_counts = Counter(s['tool_type'] for s in recent)
    subtype_counts = Counter(s['tool_subtype'] for s in recent)

    # Repetition analysis
    cmd_sigs = [s['command_sig'] for s in recent]
    repeated = sum(1 for i, sig in enumerate(cmd_sigs) if sig in cmd_sigs[:i])

    # Sequence patterns
    tool_sequence = '->'.join(s['tool_type'] for s in recent[-5:])

    # Error patterns
    failed_count = sum(1 for s in recent if s['failed'])
    error_count = sum(1 for s in recent if s['has_error'])

    # Output patterns
    large_output_count = sum(1 for s in recent if s['is_large_output'])
    avg_output = sum(s['output_size'] for s in recent) / len(recent)

    # Navigation intensity
    nav_count = sum(1 for s in recent if s['tool_type'] == 'navigation')

    return {
        'total_steps': len(steps),
        'window_size': len(recent),
        'search_count': tool_counts.get('search', 0),
        'read_count': tool_counts.get('read', 0),
        'edit_count': tool_counts.get('edit', 0),
        'test_count': tool_counts.get('test', 0),
        'navigation_count': nav_count,
        'unscoped_search_count': subtype_counts.get('unscoped_search', 0),
        'broad_test_count': subtype_counts.get('broad_test', 0),
        'repeated_cmd_count': repeated,
        'failed_count': failed_count,
        'error_count': error_count,
        'large_output_count': large_output_count,
        'avg_output_size': avg_output,
        'tool_sequence': tool_sequence,
        'search_to_read_ratio': tool_counts.get('search', 0) / max(tool_counts.get('read', 1), 1)
    }

def analyze_all_pairs_deeply():
    """Analyze all pairs with deep trace inspection."""
    pairs_path = Path('rq4_trace_inefficiency_out/comparisons/pairs.jsonl')
    output_dir = Path('rq4_trace_inefficiency_out/pattern_effi/deep_analysis')
    output_dir.mkdir(parents=True, exist_ok=True)

    pattern_signatures = defaultdict(list)
    micro_patterns = []

    print("Deep analysis of all pairs...")
    with open(pairs_path) as f:
        for i, line in enumerate(f):
            if i % 100 == 0:
                print(f"  Processed {i} pairs...")

            pair = json.loads(line)
            instance_id = pair['instance_id']

            try:
                low_trace = load_trace(pair['low']['trace_path'])
                high_trace = load_trace(pair['high']['trace_path'])

                low_steps = extract_detailed_steps(low_trace)
                high_steps = extract_detailed_steps(high_trace)

                if not low_steps or not high_steps:
                    continue

                # Compute metrics at multiple checkpoints
                checkpoints = [5, 10, 15, 20]
                for checkpoint in checkpoints:
                    if len(high_steps) >= checkpoint:
                        low_m = compute_detailed_metrics(low_steps[:checkpoint])
                        high_m = compute_detailed_metrics(high_steps[:checkpoint])

                        # Detect specific patterns
                        patterns_detected = []

                        # Pattern: Excessive navigation
                        if high_m.get('navigation_count', 0) > low_m.get('navigation_count', 0) + 3:
                            patterns_detected.append('excessive_navigation')

                        # Pattern: Unscoped search spam
                        if high_m.get('unscoped_search_count', 0) >= 3:
                            patterns_detected.append('unscoped_search_spam')

                        # Pattern: Command repetition
                        if high_m.get('repeated_cmd_count', 0) >= 3:
                            patterns_detected.append('command_repetition')

                        # Pattern: Large output bloat
                        if high_m.get('large_output_count', 0) >= 2:
                            patterns_detected.append('large_output_bloat')

                        # Pattern: Broad testing
                        if high_m.get('broad_test_count', 0) >= 2:
                            patterns_detected.append('broad_testing')

                        # Pattern: High search-to-read ratio
                        if high_m.get('search_to_read_ratio', 0) > 2.0:
                            patterns_detected.append('search_heavy')

                        # Pattern: Error accumulation
                        if high_m.get('error_count', 0) > low_m.get('error_count', 0) + 2:
                            patterns_detected.append('error_accumulation')

                        # Pattern: Read-heavy exploration
                        if high_m.get('read_count', 0) > low_m.get('read_count', 0) + 5:
                            patterns_detected.append('read_heavy')

                        if patterns_detected:
                            for pattern in patterns_detected:
                                pattern_signatures[pattern].append({
                                    'instance_id': instance_id,
                                    'checkpoint': checkpoint,
                                    'low_run': pair['low']['run_id'],
                                    'high_run': pair['high']['run_id'],
                                    'high_metrics': high_m,
                                    'low_metrics': low_m
                                })

            except Exception as e:
                print(f"  Error processing {instance_id}: {e}")
                continue

    # Write pattern signatures
    signatures_path = output_dir / 'pattern_signatures.json'
    with open(signatures_path, 'w') as f:
        json.dump({k: len(v) for k, v in pattern_signatures.items()}, f, indent=2)

    print(f"\n=== Pattern Signatures Found ===")
    for pattern, instances in sorted(pattern_signatures.items(), key=lambda x: len(x[1]), reverse=True):
        print(f"  {pattern}: {len(instances)} occurrences")

    # Export detailed patterns
    detailed_path = output_dir / 'detailed_patterns.jsonl'
    with open(detailed_path, 'w') as f:
        for pattern, instances in pattern_signatures.items():
            for inst in instances[:10]:  # Sample first 10
                f.write(json.dumps({'pattern': pattern, **inst}) + '\n')

    print(f"\nWrote detailed patterns to {detailed_path}")
    return pattern_signatures

if __name__ == '__main__':
    analyze_all_pairs_deeply()
