from __future__ import annotations

import json
import math
import statistics
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

RuleValue = Union[int, float, bool, str]


@dataclass(frozen=True)
class SimpleRule:
    name: str
    feature: str
    op: str
    threshold: RuleValue
    description: str
    support: int
    true_positives: int
    precision: float
    recall: float


def _quantile(values: Sequence[float], q: float) -> float:
    if not values:
        return 0.0
    q = max(0.0, min(1.0, float(q)))
    sorted_vals = sorted(values)
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    idx = int(round(q * (len(sorted_vals) - 1)))
    return float(sorted_vals[max(0, min(idx, len(sorted_vals) - 1))])


def _rule_holds(feature_value: Any, op: str, threshold: RuleValue) -> bool:
    if op == "==":
        return feature_value == threshold
    if op == ">":
        try:
            return float(feature_value) > float(threshold)  # type: ignore[arg-type]
        except Exception:
            return False
    if op == ">=":
        try:
            return float(feature_value) >= float(threshold)  # type: ignore[arg-type]
        except Exception:
            return False
    raise ValueError(f"Unsupported op: {op}")


def _candidate_thresholds(values: List[float], *, extra: Sequence[float]) -> List[float]:
    if not values:
        return []
    uniq = sorted(set(float(v) for v in values))
    if len(uniq) == 1:
        return uniq
    qs = [_quantile(values, q) for q in (0.5, 0.75, 0.9, 0.95)]
    candidates = list(qs) + list(extra)
    snapped: List[float] = []
    for t in candidates:
        closest = min(uniq, key=lambda x: abs(x - t))
        snapped.append(closest)
    return sorted(set(snapped))


def learn_simple_rules(
    rows: List[Dict[str, Any]],
    *,
    positive_predicate: Callable[[Dict[str, Any]], bool],
    exclude_features: Optional[Sequence[str]] = None,
    max_rules: int = 12,
    min_support: int = 15,
    min_precision: float = 0.75,
) -> List[SimpleRule]:
    if not rows:
        return []

    positives = [i for i, r in enumerate(rows) if bool(positive_predicate(r))]
    if not positives:
        return []
    pos_set = set(positives)

    numeric_features = [
        "rounds",
        "commands",
        "failed_commands",
        "unique_files_viewed",
        "lines_viewed_total",
        "reasoning_chars",
        "command_output_chars_total",
        "command_output_lines_total",
        "rg_calls",
        "rg_zero_hit_calls",
        "rg_output_lines_total",
        "python_calls",
        "failed_command_ratio",
        "repeated_command_ratio",
        "rg_zero_hit_ratio",
        "ratio_to_best",
    ]
    excluded = set(exclude_features or [])
    numeric_features = [f for f in numeric_features if f not in excluded]

    feature_values: Dict[str, List[float]] = {}
    for feat in numeric_features:
        vals: List[float] = []
        for r in rows:
            v = r.get(feat)
            if isinstance(v, (int, float)) and not math.isnan(float(v)):
                vals.append(float(v))
        if vals:
            feature_values[feat] = vals

    extras_by_feat: Dict[str, List[float]] = {
        "failed_commands": [1, 2, 5, 10],
        "commands": [10, 20, 40, 80],
        "rounds": [20, 40, 60],
        "unique_files_viewed": [5, 10, 20],
        "lines_viewed_total": [500, 1000, 2000],
        "command_output_chars_total": [50_000, 200_000, 1_000_000],
        "command_output_lines_total": [200, 500, 2000],
        "rg_calls": [5, 10, 20],
        "rg_zero_hit_calls": [3, 5, 10],
        "rg_output_lines_total": [200, 500, 2000],
        "python_calls": [1, 2, 3, 5],
        "failed_command_ratio": [0.05, 0.1, 0.2, 0.3],
        "repeated_command_ratio": [0.1, 0.2, 0.25, 0.3],
        "rg_zero_hit_ratio": [0.2, 0.4, 0.6],
        "ratio_to_best": [1.5, 2.0, 3.0],
    }

    candidates: List[Tuple[str, str, float, str]] = []
    for feat, vals in feature_values.items():
        thresholds = _candidate_thresholds(vals, extra=extras_by_feat.get(feat, []))
        for t in thresholds:
            candidates.append((feat, ">=", t, f"{feat} >= {t:g}"))

    selected: List[SimpleRule] = []
    covered: set[int] = set()
    used_features: set[str] = set()
    for _ in range(max_rules):
        best_rule: Optional[SimpleRule] = None
        best_score = -1.0
        for feat, op, threshold, desc in candidates:
            if feat in used_features:
                continue
            idxs = [i for i, r in enumerate(rows) if _rule_holds(r.get(feat), op, threshold)]
            support = len(idxs)
            if support < min_support:
                continue
            tp = sum(1 for i in idxs if i in pos_set)
            if tp == 0:
                continue
            precision = tp / support if support else 0.0
            if precision < min_precision:
                continue
            uncovered_tp = sum(1 for i in idxs if i in pos_set and i not in covered)
            if uncovered_tp == 0:
                continue
            recall = tp / len(pos_set)
            score = (precision * 10.0) + math.log(1.0 + uncovered_tp) + (recall * 0.5)
            if score > best_score:
                best_score = score
                best_rule = SimpleRule(
                    name=f"{feat}_{op}_{str(threshold).replace('.', '_')}",
                    feature=feat,
                    op=op,
                    threshold=float(threshold),
                    description=desc,
                    support=support,
                    true_positives=tp,
                    precision=round(float(precision), 4),
                    recall=round(float(recall), 4),
                )
        if not best_rule:
            break
        selected.append(best_rule)
        used_features.add(best_rule.feature)
        for i in pos_set:
            if _rule_holds(rows[i].get(best_rule.feature), best_rule.op, best_rule.threshold):
                covered.add(i)
        if len(covered) / len(pos_set) >= 0.9:
            break
    return selected


