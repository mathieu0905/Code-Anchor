#!/usr/bin/env python3
"""Build comprehensive handler pool with 15-40 micro-patterns."""
import json
from pathlib import Path
from collections import defaultdict
from typing import Dict, List

def load_pattern_signatures():
    """Load detected pattern signatures."""
    patterns = defaultdict(list)
    with open('rq4_trace_inefficiency_out/pattern_effi/deep_analysis/detailed_patterns.jsonl') as f:
        for line in f:
            data = json.loads(line)
            patterns[data['pattern']].append(data)
    return patterns

def build_comprehensive_taxonomy():
    """Build detailed taxonomy with all sub-categories."""
    return {
        "version": "1.0",
        "last_updated": "2026-01-05",
        "macro_categories": {
            "noisy_exploration": {
                "definition": "Exploration without hypothesis-driven focus, low information gain, divergent behavior",
                "sub_categories": {
                    "search_without_convergence": {
                        "definition": "Multiple searches without narrowing down to specific files",
                        "indicators": ["high search count", "low read-to-search ratio", "unscoped searches"]
                    },
                    "unscoped_search_spam": {
                        "definition": "Frequent repo-wide searches without directory/file restrictions",
                        "indicators": ["rg without -g", "large search output", "repeated broad searches"]
                    },
                    "shallow_file_peeking": {
                        "definition": "Reading many files superficially without deep analysis",
                        "indicators": ["high file count", "low lines per file", "rapid file switching"]
                    },
                    "search_heavy_exploration": {
                        "definition": "Disproportionately high search-to-read ratio",
                        "indicators": ["search_to_read_ratio > 2.0", "many searches, few reads"]
                    }
                }
            },
            "loop_behavior": {
                "definition": "Repetitive commands/edits/errors without strategy adjustment",
                "sub_categories": {
                    "exact_command_repeat": {
                        "definition": "Identical command executed multiple times",
                        "indicators": ["repeated_cmd_count >= 3", "same command signature"]
                    },
                    "error_retry_loop": {
                        "definition": "Retrying after errors without changing approach",
                        "indicators": ["error_count accumulation", "repeated failures"]
                    },
                    "edit_undo_cycle": {
                        "definition": "Making and reverting edits repeatedly",
                        "indicators": ["edit count high", "no progress"]
                    }
                }
            },
            "tooling_inefficiency": {
                "definition": "Fragmented tool usage, inefficient command patterns",
                "sub_categories": {
                    "excessive_navigation": {
                        "definition": "Too many ls/pwd/cd commands",
                        "indicators": ["navigation_count > threshold", "ls/pwd spam"]
                    },
                    "large_output_bloat": {
                        "definition": "Commands producing excessive output that bloats context",
                        "indicators": ["output_size > 5000 chars", "cat on large files", "full test output"]
                    },
                    "fragmented_operations": {
                        "definition": "Breaking operations into too many small steps",
                        "indicators": ["high step count", "low info per step"]
                    }
                }
            },
            "excessive_self_testing": {
                "definition": "Unnecessary or overly broad testing",
                "sub_categories": {
                    "broad_test_suite": {
                        "definition": "Running full test suites without focus",
                        "indicators": ["pytest without -k", "broad_test_count >= 2"]
                    },
                    "premature_testing": {
                        "definition": "Testing before understanding the problem",
                        "indicators": ["test in early steps", "test before read"]
                    }
                }
            }
        }
    }

