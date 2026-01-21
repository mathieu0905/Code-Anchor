#!/usr/bin/env python3
"""Compare pairs and identify divergence patterns for inefficiency detection."""
import json
import os
import re
from collections import Counter

def load_trace(trace_path):
    """Load trace from jsonl file."""
    steps = []
    if not os.path.exists(trace_path):
        return steps
    with open(trace_path) as f:
        for line in f:
            try:
                steps.append(json.loads(line))
            except:
                pass
    return steps

def classify_command(cmd):
    """Classify command into tool category."""
    if not cmd:
        return "other"
    # Extract actual command from wrapper
    match = re.search(r"bash -lc ['\"](.+?)['\"]", cmd)
    if match:
        cmd = match.group(1)
    cmd_lower = cmd.lower()
    
    if any(x in cmd_lower for x in ['rg ', 'grep ', 'find ', ' ag ', 'ack ', 'ripgrep']):
        return "search"
    if any(x in cmd_lower for x in ['cat ', 'head ', 'tail ', 'less ', 'more ', 'view ', 'bat ']):
        return "read"
    if any(x in cmd_lower for x in ['sed ', 'awk ', 'patch ']):
        return "edit"
    if any(x in cmd_lower for x in ['pytest', 'python -m pytest', 'tox ', 'unittest', 'nose']):
        return "test"
    if any(x in cmd_lower for x in ['ls', 'pwd', 'cd ', 'tree ', 'dir ']):
        return "nav"
    if 'python' in cmd_lower:
        return "python"
    return "other"

def extract_steps(trace):
    """Extract command execution steps from trace."""
    steps = []
    for event in trace:
        # Handle item.completed events with command_execution
        if event.get('type') == 'item.completed':
            item = event.get('item', {})
            if item.get('type') == 'command_execution' and item.get('status') == 'completed':
                cmd = item.get('command', '')
                exit_code = item.get('exit_code', 0)
                output = item.get('aggregated_output', '')
                output_size = len(output) if output else 0
                steps.append({
                    'command': cmd,
                    'category': classify_command(cmd),
                    'exit_code': exit_code,
                    'output_size': output_size,
                    'failed': exit_code != 0 if exit_code is not None else False,
                    'output_preview': output[:200] if output else ''
                })
    return steps

def compute_prefix_metrics(steps, t):
    """Compute prefix metrics up to step t."""
    prefix = steps[:t+1]
    if not prefix:
        return {}
    
    categories = [s['category'] for s in prefix]
    cat_counts = Counter(categories)
    
    # Repeated commands
    cmds = [s['command'] for s in prefix]
    repeated = sum(1 for i, c in enumerate(cmds) if c in cmds[:i])
    
    # Failed commands
    failed = sum(1 for s in prefix if s['failed'])
    
    # Recent sequence (last 4)
    recent_seq = '->'.join(categories[-4:]) if len(categories) >= 4 else '->'.join(categories)
    
    # Output size
    total_output = sum(s['output_size'] for s in prefix)
    avg_output = total_output / len(prefix) if prefix else 0
    
    return {
        'total_steps': len(prefix),
        'search_count': cat_counts.get('search', 0),
        'read_count': cat_counts.get('read', 0),
        'edit_count': cat_counts.get('edit', 0),
        'test_count': cat_counts.get('test', 0),
        'nav_count': cat_counts.get('nav', 0),
        'python_count': cat_counts.get('python', 0),
        'other_count': cat_counts.get('other', 0),
        'repeated_cmd_count': repeated,
        'failed_count': failed,
        'recent_sequence': recent_seq,
        'total_output_size': total_output,
        'avg_output_size': avg_output
    }

def find_divergence(low_steps, high_steps):
    """Find earliest divergence point between two traces."""
    if not low_steps or not high_steps:
        return 0, "empty_trace"
    
    min_len = min(len(low_steps), len(high_steps))
    t_star = 0
    divergence_type = "length_diff"
    
    for t in range(min_len):
        low_m = compute_prefix_metrics(low_steps, t)
        high_m = compute_prefix_metrics(high_steps, t)
        
        # Check for divergence signals
        # 1. High trace has more repeated commands
        if high_m.get('repeated_cmd_count', 0) > low_m.get('repeated_cmd_count', 0) + 1:
            t_star = t
            divergence_type = "repeated_commands"
            break
        
        # 2. High trace has more failures
        if high_m.get('failed_count', 0) > low_m.get('failed_count', 0) + 1:
            t_star = t
            divergence_type = "more_failures"
            break
        
        # 3. High trace has much more output (context bloat)
        if high_m.get('total_output_size', 0) > low_m.get('total_output_size', 0) * 2 and t > 2:
            t_star = t
            divergence_type = "output_bloat"
            break
        
        # 4. Different tool usage patterns
        if t > 2:
            low_search_ratio = low_m.get('search_count', 0) / max(1, low_m.get('total_steps', 1))
            high_search_ratio = high_m.get('search_count', 0) / max(1, high_m.get('total_steps', 1))
            if high_search_ratio > low_search_ratio + 0.3:
                t_star = t
                divergence_type = "excessive_search"
                break
            
            # 5. More navigation in high trace
            low_nav_ratio = low_m.get('nav_count', 0) / max(1, low_m.get('total_steps', 1))
            high_nav_ratio = high_m.get('nav_count', 0) / max(1, high_m.get('total_steps', 1))
            if high_nav_ratio > low_nav_ratio + 0.2:
                t_star = t
                divergence_type = "excessive_navigation"
                break
    
    return t_star, divergence_type