class BaseDetector:
    name: str = "base"
    kind: str = "row"

    def label_description(self) -> str:
        raise NotImplementedError

    def positive(self, row: Dict[str, Any]) -> bool:
        raise NotImplementedError

    def calibrate(self, rows: List[Dict[str, Any]]) -> None:
        return None

    def exclude_features(self) -> Sequence[str]:
        return []

    def learn(
        self,
        rows: List[Dict[str, Any]],
        *,
        max_rules: int,
        min_support: int,
        min_precision: float,
    ) -> List[SimpleRule]:
        return learn_simple_rules(
            rows,
            positive_predicate=self.positive,
            exclude_features=self.exclude_features(),
            max_rules=max_rules,
            min_support=min_support,
            min_precision=min_precision,
        )

    def apply(self, rules: Sequence[SimpleRule], row: Dict[str, Any]) -> List[SimpleRule]:
        hits: List[SimpleRule] = []
        for r in rules:
            if not r.feature or not r.op:
                continue
            if _rule_holds(row.get(r.feature), r.op, r.threshold):
                hits.append(r)
        return hits


class InefficiencyDetector(BaseDetector):
    name = "inefficiency"

    def __init__(self, *, ratio_threshold: float, global_quantile: Optional[float] = None):
        self.ratio_threshold = float(ratio_threshold)
        self.global_quantile = global_quantile
        self._global_cutoff: Optional[float] = None

    def calibrate(self, rows: List[Dict[str, Any]]) -> None:
        if self.global_quantile is None:
            self._global_cutoff = None
            return
        self._global_cutoff = _quantile(
            [float(r.get("total_tokens") or 0) for r in rows],
            float(self.global_quantile),
        )

    def label_description(self) -> str:
        desc = f"ratio_to_best >= {self.ratio_threshold:g}"
        if self.global_quantile is not None and self._global_cutoff is not None:
            desc += f" OR total_tokens >= Q{float(self.global_quantile):.2f} ({self._global_cutoff:.0f})"
        return desc

    def positive(self, row: Dict[str, Any]) -> bool:
        if float(row.get("ratio_to_best") or 0.0) >= self.ratio_threshold:
            return True
        if self._global_cutoff is not None and float(row.get("total_tokens") or 0.0) >= self._global_cutoff:
            return True
        return False

    def exclude_features(self) -> Sequence[str]:
        return ["ratio_to_best"]


class FailureDetector(BaseDetector):
    name = "failure"

    def label_description(self) -> str:
        return "function_match_at_k == false"

    def positive(self, row: Dict[str, Any]) -> bool:
        return bool(row.get("y_failure"))


class QuantileFeatureDetector(BaseDetector):
    kind = "row"

    def __init__(self, *, name: str, feature: str, quantile: float):
        self.name = name
        self.feature = feature
        self.quantile = float(quantile)
        self.cutoff: Optional[float] = None

    def calibrate(self, rows: List[Dict[str, Any]]) -> None:
        vals = [float(r.get(self.feature) or 0.0) for r in rows]
        cutoff = _quantile(vals, self.quantile)
        # Avoid degenerate thresholds like 0 when most values are 0.
        if cutoff <= 0 and any(v > 0 for v in vals):
            cutoff = min(v for v in vals if v > 0)
        self.cutoff = cutoff

    def label_description(self) -> str:
        if self.cutoff is None:
            return f"{self.feature} >= Q{self.quantile:.2f}"
        if abs(float(self.cutoff)) < 1:
            return f"{self.feature} >= Q{self.quantile:.2f} ({self.cutoff:.3f})"
        return f"{self.feature} >= Q{self.quantile:.2f} ({self.cutoff:.0f})"

    def positive(self, row: Dict[str, Any]) -> bool:
        if self.cutoff is None:
            return False
        return float(row.get(self.feature) or 0.0) >= float(self.cutoff)


class OutputBloatDetector(QuantileFeatureDetector):
    def __init__(self, *, quantile: float = 0.9):
        super().__init__(name="output_bloat", feature="command_output_chars_total", quantile=quantile)