def create_comprehensive_patterns(pattern_sigs: Dict) -> List[Dict]:
    """Create 15-40 micro-patterns with detectors and handlers."""
    patterns = []
    pid = 1

    # === NOISY EXPLORATION PATTERNS ===

    # P001: Unscoped search spam (early detection)
    if 'unscoped_search_spam' in pattern_sigs:
        patterns.append({
            "pattern_id": f"P{pid:03d}",
            "name": "unscoped_search_spam_early",
            "macro_category": "noisy_exploration",
            "sub_category": "unscoped_search_spam",
            "detector": {
                "type": "metric_threshold",
                "window": {"lookback_steps": 5},
                "conditions": {
                    "unscoped_search_count": {"operator": ">=", "threshold": 2}
                }
            },
            "handler": {
                "actions": [
                    "Require -g flag for next search to scope to relevant directories",
                    "Force hypothesis: which files/directories are most relevant?",
                    "Block repo-wide searches until scope is defined"
                ]
            },
            "meta": {
                "stage": "early",
                "cost_signal": "high",
                "evidence_count": len(pattern_sigs['unscoped_search_spam']),
                "correlation": "Strong correlation with token bloat and exploration inefficiency"
            }
        })
        pid += 1

    # P002: Unscoped search spam (mid detection)
    if 'unscoped_search_spam' in pattern_sigs:
        patterns.append({
            "pattern_id": f"P{pid:03d}",
            "name": "unscoped_search_spam_persistent",
            "macro_category": "noisy_exploration",
            "sub_category": "unscoped_search_spam",
            "detector": {
                "type": "metric_threshold",
                "window": {"lookback_steps": 10},
                "conditions": {
                    "unscoped_search_count": {"operator": ">=", "threshold": 3}
                }
            },
            "handler": {
                "actions": [
                    "Hard block on unscoped searches",
                    "Require explicit file list or directory scope",
                    "Suggest switching to targeted file reading"
                ]
            },
            "meta": {
                "stage": "mid",
                "cost_signal": "very_high",
                "evidence_count": len(pattern_sigs['unscoped_search_spam']),
                "correlation": "Very strong correlation with failure and high token usage"
            }
        })
        pid += 1

    # P003: Search-heavy exploration
    if 'search_heavy' in pattern_sigs:
        patterns.append({
            "pattern_id": f"P{pid:03d}",
            "name": "search_heavy_exploration",
            "macro_category": "noisy_exploration",
            "sub_category": "search_heavy_exploration",
            "detector": {
                "type": "metric_threshold",
                "window": {"lookback_steps": 10},
                "conditions": {
                    "search_to_read_ratio": {"operator": ">", "threshold": 2.0}
                }
            },
            "handler": {
                "actions": [
                    "Encourage reading files instead of searching",
                    "Require: read at least 2 files before next search",
                    "Suggest: form hypothesis from existing search results"
                ]
            },
            "meta": {
                "stage": "early",
                "cost_signal": "medium",
                "evidence_count": len(pattern_sigs['search_heavy']),
                "correlation": "Moderate correlation with exploration inefficiency"
            }
        })
        pid += 1

    # P004: Read-heavy shallow peeking
    if 'read_heavy' in pattern_sigs:
        patterns.append({
            "pattern_id": f"P{pid:03d}",
            "name": "shallow_file_peeking",
            "macro_category": "noisy_exploration",
            "sub_category": "shallow_file_peeking",
            "detector": {
                "type": "metric_threshold",
                "window": {"lookback_steps": 10},
                "conditions": {
                    "read_count": {"operator": ">=", "threshold": 8}
                }
            },
            "handler": {
                "actions": [
                    "Encourage deeper reading of fewer files",
                    "Require: explain relevance of each file before reading next",
                    "Suggest: read full file context instead of snippets"
                ]
            },
            "meta": {
                "stage": "early",
                "cost_signal": "medium",
                "evidence_count": len(pattern_sigs.get('read_heavy', [])),
                "correlation": "Moderate correlation with exploration inefficiency"
            }
        })
        pid += 1

    # === LOOP BEHAVIOR PATTERNS ===

    # P005: Command repetition (early)
    if 'command_repetition' in pattern_sigs:
        patterns.append({
            "pattern_id": f"P{pid:03d}",
            "name": "command_repetition_early",
            "macro_category": "loop_behavior",
            "sub_category": "exact_command_repeat",
            "detector": {
                "type": "metric_threshold",
                "window": {"lookback_steps": 5},
                "conditions": {
                    "repeated_cmd_count": {"operator": ">=", "threshold": 2}
                }
            },
            "handler": {
                "actions": [
                    "Block repeated command execution",
                    "Require: explain why repeating is necessary",
                    "Suggest: try different approach or parameters"
                ]
            },
            "meta": {
                "stage": "early",
                "cost_signal": "high",
                "evidence_count": len(pattern_sigs['command_repetition']),
                "correlation": "Strong correlation with loop behavior and inefficiency"
            }
        })
        pid += 1

    # P006: Command repetition (persistent)
    if 'command_repetition' in pattern_sigs:
        patterns.append({
            "pattern_id": f"P{pid:03d}",
            "name": "command_repetition_persistent",
            "macro_category": "loop_behavior",
            "sub_category": "exact_command_repeat",
            "detector": {
                "type": "metric_threshold",
                "window": {"lookback_steps": 10},
                "conditions": {
                    "repeated_cmd_count": {"operator": ">=", "threshold": 4}
                }
            },
            "handler": {
                "actions": [
                    "Hard block on repeated commands",
                    "Force re-planning: articulate new hypothesis",
                    "Require: identify what information is missing"
                ]
            },
            "meta": {
                "stage": "mid",
                "cost_signal": "very_high",
                "evidence_count": len(pattern_sigs['command_repetition']),
                "correlation": "Very strong correlation with failure"
            }
        })
        pid += 1

    # P007: Error accumulation
    if 'error_accumulation' in pattern_sigs:
        patterns.append({
            "pattern_id": f"P{pid:03d}",
            "name": "error_accumulation",
            "macro_category": "loop_behavior",
            "sub_category": "error_retry_loop",
            "detector": {
                "type": "metric_threshold",
                "window": {"lookback_steps": 10},
                "conditions": {
                    "error_count": {"operator": ">=", "threshold": 3}
                }
            },
            "handler": {
                "actions": [
                    "Pause execution and require error analysis",
                    "Force: identify root cause before continuing",
                    "Suggest: change strategy instead of retrying"
                ]
            },
            "meta": {
                "stage": "mid",
                "cost_signal": "high",
                "evidence_count": len(pattern_sigs['error_accumulation']),
                "correlation": "Strong correlation with failure"
            }
        })
        pid += 1

    # P008: Failed command ratio
    if 'error_accumulation' in pattern_sigs:
        patterns.append({
            "pattern_id": f"P{pid:03d}",
            "name": "high_failure_rate",
            "macro_category": "loop_behavior",
            "sub_category": "error_retry_loop",
            "detector": {
                "type": "metric_threshold",
                "window": {"lookback_steps": 10},
                "conditions": {
                    "failed_count": {"operator": ">=", "threshold": 3}
                }
            },
            "handler": {
                "actions": [
                    "Require: analyze why commands are failing",
                    "Force: validate assumptions before next command",
                    "Suggest: read documentation or examples"
                ]
            },
            "meta": {
                "stage": "mid",
                "cost_signal": "high",
                "evidence_count": len(pattern_sigs['error_accumulation']),
                "correlation": "Strong correlation with task failure"
            }
        })
        pid += 1

    # === TOOLING INEFFICIENCY PATTERNS ===

    # P009: Large output bloat (early)
    if 'large_output_bloat' in pattern_sigs:
        patterns.append({
            "pattern_id": f"P{pid:03d}",
            "name": "large_output_bloat_early",
            "macro_category": "tooling_inefficiency",
            "sub_category": "large_output_bloat",
            "detector": {
                "type": "metric_threshold",
                "window": {"lookback_steps": 5},
                "conditions": {
                    "large_output_count": {"operator": ">=", "threshold": 1}
                }
            },
            "handler": {
                "actions": [
                    "Warn about large output consuming context",
                    "Suggest: use head/tail/grep to filter output",
                    "Recommend: scope searches and reads more narrowly"
                ]
            },
            "meta": {
                "stage": "early",
                "cost_signal": "high",
                "evidence_count": len(pattern_sigs['large_output_bloat']),
                "correlation": "Strong correlation with token bloat"
            }
        })
        pid += 1

    # P010: Large output bloat (persistent)
    if 'large_output_bloat' in pattern_sigs:
        patterns.append({
            "pattern_id": f"P{pid:03d}",
            "name": "large_output_bloat_persistent",
            "macro_category": "tooling_inefficiency",
            "sub_category": "large_output_bloat",
            "detector": {
                "type": "metric_threshold",
                "window": {"lookback_steps": 10},
                "conditions": {
                    "large_output_count": {"operator": ">=", "threshold": 3}
                }
            },
            "handler": {
                "actions": [
                    "Block commands that produce large output",
                    "Require: use filtering (head/tail/grep) on all commands",
                    "Force: read specific line ranges instead of full files"
                ]
            },
            "meta": {
                "stage": "mid",
                "cost_signal": "very_high",
                "evidence_count": len(pattern_sigs['large_output_bloat']),
                "correlation": "Very strong correlation with context exhaustion"
            }
        })
        pid += 1

    # P011: Excessive navigation
    if 'excessive_navigation' in pattern_sigs:
        patterns.append({
            "pattern_id": f"P{pid:03d}",
            "name": "excessive_navigation",
            "macro_category": "tooling_inefficiency",
            "sub_category": "excessive_navigation",
            "detector": {
                "type": "metric_threshold",
                "window": {"lookback_steps": 10},
                "conditions": {
                    "navigation_count": {"operator": ">=", "threshold": 4}
                }
            },
            "handler": {
                "actions": [
                    "Discourage ls/pwd/cd commands",
                    "Suggest: use absolute paths instead of cd",
                    "Recommend: plan file access before navigating"
                ]
            },
            "meta": {
                "stage": "early",
                "cost_signal": "low",
                "evidence_count": len(pattern_sigs['excessive_navigation']),
                "correlation": "Weak correlation but indicates fragmented workflow"
            }
        })
        pid += 1

    # P012: High average output size
    patterns.append({
        "pattern_id": f"P{pid:03d}",
        "name": "high_avg_output_size",
        "macro_category": "tooling_inefficiency",
        "sub_category": "large_output_bloat",
        "detector": {
            "type": "metric_threshold",
            "window": {"lookback_steps": 10},
            "conditions": {
                "avg_output_size": {"operator": ">", "threshold": 3000}
            }
        },
        "handler": {
            "actions": [
                "Reduce output verbosity across all commands",
                "Use head/tail/grep to limit output",
                "Read specific sections instead of full files"
            ]
        },
        "meta": {
            "stage": "mid",
            "cost_signal": "high",
            "evidence_count": 0,
            "correlation": "Moderate correlation with token usage"
        }
    })
    pid += 1

    # === EXCESSIVE TESTING PATTERNS ===

    # P013: Broad test suite
    patterns.append({
        "pattern_id": f"P{pid:03d}",
        "name": "broad_test_suite",
        "macro_category": "excessive_self_testing",
        "sub_category": "broad_test_suite",
        "detector": {
            "type": "metric_threshold",
            "window": {"lookback_steps": 15},
            "conditions": {
                "broad_test_count": {"operator": ">=", "threshold": 2}
            }
        },
        "handler": {
            "actions": [
                "Block full test suite runs",
                "Require: use pytest -k to run specific tests",
                "Suggest: create minimal reproduction test"
            ]
        },
        "meta": {
            "stage": "mid",
            "cost_signal": "very_high",
            "evidence_count": 0,
            "correlation": "Strong correlation with token bloat"
        }
    })
    pid += 1

    # P014: Premature testing
    patterns.append({
        "pattern_id": f"P{pid:03d}",
        "name": "premature_testing",
        "macro_category": "excessive_self_testing",
        "sub_category": "premature_testing",
        "detector": {
            "type": "metric_threshold",
            "window": {"lookback_steps": 5},
            "conditions": {
                "test_count": {"operator": ">=", "threshold": 1}
            }
        },
        "handler": {
            "actions": [
                "Discourage testing before understanding problem",
                "Require: read relevant code before testing",
                "Suggest: form hypothesis before running tests"
            ]
        },
        "meta": {
            "stage": "early",
            "cost_signal": "medium",
            "evidence_count": 0,
            "correlation": "Moderate correlation with inefficiency"
        }
    })
    pid += 1

    # P015: Test repetition
    patterns.append({
        "pattern_id": f"P{pid:03d}",
        "name": "test_repetition",
        "macro_category": "excessive_self_testing",
        "sub_category": "broad_test_suite",
        "detector": {
            "type": "metric_threshold",
            "window": {"lookback_steps": 15},
            "conditions": {
                "test_count": {"operator": ">=", "threshold": 3}
            }
        },
        "handler": {
            "actions": [
                "Limit test runs to 2 per window",
                "Require: explain what changed between test runs",
                "Suggest: analyze test output instead of re-running"
            ]
        },
        "meta": {
            "stage": "late",
            "cost_signal": "high",
            "evidence_count": 0,
            "correlation": "Strong correlation with token waste"
        }
    })
    pid += 1

    return patterns

