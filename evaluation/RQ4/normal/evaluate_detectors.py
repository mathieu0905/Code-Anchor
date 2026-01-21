#!/usr/bin/env python3
"""Evaluate detector quality: precision, coverage, earliness."""
import json
from pathlib import Path
from collections import defaultdict
from typing import Dict, List, Tuple

def load_data():
    """Load divergences, patterns, and pairs."""
    # Load divergences
    divergences = []
    with open('rq4_trace_inefficiency_out/pattern_effi/mining/pair_divergences.jsonl') as f:
        for line in f:
            divergences.append(json.loads(line))

    # Load patterns
    with open('.claude/skills/rq4-trace-inefficiency/handler_pool/handlers.json') as f:
        patterns = json.load(f)

    # Load original pairs
    pairs = []
    with open('rq4_trace_inefficiency_out/comparisons/pairs.jsonl') as f:
        for line in f:
            pairs.append(json.loads(line))

    return divergences, patterns, pairs

def evaluate_detector(pattern: Dict, divergences: List[Dict]) -> Dict:
    """Evaluate a single detector's performance."""
    detector = pattern['detector']
    conditions = detector['conditions']

    true_positives = 0  # Correctly identified high/inefficient side
    false_positives = 0  # Incorrectly flagged low/efficient side
    covered_pairs = set()
    trigger_steps = []

    for div in divergences:
        high_m = div['high_metrics']
        low_m = div['low_metrics']
        t_star = div['t_star']

        # Check if detector would trigger on high side
        high_triggered = check_conditions(high_m, conditions)
        low_triggered = check_conditions(low_m, conditions)

        if high_triggered:
            true_positives += 1
            covered_pairs.add(div['instance_id'])
            trigger_steps.append(t_star)

        if low_triggered:
            false_positives += 1

    precision = true_positives / (true_positives + false_positives) if (true_positives + false_positives) > 0 else 0
    coverage = len(covered_pairs) / len(divergences) if divergences else 0

    # Earliness metrics
    if trigger_steps:
        trigger_steps.sort()
        earliness = {
            "mean": sum(trigger_steps) / len(trigger_steps),
            "median": trigger_steps[len(trigger_steps) // 2],
            "p25": trigger_steps[len(trigger_steps) // 4],
            "p75": trigger_steps[3 * len(trigger_steps) // 4]
        }
    else:
        earliness = {"mean": 0, "median": 0, "p25": 0, "p75": 0}

    return {
        "pattern_id": pattern['pattern_id'],
        "name": pattern['name'],
        "precision": precision,
        "coverage": coverage,
        "true_positives": true_positives,
        "false_positives": false_positives,
        "covered_pairs": len(covered_pairs),
        "earliness": earliness
    }

def check_conditions(metrics: Dict, conditions: Dict) -> bool:
    """Check if metrics satisfy detector conditions."""
    for key, condition in conditions.items():
        if isinstance(condition, dict) and 'operator' in condition:
            value = metrics.get(key, 0)
            threshold = condition['threshold']
            operator = condition['operator']

            if operator == '>=':
                if not (value >= threshold):
                    return False
            elif operator == '>':
                if not (value > threshold):
                    return False
            elif operator == '<':
                if not (value < threshold):
                    return False
            elif operator == '<=':
                if not (value <= threshold):
                    return False
        elif key == 'pattern':
            # Sequence pattern matching would need actual trace
            continue

    return True

def find_evidence_examples(divergences: List[Dict], pattern: Dict, n: int = 3) -> List[Dict]:
    """Find concrete evidence examples for a pattern."""
    detector = pattern['detector']
    conditions = detector['conditions']
    examples = []

    for div in divergences:
        if len(examples) >= n:
            break

        high_m = div['high_metrics']
        if check_conditions(high_m, conditions):
            examples.append({
                "instance_id": div['instance_id'],
                "low_run": div['low_run_id'],
                "high_run": div['high_run_id'],
                "t_star": div['t_star'],
                "pattern_sig": div['pattern_signature'],
                "high_metrics": high_m,
                "low_metrics": div['low_metrics']
            })

    return examples

def main():
    print("Loading data...")
    divergences, patterns, pairs = load_data()
    print(f"Loaded {len(divergences)} divergences, {len(patterns)} patterns, {len(pairs)} pairs")

    print("\nEvaluating detectors...")
    evaluations = []
    for pattern in patterns:
        eval_result = evaluate_detector(pattern, divergences)
        evaluations.append(eval_result)
        print(f"\n{eval_result['pattern_id']}: {eval_result['name']}")
        print(f"  Precision: {eval_result['precision']:.3f}")
        print(f"  Coverage: {eval_result['coverage']:.3f} ({eval_result['covered_pairs']}/{len(divergences)} pairs)")
        print(f"  TP: {eval_result['true_positives']}, FP: {eval_result['false_positives']}")
        print(f"  Earliness: median={eval_result['earliness']['median']}, mean={eval_result['earliness']['mean']:.1f}")

    # Overall coverage
    all_covered = set()
    for eval_result in evaluations:
        # Re-compute to get actual instance IDs
        pattern = next(p for p in patterns if p['pattern_id'] == eval_result['pattern_id'])
        for div in divergences:
            if check_conditions(div['high_metrics'], pattern['detector']['conditions']):
                all_covered.add(div['instance_id'])

    overall_coverage = len(all_covered) / len(divergences) if divergences else 0
    print(f"\n=== Overall Coverage ===")
    print(f"At least one detector covers: {len(all_covered)}/{len(divergences)} pairs ({overall_coverage:.1%})")

    # Export evaluation report
    report_path = Path('rq4_trace_inefficiency_out/pattern_effi/evaluation_report.json')
    with open(report_path, 'w') as f:
        json.dump({
            "evaluations": evaluations,
            "overall_coverage": overall_coverage,
            "total_pairs": len(divergences),
            "covered_pairs": len(all_covered)
        }, f, indent=2)
    print(f"\nWrote evaluation report to {report_path}")

    # Find and export evidence examples for each pattern
    print("\n=== Evidence Examples by Category ===")
    evidence_by_category = defaultdict(list)

    for pattern in patterns:
        examples = find_evidence_examples(divergences, pattern, n=3)
        category = pattern['macro_category']
        evidence_by_category[category].extend(examples[:2])  # 2 per pattern

        print(f"\n{pattern['macro_category']} > {pattern['sub_category']}:")
        for ex in examples[:2]:
            print(f"  - {ex['instance_id']}: {ex['low_run']} vs {ex['high_run']}")
            print(f"    t*={ex['t_star']}, pattern={ex['pattern_sig']}")

    # Export evidence
    evidence_path = Path('rq4_trace_inefficiency_out/pattern_effi/evidence_examples.json')
    with open(evidence_path, 'w') as f:
        json.dump(dict(evidence_by_category), f, indent=2)
    print(f"\nWrote evidence examples to {evidence_path}")

if __name__ == '__main__':
    main()
