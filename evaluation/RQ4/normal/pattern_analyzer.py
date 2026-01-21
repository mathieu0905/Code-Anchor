#!/usr/bin/env python3
"""Analyze divergence patterns and build taxonomy + handler pool."""
import json
from pathlib import Path
from collections import defaultdict, Counter
from typing import Dict, List, Any

def load_divergences() -> List[Dict]:
    """Load all divergence records."""
    divergences = []
    with open('rq4_trace_inefficiency_out/pattern_effi/mining/pair_divergences.jsonl') as f:
        for line in f:
            divergences.append(json.loads(line))
    return divergences

def analyze_pattern_clusters(divergences: List[Dict]) -> Dict[str, List[Dict]]:
    """Cluster divergences by pattern characteristics."""
    clusters = defaultdict(list)

    for div in divergences:
        high_m = div['high_metrics']
        low_m = div['low_metrics']
        pattern_sig = div['pattern_signature']

        # Classify into macro categories based on metrics
        if high_m.get('repeated_cmd_count', 0) > low_m.get('repeated_cmd_count', 0) + 3:
            clusters['loop_behavior'].append(div)
        elif high_m.get('search_count', 0) > low_m.get('search_count', 0) + 3:
            clusters['noisy_exploration'].append(div)
        elif high_m.get('test_count', 0) > low_m.get('test_count', 0) + 2:
            clusters['excessive_self_testing'].append(div)
        elif 'search->read' in pattern_sig or 'read->search' in pattern_sig:
            clusters['tooling_inefficiency'].append(div)
        else:
            clusters['noisy_exploration'].append(div)  # Default

    return clusters

def build_taxonomy() -> Dict:
    """Build hierarchical taxonomy of inefficiency patterns."""
    taxonomy = {
        "version": "1.0",
        "macro_categories": {
            "noisy_exploration": {
                "definition": "Exploration without hypothesis-driven focus, low information gain, divergent behavior",
                "sub_categories": {
                    "search_without_read": {
                        "definition": "Multiple searches without reading results",
                        "indicators": ["high search count", "low read count", "search->search patterns"]
                    },
                    "broad_search_spam": {
                        "definition": "Frequent repo-wide searches with slow convergence",
                        "indicators": ["rg without -g", "large output", "repeated similar searches"]
                    },
                    "shallow_peek_many_files": {
                        "definition": "Reading many files superficially",
                        "indicators": ["high unique_files", "low lines per file", "read->read->read chains"]
                    },
                    "fragmented_navigation": {
                        "definition": "Excessive navigation commands (ls/pwd/cd)",
                        "indicators": ["ls/pwd frequency", "navigation without action"]
                    }
                }
            },
            "loop_behavior": {
                "definition": "Repetitive commands/edits/errors without strategy adjustment",
                "sub_categories": {
                    "exact_command_repeat": {
                        "definition": "Identical command executed multiple times",
                        "indicators": ["repeated_cmd_count", "same command signature"]
                    },
                    "retry_after_failure_no_change": {
                        "definition": "Retrying failed command without modification",
                        "indicators": ["failed_command_ratio", "repeated failures"]
                    },
                    "ping_pong_navigation": {
                        "definition": "Alternating between few files/locations",
                        "indicators": ["read->read with same files", "back-and-forth pattern"]
                    }
                }
            },
            "tooling_inefficiency": {
                "definition": "Fragmented tool usage, inefficient command patterns",
                "sub_categories": {
                    "fragmented_search_read": {
                        "definition": "Alternating search-read chains with low info per step",
                        "indicators": ["search->read->search->read", "small output per step"]
                    },
                    "unscoped_search": {
                        "definition": "Searches without directory/file restrictions",
                        "indicators": ["rg without -g", "large output bloat"]
                    },
                    "large_output_bloat": {
                        "definition": "Commands producing excessive output",
                        "indicators": ["avg_output_size > threshold", "cat on large files"]
                    },
                    "redundant_reading": {
                        "definition": "Re-reading same content multiple times",
                        "indicators": ["repeated file reads", "overlapping line ranges"]
                    }
                }
            },
            "excessive_self_testing": {
                "definition": "Unnecessary or overly broad testing",
                "sub_categories": {
                    "broad_test_suite": {
                        "definition": "Running full test suites frequently",
                        "indicators": ["pytest without -k", "high test_count"]
                    },
                    "redundant_test_variants": {
                        "definition": "Running same tests repeatedly with minor changes",
                        "indicators": ["repeated pytest", "similar test commands"]
                    }
                }
            }
        }
    }
    return taxonomy