def identify_patterns(low_steps, high_steps, t_star):
    """Identify inefficiency patterns around divergence point."""
    patterns = []
    
    if not high_steps:
        return patterns, "empty_trace"
    
    window_start = max(0, t_star - 2)
    window_end = min(len(high_steps), t_star + 5)
    window = high_steps[window_start:window_end]
    
    if not window:
        return patterns, "no_window"
    
    categories = [s['category'] for s in window]
    commands = [s['command'] for s in window]
    
    # Pattern 1: Repeated commands (loop_behavior)
    cmd_counts = Counter(commands)
    for cmd, count in cmd_counts.items():
        if count >= 2 and cmd:
            patterns.append({
                'macro_category': 'loop_behavior',
                'sub_category': 'exact_command_repeat',
                'evidence': f"Command repeated {count} times: {cmd[:80]}..."
            })
            break
    
    # Pattern 2: Search without read (noisy_exploration)
    for i in range(len(categories) - 1):
        if categories[i] == 'search' and categories[i+1] == 'search':
            patterns.append({
                'macro_category': 'noisy_exploration',
                'sub_category': 'search_without_read',
                'evidence': "Consecutive searches without reading results"
            })
            break
    
    # Pattern 3: Fragmented navigation (tooling_inefficiency)
    nav_count = sum(1 for c in categories if c == 'nav')
    if nav_count >= 2:
        patterns.append({
            'macro_category': 'tooling_inefficiency',
            'sub_category': 'fragmented_navigation',
            'evidence': f"{nav_count} navigation commands in window"
        })
    
    # Pattern 4: Large output (tooling_inefficiency)
    large_outputs = [s for s in window if s['output_size'] > 5000]
    if large_outputs:
        patterns.append({
            'macro_category': 'tooling_inefficiency',
            'sub_category': 'large_output_bloat',
            'evidence': f"{len(large_outputs)} commands with >5k output"
        })
    
    # Pattern 5: Test spam (excessive_self_testing)
    test_count = sum(1 for c in categories if c == 'test')
    if test_count >= 2:
        patterns.append({
            'macro_category': 'excessive_self_testing',
            'sub_category': 'redundant_test_variants',
            'evidence': f"{test_count} test commands in window"
        })
    
    # Pattern 6: Failed commands without strategy change
    failed_indices = [i for i, s in enumerate(window) if s['failed']]
    if len(failed_indices) >= 2:
        patterns.append({
            'macro_category': 'loop_behavior',
            'sub_category': 'retry_after_failure_no_change',
            'evidence': f"{len(failed_indices)} failed commands"
        })
    
    # Pattern 7: Python script spam
    python_count = sum(1 for c in categories if c == 'python')
    if python_count >= 3:
        patterns.append({
            'macro_category': 'noisy_exploration',
            'sub_category': 'probe_script_spam',
            'evidence': f"{python_count} python commands in window"
        })
    
    # Determine primary pattern
    if patterns:
        primary = patterns[0]['sub_category']
    elif len(high_steps) > len(low_steps) * 1.5:
        primary = 'longer_trace'
    else:
        primary = 'subtle_diff'
    
    return patterns, primary

def analyze_pair(pair):
    """Analyze a single pair and return comparison result."""
    low_trace = load_trace(pair['low']['trace_path'])
    high_trace = load_trace(pair['high']['trace_path'])
    
    low_steps = extract_steps(low_trace)
    high_steps = extract_steps(high_trace)
    
    t_star, divergence_type = find_divergence(low_steps, high_steps)
    patterns, primary_pattern = identify_patterns(low_steps, high_steps, t_star)
    
    low_metrics = compute_prefix_metrics(low_steps, min(t_star, len(low_steps)-1) if low_steps else 0)
    high_metrics = compute_prefix_metrics(high_steps, min(t_star, len(high_steps)-1) if high_steps else 0)
    
    return {
        'instance_id': pair['instance_id'],
        'low_run_id': pair['low']['run_id'],
        'high_run_id': pair['high']['run_id'],
        'token_ratio': pair.get('token_ratio', 0),
        'low_tokens': pair['low'].get('total_tokens', 0),
        'high_tokens': pair['high'].get('total_tokens', 0),
        't_star': t_star,
        'divergence_type': divergence_type,
        'primary_pattern': primary_pattern,
        'patterns': patterns,
        'low_metrics': low_metrics,
        'high_metrics': high_metrics,
        'low_total_steps': len(low_steps),
        'high_total_steps': len(high_steps),
        'delta': pair.get('delta_high_minus_low', {})
    }

def main():
    pairs_file = '/home/zhihao/hdd/pa4agent/LocAgent/RQ4/normal/rq4_trace_inefficiency_out/comparisons/pairs.jsonl'
    output_file = '/home/zhihao/hdd/pa4agent/LocAgent/RQ4/normal/compare.jsonl'
    
    # Clear and rewrite
    pairs = []
    with open(pairs_file) as f:
        for line in f:
            pairs.append(json.loads(line))
    
    print(f"Total pairs: {len(pairs)}")
    
    # Analyze all pairs
    with open(output_file, 'w') as out:
        for i, pair in enumerate(pairs):
            result = analyze_pair(pair)
            out.write(json.dumps(result) + '\n')
            
            if (i + 1) % 100 == 0:
                print(f"Analyzed {i+1} pairs...")
    
    print(f"Done! Analyzed {len(pairs)} pairs.")

if __name__ == '__main__':
    main()