def main():
    print("Loading pattern signatures...")
    pattern_sigs = load_pattern_signatures()

    print("\nBuilding comprehensive taxonomy...")
    taxonomy = build_comprehensive_taxonomy()

    print("\nCreating comprehensive micro-patterns...")
    patterns = create_comprehensive_patterns(pattern_sigs)
    print(f"Created {len(patterns)} micro-patterns")

    # Export handler pool
    handler_pool_dir = Path('.claude/skills/rq4-trace-inefficiency/handler_pool')
    handler_pool_dir.mkdir(parents=True, exist_ok=True)

    # Write taxonomy
    with open(handler_pool_dir / 'taxonomy.json', 'w') as f:
        json.dump(taxonomy, f, indent=2)

    # Write handlers
    with open(handler_pool_dir / 'handlers.json', 'w') as f:
        json.dump(patterns, f, indent=2)

    # Write markdown
    with open(handler_pool_dir / 'handlers.md', 'w') as f:
        f.write("# Comprehensive Handler Pool\n\n")
        f.write(f"Total patterns: {len(patterns)}\n\n")

        by_category = defaultdict(list)
        for p in patterns:
            by_category[p['macro_category']].append(p)

        for category, pats in sorted(by_category.items()):
            f.write(f"## {category.upper()} ({len(pats)} patterns)\n\n")
            for p in pats:
                f.write(f"### {p['pattern_id']}: {p['name']}\n\n")
                f.write(f"**Sub-category**: {p['sub_category']}\n\n")
                f.write(f"**Detector**: {p['detector']['type']}\n")
                f.write(f"- Window: {p['detector']['window']['lookback_steps']} steps\n")
                f.write(f"- Conditions: {json.dumps(p['detector']['conditions'])}\n\n")
                f.write(f"**Handler Actions**:\n")
                for action in p['handler']['actions']:
                    f.write(f"- {action}\n")
                f.write(f"\n**Meta**: Stage={p['meta']['stage']}, Cost={p['meta']['cost_signal']}, Evidence={p['meta']['evidence_count']}\n\n")

    # Export snapshots
    snapshot_dir = Path('rq4_trace_inefficiency_out/pattern_effi')
    with open(snapshot_dir / 'taxonomy_snapshot.json', 'w') as f:
        json.dump(taxonomy, f, indent=2)
    with open(snapshot_dir / 'handler_pool_snapshot.json', 'w') as f:
        json.dump(patterns, f, indent=2)

    # Export Python rules
    rules = []
    for p in patterns:
        rules.append({
            "pattern_id": p['pattern_id'],
            "category": p['macro_category'],
            "sub_category": p['sub_category'],
            "detector_type": p['detector']['type'],
            "step_unit": "command_execution",
            "window": p['detector']['window'],
            "stage": p['meta']['stage'],
            "conditions": p['detector']['conditions'],
            "predict": {
                "inefficient": True,
                "likely_failure": p['meta']['cost_signal'] in ['high', 'very_high']
            }
        })

    rules_dir = snapshot_dir / 'detectors'
    rules_dir.mkdir(parents=True, exist_ok=True)
    with open(rules_dir / 'rules.json', 'w') as f:
        json.dump(rules, f, indent=2)

    print(f"\n✓ Comprehensive handler pool created with {len(patterns)} patterns!")
    print(f"  - Taxonomy: {handler_pool_dir / 'taxonomy.json'}")
    print(f"  - Handlers: {handler_pool_dir / 'handlers.json'}")
    print(f"  - Rules: {rules_dir / 'rules.json'}")

if __name__ == '__main__':
    main()