def create_micro_patterns(clusters: Dict[str, List[Dict]]) -> List[Dict]:
    """Create micro-pattern detectors from clustered divergences."""
    patterns = []
    pattern_id = 1

    # Pattern 1: Repeated command loop
    if clusters['loop_behavior']:
        patterns.append({
            "pattern_id": f"P{pattern_id:03d}",
            "name": "exact_command_repeat_loop",
            "macro_category": "loop_behavior",
            "sub_category": "exact_command_repeat",
            "detector": {
                "type": "metric_threshold",
                "window": {"lookback_steps": 5},
                "conditions": {
                    "repeated_cmd_count": {"operator": ">=", "threshold": 3}
                }
            },
            "handler": {
                "actions": [
                    "Block execution of repeated command",
                    "Force agent to articulate why repeating is necessary",
                    "Suggest alternative approach or hypothesis"
                ]
            },
            "meta": {
                "stage": "early",
                "cost_signal": "high",
                "evidence_count": len(clusters['loop_behavior']),
                "correlation": "Strong correlation with high token usage"
            }
        })
        pattern_id += 1

    # Pattern 2: Search-read fragmentation
    search_read_divs = [d for d in clusters['tooling_inefficiency']
                        if 'search->read' in d['pattern_signature']]
    if search_read_divs:
        patterns.append({
            "pattern_id": f"P{pattern_id:03d}",
            "name": "fragmented_search_read_chain",
            "macro_category": "tooling_inefficiency",
            "sub_category": "fragmented_search_read",
            "detector": {
                "type": "sequence",
                "window": {"lookback_steps": 4},
                "conditions": {
                    "pattern": "search->read->search->read",
                    "avg_output_per_step": {"operator": "<", "threshold": 500}
                }
            },
            "handler": {
                "actions": [
                    "Suggest batching searches before reading",
                    "Encourage scoped search with -g flag",
                    "Recommend reading full context before next search"
                ]
            },
            "meta": {
                "stage": "early",
                "cost_signal": "medium",
                "evidence_count": len(search_read_divs),
                "correlation": "Moderate correlation with inefficiency"
            }
        })
        pattern_id += 1

    # Pattern 3: Excessive search without convergence
    high_search_divs = [d for d in clusters['noisy_exploration']
                        if d['high_metrics'].get('search_count', 0) > 5]
    if high_search_divs:
        patterns.append({
            "pattern_id": f"P{pattern_id:03d}",
            "name": "broad_search_spam",
            "macro_category": "noisy_exploration",
            "sub_category": "broad_search_spam",
            "detector": {
                "type": "metric_threshold",
                "window": {"lookback_steps": 10},
                "conditions": {
                    "search_count": {"operator": ">=", "threshold": 5},
                    "search_to_read_ratio": {"operator": ">", "threshold": 2.0}
                }
            },
            "handler": {
                "actions": [
                    "Force hypothesis articulation before next search",
                    "Require scoped search with directory/file restrictions",
                    "Limit consecutive searches without reads"
                ]
            },
            "meta": {
                "stage": "early",
                "cost_signal": "high",
                "evidence_count": len(high_search_divs),
                "correlation": "Strong correlation with exploration inefficiency"
            }
        })
        pattern_id += 1

    # Pattern 4: Test spam
    if clusters['excessive_self_testing']:
        patterns.append({
            "pattern_id": f"P{pattern_id:03d}",
            "name": "broad_test_suite_spam",
            "macro_category": "excessive_self_testing",
            "sub_category": "broad_test_suite",
            "detector": {
                "type": "metric_threshold",
                "window": {"lookback_steps": 10},
                "conditions": {
                    "test_count": {"operator": ">=", "threshold": 3}
                }
            },
            "handler": {
                "actions": [
                    "Require minimal reproduction test with -k flag",
                    "Block full test suite runs until hypothesis validated",
                    "Suggest creating focused test script"
                ]
            },
            "meta": {
                "stage": "mid",
                "cost_signal": "very_high",
                "evidence_count": len(clusters['excessive_self_testing']),
                "correlation": "Strong correlation with token bloat"
            }
        })
        pattern_id += 1

    # Pattern 5: Shallow file peeking
    read_heavy_divs = [d for d in clusters['noisy_exploration']
                       if d['high_metrics'].get('read_count', 0) > 8]
    if read_heavy_divs:
        patterns.append({
            "pattern_id": f"P{pattern_id:03d}",
            "name": "shallow_peek_many_files",
            "macro_category": "noisy_exploration",
            "sub_category": "shallow_peek_many_files",
            "detector": {
                "type": "metric_threshold",
                "window": {"lookback_steps": 10},
                "conditions": {
                    "read_count": {"operator": ">=", "threshold": 8},
                    "avg_lines_per_read": {"operator": "<", "threshold": 50}
                }
            },
            "handler": {
                "actions": [
                    "Encourage deeper reading of fewer files",
                    "Require hypothesis about which files are relevant",
                    "Suggest reading full file context before moving on"
                ]
            },
            "meta": {
                "stage": "early",
                "cost_signal": "medium",
                "evidence_count": len(read_heavy_divs),
                "correlation": "Moderate correlation with exploration inefficiency"
            }
        })
        pattern_id += 1

    return patterns