class RetryWasteDetector(QuantileFeatureDetector):
    def __init__(self, *, quantile: float = 0.9):
        super().__init__(name="retry_waste", feature="failed_command_ratio", quantile=quantile)


class SearchWasteDetector(BaseDetector):
    name = "search_waste"

    def __init__(self, *, rg_calls_q: float = 0.9, zero_hit_ratio_q: float = 0.75):
        self.rg_calls_q = float(rg_calls_q)
        self.zero_hit_ratio_q = float(zero_hit_ratio_q)
        self.rg_calls_cutoff: Optional[float] = None
        self.zero_hit_ratio_cutoff: Optional[float] = None

    def calibrate(self, rows: List[Dict[str, Any]]) -> None:
        rg_calls_vals = [float(r.get("rg_calls") or 0.0) for r in rows]
        zero_hit_vals = [float(r.get("rg_zero_hit_ratio") or 0.0) for r in rows]
        self.rg_calls_cutoff = _quantile(rg_calls_vals, self.rg_calls_q)
        cutoff = _quantile(zero_hit_vals, self.zero_hit_ratio_q)
        if cutoff <= 0 and any(v > 0 for v in zero_hit_vals):
            cutoff = min(v for v in zero_hit_vals if v > 0)
        self.zero_hit_ratio_cutoff = cutoff

    def label_description(self) -> str:
        if self.rg_calls_cutoff is None or self.zero_hit_ratio_cutoff is None:
            return f"rg_calls >= Q{self.rg_calls_q:.2f} AND rg_zero_hit_ratio >= Q{self.zero_hit_ratio_q:.2f}"
        return (
            f"rg_calls >= Q{self.rg_calls_q:.2f} ({self.rg_calls_cutoff:.0f})"
            f" AND rg_zero_hit_ratio >= Q{self.zero_hit_ratio_q:.2f} ({self.zero_hit_ratio_cutoff:.2f})"
        )

    def positive(self, row: Dict[str, Any]) -> bool:
        if self.rg_calls_cutoff is None or self.zero_hit_ratio_cutoff is None:
            return False
        return (float(row.get("rg_calls") or 0.0) >= float(self.rg_calls_cutoff)) and (
            float(row.get("rg_zero_hit_ratio") or 0.0) >= float(self.zero_hit_ratio_cutoff)
        )


def save_detectors_rules(
    out_path: Path,
    *,
    meta: Dict[str, Any],
    detectors: Sequence[BaseDetector],
    rules_by_detector: Dict[str, List[SimpleRule]],
) -> None:
    payload: Dict[str, Any] = {"version": 2, "meta": meta, "detectors": []}
    for det in detectors:
        rules = rules_by_detector.get(det.name, [])
        payload["detectors"].append(
            {
                "name": det.name,
                "kind": det.kind,
                "label": det.label_description(),
                "exclude_features": list(det.exclude_features()),
                "rules": [asdict(r) for r in rules],
            }
        )
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def write_detectors_summary_md(
    out_path: Path,
    *,
    meta: Dict[str, Any],
    payload: Dict[str, Any],
) -> None:
    lines: List[str] = []
    lines.append("# Detector rules")
    lines.append("")
    lines.append(f"- rows: {meta.get('rows', 0)}")
    lines.append(f"- instances: {meta.get('instances', 0)}")
    lines.append("")
    for det in payload.get("detectors") or []:
        name = str(det.get("name") or "")
        label = str(det.get("label") or "")
        rules = det.get("rules") or []
        lines.append(f"## {name}")
        lines.append("")
        lines.append(f"- label: {label}")
        lines.append(f"- rules: {len(rules)}")
        lines.append("")
        for r in rules[:12]:
            if not isinstance(r, dict):
                continue
            desc = r.get("description") or r.get("name") or ""
            prec = float(r.get("precision") or 0.0)
            rec = float(r.get("recall") or 0.0)
            sup = int(r.get("support") or 0)
            lines.append(f"- `{desc}` (precision={prec:.2f}, recall={rec:.2f}, support={sup})")
        lines.append("")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_detectors_rules(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def rules_from_payload(payload: Dict[str, Any]) -> Dict[str, List[SimpleRule]]:
    out: Dict[str, List[SimpleRule]] = {}
    for det in payload.get("detectors") or []:
        name = str(det.get("name") or "")
        rules = []
        for r in det.get("rules") or []:
            if not isinstance(r, dict):
                continue
            rules.append(
                SimpleRule(
                    name=str(r.get("name") or ""),
                    feature=str(r.get("feature") or ""),
                    op=str(r.get("op") or ""),
                    threshold=r.get("threshold"),
                    description=str(r.get("description") or ""),
                    support=int(r.get("support") or 0),
                    true_positives=int(r.get("true_positives") or 0),
                    precision=float(r.get("precision") or 0.0),
                    recall=float(r.get("recall") or 0.0),
                )
            )
        out[name] = rules
    return out