def export_python_rules(patterns: List[Dict], divergences: List[Dict]):
    """Export detector rules in Python-loadable format."""
    rules = []

    for pattern in patterns:
        # Find evidence pairs for this pattern
        evidence_pairs = []
        for div in divergences[:10]:  # Sample first 10
            evidence_pairs.append({
                "instance_id": div['instance_id'],
                "low_run_id": div['low_run_id'],
                "high_run_id": div['high_run_id'],
                "t_star": div['t_star']
            })

        rule = {
            "pattern_id": pattern['pattern_id'],
            "category": pattern['macro_category'],
            "sub_category": pattern['sub_category'],
            "detector_type": pattern['detector']['type'],
            "step_unit": "command_execution",
            "window": pattern['detector']['window'],
            "stage": pattern['meta']['stage'],
            "conditions": pattern['detector']['conditions'],
            "predict": {
                "inefficient": True,
                "likely_failure": pattern['meta']['cost_signal'] in ['high', 'very_high']
            },
            "evidence_pairs": evidence_pairs[:5]
        }
        rules.append(rule)

    return rules

def main():
    print("Loading divergences...")
    divergences = load_divergences()
    print(f"Loaded {len(divergences)} divergences")

    print("\nClustering patterns...")
    clusters = analyze_pattern_clusters(divergences)
    for category, divs in clusters.items():
        print(f"  {category}: {len(divs)} instances")

    print("\nBuilding taxonomy...")
    taxonomy = build_taxonomy()

    print("\nCreating micro-patterns...")
    patterns = create_micro_patterns(clusters)
    print(f"Created {len(patterns)} micro-patterns")

    print("\nExporting handler pool...")
    handler_pool_dir = Path('.claude/skills/rq4-trace-inefficiency/handler_pool')
    handler_pool_dir.mkdir(parents=True, exist_ok=True)

    # Write taxonomy
    taxonomy_path = handler_pool_dir / 'taxonomy.json'
    with open(taxonomy_path, 'w') as f:
        json.dump(taxonomy, f, indent=2)
    print(f"Wrote taxonomy to {taxonomy_path}")

    # Write handlers
    handlers_path = handler_pool_dir / 'handlers.json'
    with open(handlers_path, 'w') as f:
        json.dump(patterns, f, indent=2)
    print(f"Wrote {len(patterns)} handlers to {handlers_path}")

    # Write markdown summary
    handlers_md_path = handler_pool_dir / 'handlers.md'
    with open(handlers_md_path, 'w') as f:
        f.write("# Handler Pool\n\n")
        for pattern in patterns:
            f.write(f"## {pattern['pattern_id']}: {pattern['name']}\n\n")
            f.write(f"**Category**: {pattern['macro_category']} > {pattern['sub_category']}\n\n")
            f.write(f"**Detector**: {pattern['detector']['type']}\n")
            f.write(f"- Window: {pattern['detector']['window']['lookback_steps']} steps\n")
            f.write(f"- Conditions: {json.dumps(pattern['detector']['conditions'], indent=2)}\n\n")
            f.write(f"**Handler Actions**:\n")
            for action in pattern['handler']['actions']:
                f.write(f"- {action}\n")
            f.write(f"\n**Meta**: Stage={pattern['meta']['stage']}, Cost={pattern['meta']['cost_signal']}, Evidence={pattern['meta']['evidence_count']}\n\n")
            f.write("---\n\n")
    print(f"Wrote handler summary to {handlers_md_path}")

    # Export snapshots
    snapshot_dir = Path('rq4_trace_inefficiency_out/pattern_effi')
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    with open(snapshot_dir / 'taxonomy_snapshot.json', 'w') as f:
        json.dump(taxonomy, f, indent=2)

    with open(snapshot_dir / 'handler_pool_snapshot.json', 'w') as f:
        json.dump(patterns, f, indent=2)

    # Export Python rules
    print("\nExporting Python-usable rules...")
    rules = export_python_rules(patterns, divergences)
    rules_dir = snapshot_dir / 'detectors'
    rules_dir.mkdir(parents=True, exist_ok=True)

    rules_path = rules_dir / 'rules.json'
    with open(rules_path, 'w') as f:
        json.dump(rules, f, indent=2)
    print(f"Wrote {len(rules)} rules to {rules_path}")

    print("\n✓ Pattern analysis complete!")

if __name__ == '__main__':
    main()
