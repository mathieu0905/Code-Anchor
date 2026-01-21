#!/usr/bin/env python3
"""Analyze inefficiency patterns across repeated runs in this directory.

Expected layout (current directory):
  count_0/{trace,predictions,structured,metadata.json}
  count_1/{...}
  ...

The analyzer compares traces across `count_*` runs for the same `instance_id`,
then surfaces behavioral signals correlated with higher token usage and/or
localization failures (w.r.t. ground truth).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shlex
import statistics
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

# Avoid writing `.pyc` into parent directories (some are not writable).
sys.dont_write_bytecode = True

def _find_project_root(start: Path) -> Path:
    current = start.resolve()
    for parent in [current, *current.parents]:
        if (parent / "evaluation" / "eval_localization_codex.py").exists():
            return parent
    return start.resolve()


# Reuse evaluation code (GT loading + matching semantics) without copying it here.
PROJECT_ROOT = _find_project_root(Path(__file__).resolve())
EVAL_DIR = PROJECT_ROOT / "evaluation"
sys.path.insert(0, str(EVAL_DIR))
import eval_localization_codex as eval_loc  # noqa: E402

from detectors import (  # noqa: E402
    FailureDetector,
    InefficiencyDetector,
    OutputBloatDetector,
    RetryWasteDetector,
    SearchWasteDetector,
    save_detectors_rules,
    write_detectors_summary_md,
)


TRACE_TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens")


@dataclass
class TraceFeatures:
    instance_id: str
    run_id: str
    trace_path: str

    # Token usage (sum of turn.completed usage fields).
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0

    # High-level structure.
    turns: int = 0
    rounds: int = 0  # max item index + 1

    # Agent behaviors.
    reasoning_items: int = 0
    reasoning_chars: int = 0
    agent_messages: int = 0

    # Command execution.
    commands: int = 0
    failed_commands: int = 0
    unique_command_signatures: int = 0
    repeated_command_calls: int = 0
    command_output_chars_total: int = 0
    command_output_lines_total: int = 0

    # Search usage.
    rg_calls: int = 0
    rg_zero_hit_calls: int = 0
    rg_unique_patterns: int = 0
    rg_repeated_patterns: int = 0
    rg_output_chars_total: int = 0
    rg_output_lines_total: int = 0

    grep_calls: int = 0

    # File viewing usage.
    sed_calls: int = 0
    cat_calls: int = 0
    head_calls: int = 0
    tail_calls: int = 0
    nl_calls: int = 0
    files_viewed: int = 0
    unique_files_viewed: int = 0
    lines_viewed_total: int = 0
    max_lines_viewed_single: int = 0

    # Potential detours.
    docs_views: int = 0
    tests_views: int = 0

    # Extra tool categories.
    python_calls: int = 0
    git_calls: int = 0
    listing_calls: int = 0  # ls/pwd/find/tree, etc.

    # Labels (computed from predictions vs GT).
    file_match_at_k: bool = False
    module_match_at_k: bool = False
    function_match_at_k: bool = False

    # Debugging helpers.
    top_command_signatures: List[Tuple[str, int]] = field(default_factory=list)
    top_rg_patterns: List[Tuple[str, int]] = field(default_factory=list)
    top_viewed_files: List[Tuple[str, int]] = field(default_factory=list)

    flags: List[str] = field(default_factory=list)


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


def _slugify(instance_id: str) -> str:
    return (instance_id or "").replace("/", "__")


def _extract_item_index(value: Any) -> Optional[int]:
    if not isinstance(value, str):
        return None
    if not value.startswith("item_"):
        return None
    _, _, suffix = value.partition("_")
    try:
        return int(suffix)
    except ValueError:
        return None


def _unwrap_inner_command(command: str) -> str:
    """Attempt to extract the inner command passed to bash -lc.

    Traces typically store something like:
      /bin/bash -lc "bash -lc 'rg -n \"foo\" -n path'"
    or occasionally:
      /bin/bash -lc "bash -lc \"python - <<'PY' ... PY\""
    """

    raw = command.strip()

    # Traces commonly contain nested wrappers like:
    #   /bin/bash -lc "bash -lc 'rg ...'"
    # so unwrap iteratively a few times.
    for _ in range(4):
        m = re.match(r"^(?:/bin/bash|bash)\s+-lc\s+(?P<arg>.+)$", raw, flags=re.DOTALL)
        if not m:
            break
        arg = (m.group("arg") or "").strip()
        if len(arg) >= 2 and arg[0] == arg[-1] and arg[0] in ("'", '"'):
            arg = arg[1:-1]
        raw = arg.strip()

    return raw


def _shlex_split_best_effort(command: str) -> List[str]:
    cmd = command.replace('\\"', '"').replace("\\'", "'").strip()
    try:
        tokens = shlex.split(cmd, posix=True)
    except ValueError:
        tokens = cmd.split()
    if tokens:
        tokens[0] = tokens[0].strip("'\"")
    return tokens


def _is_docs_path(path: str) -> bool:
    p = path.replace("\\", "/")
    return (
        p.startswith("docs/")
        or "/docs/" in p
        or p.endswith(".md")
        or p.endswith(".rst")
        or p.endswith(".txt")
    )


def _is_tests_path(path: str) -> bool:
    p = path.replace("\\", "/")
    return p.startswith("tests/") or "/tests/" in p or "test" in Path(p).name.lower()


def _pathish(token: str) -> bool:
    if not token:
        return False
    if token.startswith("-"):
        return False
    if token in ("|", "&&", "||"):
        return False
    # Loose heuristic: treat things with a slash or a dot-suffix as file-ish.
    return "/" in token or re.search(r"\.[a-zA-Z0-9]{1,5}$", token) is not None


def _extract_lines_range(tokens: Sequence[str]) -> Optional[Tuple[int, int]]:
    for tok in tokens:
        m = re.fullmatch(r"(\d+),(\d+)p", tok.strip('"').strip("'"))
        if m:
            start, end = int(m.group(1)), int(m.group(2))
            if start <= end:
                return start, end
    return None


def _extract_viewed_file(cmd: str, tokens: Sequence[str]) -> Optional[str]:
    if not tokens:
        return None
    program = tokens[0]
    if program in {"sed", "cat", "head", "tail", "nl"}:
        for tok in reversed(tokens[1:]):
            if _pathish(tok):
                return tok.strip('"').strip("'")
    # Handle pipelines like: nl -ba file | sed -n "1,200p"
    if "|" in tokens:
        pipe_idx = tokens.index("|")
        left = tokens[:pipe_idx]
        if left and left[0] in {"nl", "cat"}:
            for tok in reversed(left[1:]):
                if _pathish(tok):
                    return tok.strip('"').strip("'")
    # Fallback: pattern-based guess.
    m = re.search(r"\b(?:sed\s+-n|cat|head|tail|nl)\b.*\s([A-Za-z0-9_./-]+\.[A-Za-z0-9]+)\b", cmd)
    if m:
        return m.group(1)
    return None


_RG_GLOB_PREFIXES = ("-g", "--glob", "--iglob", "--type", "-t")


def _extract_rg_pattern_and_path(tokens: Sequence[str]) -> Tuple[Optional[str], Optional[str]]:
    if not tokens or tokens[0] != "rg":
        return None, None

    pattern: Optional[str] = None
    search_path: Optional[str] = None
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--":
            i += 1
            continue
        if tok.startswith("-"):
            # Options with values: -g *.py, --glob *.py, -t py, etc.
            if tok in _RG_GLOB_PREFIXES and i + 1 < len(tokens):
                i += 2
                continue
            # Combined forms like -g*.py
            if tok.startswith(_RG_GLOB_PREFIXES):
                i += 1
                continue
            i += 1
            continue
        if pattern is None:
            pattern = tok
        else:
            search_path = tok
            break
        i += 1

    return pattern, search_path


def _command_signature(inner: str, tokens: Sequence[str]) -> str:
    if not tokens:
        return inner.strip()
    program = tokens[0]
    if program == "rg":
        pattern, search_path = _extract_rg_pattern_and_path(tokens)
        if pattern:
            return f"rg:{pattern}:{search_path or ''}"
        return "rg"
    if program == "sed":
        viewed = _extract_viewed_file(inner, tokens) or ""
        span = _extract_lines_range(tokens)
        if span:
            return f"sed:{viewed}:{span[0]}-{span[1]}"
        return f"sed:{viewed}"
    if program in {"cat", "head", "tail", "nl"}:
        viewed = _extract_viewed_file(inner, tokens) or ""
        return f"{program}:{viewed}"
    if program == "python":
        if "<<" in inner:
            return "python:heredoc"
        return "python"
    if program == "git":
        return f"git:{tokens[1] if len(tokens) > 1 else ''}"
    return program


def _location_match_wrapper(pred: str, gt_values: Sequence[str], level: str) -> bool:
    matcher = getattr(eval_loc, "_location_match", None)
    if callable(matcher):
        return bool(matcher(pred, gt_values, level))
    # Fallback for file-only matching.
    if level == "file":
        return pred in gt_values
    return False


def _match_at_k(preds: Sequence[str], gts: Sequence[str], level: str, k: int) -> bool:
    if not gts or not preds or k <= 0:
        return False
    for pred in preds[:k]:
        if any(_location_match_wrapper(pred, [gt], level) for gt in gts):
            return True
    return False


def _pearson(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    mx = statistics.mean(xs)
    my = statistics.mean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    denx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    deny = math.sqrt(sum((y - my) ** 2 for y in ys))
    if denx == 0 or deny == 0:
        return None
    return num / (denx * deny)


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


def _apply_rule(rule: SimpleRule, row: Dict[str, Any]) -> bool:
    return _rule_holds(row.get(rule.feature), rule.op, rule.threshold)


def _compute_flags(f: TraceFeatures, *, k: int) -> List[str]:
    flags: List[str] = []
    if f.failed_commands:
        flags.append("has_failed_commands")
    if f.repeated_command_calls >= 3 and f.commands and (f.repeated_command_calls / f.commands) >= 0.2:
        flags.append("repeated_commands")
    if f.command_output_chars_total >= 200_000:
        flags.append("large_command_outputs")
    if f.rg_calls >= 10:
        flags.append("many_rg_calls")
    if f.rg_repeated_patterns >= 3:
        flags.append("repeated_rg_patterns")
    if f.rg_zero_hit_calls >= 3:
        flags.append("many_zero_hit_searches")
    if f.rg_output_lines_total >= 500:
        flags.append("broad_rg_output")
    if f.unique_files_viewed >= 10:
        flags.append("many_unique_files_viewed")
    if f.lines_viewed_total >= 2000:
        flags.append("many_lines_viewed")
    if f.reasoning_chars >= 20_000:
        flags.append("long_reasoning")
    if f.docs_views >= 3:
        flags.append("docs_detour")
    if f.python_calls >= 3:
        flags.append("many_python_calls")
    if k == 1 and not (f.file_match_at_k or f.module_match_at_k or f.function_match_at_k):
        flags.append("no_match_at_1")
    return flags


def extract_trace_features(
    trace_file: Path, *, instance_id: str, run_id: str, match_labels: Dict[str, bool], k: int
) -> TraceFeatures:
    features = TraceFeatures(
        instance_id=instance_id,
        run_id=run_id,
        trace_path=str(trace_file),
        file_match_at_k=bool(match_labels.get("file", False)),
        module_match_at_k=bool(match_labels.get("module", False)),
        function_match_at_k=bool(match_labels.get("function", False)),
    )
    max_item_index = -1

    command_counts: Dict[str, int] = {}
    rg_pattern_counts: Dict[str, int] = {}
    viewed_file_counts: Dict[str, int] = {}

    try:
        with trace_file.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue

                event_type = payload.get("type")
                if event_type == "turn.started":
                    features.turns += 1
                    continue
                if event_type == "turn.completed":
                    usage = payload.get("usage") or {}
                    for field in TRACE_TOKEN_FIELDS:
                        try:
                            setattr(features, field, getattr(features, field) + int(usage.get(field, 0) or 0))
                        except (TypeError, ValueError):
                            pass
                    continue
                if event_type != "item.completed":
                    continue

                item = payload.get("item")
                if not isinstance(item, dict):
                    continue
                item_index = _extract_item_index(item.get("id"))
                if item_index is not None:
                    max_item_index = max(max_item_index, item_index)

                item_type = item.get("type")
                if item_type == "reasoning":
                    txt = item.get("text") or ""
                    if isinstance(txt, str):
                        features.reasoning_items += 1
                        features.reasoning_chars += len(txt)
                    continue
                if item_type == "agent_message":
                    features.agent_messages += 1
                    continue
                if item_type != "command_execution":
                    continue

                features.commands += 1
                exit_code = item.get("exit_code")
                if isinstance(exit_code, int) and exit_code != 0:
                    features.failed_commands += 1

                command = item.get("command") or ""
                if not isinstance(command, str):
                    continue
                inner = _unwrap_inner_command(command)
                tokens = _shlex_split_best_effort(inner)
                signature = _command_signature(inner, tokens)
                command_counts[signature] = command_counts.get(signature, 0) + 1

                out = item.get("aggregated_output") or ""
                if isinstance(out, str) and out:
                    features.command_output_chars_total += len(out)
                    features.command_output_lines_total += out.count("\n") + 1

                # Categorize basic tools.
                program = tokens[0] if tokens else ""
                if program in {"ls", "pwd", "find", "tree"}:
                    features.listing_calls += 1
                if program == "git":
                    features.git_calls += 1
                if program == "python":
                    features.python_calls += 1

                # Search metrics.
                if program == "rg":
                    features.rg_calls += 1
                    pattern, _ = _extract_rg_pattern_and_path(tokens)
                    if pattern:
                        rg_pattern_counts[pattern] = rg_pattern_counts.get(pattern, 0) + 1
                    if isinstance(out, str):
                        if out:
                            features.rg_output_chars_total += len(out)
                            features.rg_output_lines_total += out.count("\n") + 1
                        if not out.strip():
                            features.rg_zero_hit_calls += 1
                    else:
                        features.rg_zero_hit_calls += 1
                elif program == "grep":
                    features.grep_calls += 1

                # File view metrics.
                if program == "sed":
                    features.sed_calls += 1
                elif program == "cat":
                    features.cat_calls += 1
                elif program == "head":
                    features.head_calls += 1
                elif program == "tail":
                    features.tail_calls += 1
                elif program == "nl":
                    features.nl_calls += 1

                viewed = _extract_viewed_file(inner, tokens)
                if viewed:
                    features.files_viewed += 1
                    viewed_file_counts[viewed] = viewed_file_counts.get(viewed, 0) + 1
                    if _is_docs_path(viewed):
                        features.docs_views += 1
                    if _is_tests_path(viewed):
                        features.tests_views += 1

                span = _extract_lines_range(tokens)
                if span:
                    size = span[1] - span[0] + 1
                    if size > 0:
                        features.lines_viewed_total += size
                        features.max_lines_viewed_single = max(features.max_lines_viewed_single, size)
    except OSError:
        pass

    features.rounds = max_item_index + 1 if max_item_index >= 0 else 0
    features.total_tokens = features.input_tokens + features.cached_input_tokens + features.output_tokens

    features.unique_command_signatures = len(command_counts)
    features.repeated_command_calls = sum(max(0, v - 1) for v in command_counts.values())
    features.unique_files_viewed = len(viewed_file_counts)

    features.rg_unique_patterns = len(rg_pattern_counts)
    features.rg_repeated_patterns = sum(1 for v in rg_pattern_counts.values() if v >= 2)

    features.top_command_signatures = sorted(command_counts.items(), key=lambda kv: kv[1], reverse=True)[:10]
    features.top_rg_patterns = sorted(rg_pattern_counts.items(), key=lambda kv: kv[1], reverse=True)[:10]
    features.top_viewed_files = sorted(viewed_file_counts.items(), key=lambda kv: kv[1], reverse=True)[:10]

    features.flags = _compute_flags(features, k=k)
    return features


def _load_run_instances(run_dir: Path) -> Optional[List[str]]:
    meta = run_dir / "metadata.json"
    if not meta.exists():
        return None
    try:
        payload = json.loads(meta.read_text(encoding="utf-8"))
    except Exception:
        return None
    instances = payload.get("instances")
    if not isinstance(instances, list):
        return None
    out: List[str] = []
    seen = set()
    for inst in instances:
        if not isinstance(inst, str):
            continue
        if inst not in seen:
            seen.add(inst)
            out.append(inst)
    return out or None


def _discover_runs(root: Path, runs: Optional[Sequence[str]]) -> List[Tuple[str, Path]]:
    if runs:
        out = []
        for r in runs:
            p = root / r
            if p.exists():
                out.append((r, p))
        return out
    out: List[Tuple[str, Path]] = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and child.name.startswith("count_"):
            out.append((child.name, child))
    return out


def _format_int(n: int) -> str:
    return f"{n:,}"


def _summarize_run(records: List[TraceFeatures]) -> Dict[str, Any]:
    if not records:
        return {}
    totals = [r.total_tokens for r in records if r.total_tokens]
    success = [1 if r.function_match_at_k else 0 for r in records]
    return {
        "instances": len(records),
        "total_tokens_sum": int(sum(totals)),
        "total_tokens_mean": float(statistics.mean(totals)) if totals else 0.0,
        "total_tokens_median": float(statistics.median(totals)) if totals else 0.0,
        "function_success_rate": float(statistics.mean(success)) if success else 0.0,
    }


def _render_markdown_report(
    *,
    root: Path,
    mode: str,
    dataset: str,
    split: str,
    k: int,
    run_records: Dict[str, List[TraceFeatures]],
    per_instance: Dict[str, List[TraceFeatures]],
    correlations: List[Tuple[str, float]],
    flag_counts: List[Tuple[str, int]],
    out_path: Path,
    top_outliers: int,
) -> None:
    lines: List[str] = []
    lines.append(f"# Trace inefficiency report ({dataset}, {mode}, k={k})")
    lines.append("")
    lines.append(f"- root: `{root}`")
    lines.append(f"- split: `{split}`")
    lines.append("")

    lines.append("## Run summaries")
    lines.append("")
    lines.append("| run | instances | median tokens | mean tokens | func success@k |")
    lines.append("| --- | ---: | ---: | ---: | ---: |")
    for run_id, records in sorted(run_records.items()):
        summary = _summarize_run(records)
        lines.append(
            f"| `{run_id}` | {summary.get('instances', 0)} | "
            f"{int(summary.get('total_tokens_median', 0)):,} | "
            f"{int(summary.get('total_tokens_mean', 0)):,} | "
            f"{summary.get('function_success_rate', 0.0):.2f} |"
        )
    lines.append("")

    lines.append("## Most correlated features (Pearson r with total_tokens)")
    lines.append("")
    for name, value in correlations[:10]:
        lines.append(f"- `{name}`: {value:.3f}")
    lines.append("")

    lines.append("## Most common flags")
    lines.append("")
    for flag, cnt in flag_counts[:12]:
        lines.append(f"- `{flag}`: {cnt}")
    lines.append("")

    # Outliers: by max/min token ratio within the same instance.
    def ratio(group: List[TraceFeatures]) -> float:
        vals = [r.total_tokens for r in group if r.total_tokens]
        if len(vals) < 2:
            return 0.0
        lo = min(vals)
        hi = max(vals)
        return (hi / lo) if lo else 0.0

    outlier_instances = sorted(per_instance.items(), key=lambda kv: ratio(kv[1]), reverse=True)
    lines.append(f"## Top token-variance instances (max/min, top {top_outliers})")
    lines.append("")
    shown = 0
    for instance_id, group in outlier_instances:
        vals = [r for r in group if r.total_tokens]
        if len(vals) < 2:
            continue
        best = min(vals, key=lambda r: r.total_tokens)
        worst = max(vals, key=lambda r: r.total_tokens)
        if best.total_tokens <= 0:
            continue
        shown += 1
        if shown > top_outliers:
            break
        ratio_val = worst.total_tokens / best.total_tokens
        lines.append(
            f"- `{instance_id}`: {_format_int(best.total_tokens)} (`{best.run_id}`, "
            f"success={int(best.function_match_at_k)}) → {_format_int(worst.total_tokens)} "
            f"(`{worst.run_id}`, success={int(worst.function_match_at_k)}), "
            f"ratio={ratio_val:.2f}, flags={','.join(worst.flags) or 'none'}"
        )
        lines.append(
            f"  - best: rounds={best.rounds}, cmds={best.commands}, failed={best.failed_commands}, "
            f"rg={best.rg_calls}/{best.rg_zero_hit_calls}, uniq_files={best.unique_files_viewed}, "
            f"lines≈{_format_int(best.lines_viewed_total)}, out_chars≈{_format_int(best.command_output_chars_total)}"
        )
        lines.append(
            f"  - worst: rounds={worst.rounds}, cmds={worst.commands}, failed={worst.failed_commands}, "
            f"rg={worst.rg_calls}/{worst.rg_zero_hit_calls}, uniq_files={worst.unique_files_viewed}, "
            f"lines≈{_format_int(worst.lines_viewed_total)}, out_chars≈{_format_int(worst.command_output_chars_total)}"
        )
        if worst.top_command_signatures:
            top_cmd = ", ".join(f"{sig}×{cnt}" for sig, cnt in worst.top_command_signatures[:3])
            lines.append(f"  - worst top cmds: {top_cmd}")
        if worst.top_rg_patterns:
            top_pat = ", ".join(f"{pat}×{cnt}" for pat, cnt in worst.top_rg_patterns[:3])
            lines.append(f"  - worst top rg: {top_pat}")
        if worst.top_viewed_files:
            top_files = ", ".join(f"{p}×{c}" for p, c in worst.top_viewed_files[:3])
            lines.append(f"  - worst top views: {top_files}")

    # Instances that flip success/failure across runs.
    flips: List[Tuple[float, str, TraceFeatures, TraceFeatures]] = []
    for instance_id, group in per_instance.items():
        with_tokens = [r for r in group if r.total_tokens]
        if len(with_tokens) < 2:
            continue
        succ = [r for r in with_tokens if r.function_match_at_k]
        fail = [r for r in with_tokens if not r.function_match_at_k]
        if not succ or not fail:
            continue
        best_succ = min(succ, key=lambda r: r.total_tokens)
        best_fail = min(fail, key=lambda r: r.total_tokens)
        score = (max(r.total_tokens for r in with_tokens) / min(r.total_tokens for r in with_tokens)) if min(r.total_tokens for r in with_tokens) else 0.0
        flips.append((score, instance_id, best_succ, best_fail))
    flips.sort(key=lambda t: t[0], reverse=True)

    if flips:
        lines.append("")
        lines.append(f"## Success-flip instances (top {min(top_outliers, len(flips))})")
        lines.append("")
        for score, instance_id, best_succ, best_fail in flips[:top_outliers]:
            lines.append(
                f"- `{instance_id}`: success {_format_int(best_succ.total_tokens)} (`{best_succ.run_id}`) vs "
                f"fail {_format_int(best_fail.total_tokens)} (`{best_fail.run_id}`), ratio={score:.2f}"
            )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _derive_learning_rows(records: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Return enriched rows + metadata used for learning rules."""

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for row in records:
        inst = str(row.get("instance_id") or "")
        if not inst:
            continue
        total = int(row.get("total_tokens") or 0)
        if total <= 0:
            continue
        grouped.setdefault(inst, []).append(row)

    enriched: List[Dict[str, Any]] = []
    for rows in grouped.values():
        successful = [
            r
            for r in rows
            if bool(r.get("function_match_at_k")) and int(r.get("total_tokens") or 0) > 0
        ]
        baseline_source = successful if successful else rows
        best = min((int(r.get("total_tokens") or 0) for r in baseline_source), default=0)
        if best <= 0:
            continue
        for r in rows:
            rr = dict(r)
            rr["ratio_to_best"] = float(int(rr.get("total_tokens") or 0)) / float(best)
            rr["y_failure"] = 0 if bool(rr.get("function_match_at_k")) else 1

            cmds = int(rr.get("commands") or 0)
            rr["failed_command_ratio"] = (float(int(rr.get("failed_commands") or 0)) / float(cmds)) if cmds else 0.0
            rr["repeated_command_ratio"] = (
                float(int(rr.get("repeated_command_calls") or 0)) / float(cmds)
            ) if cmds else 0.0

            rg_calls = int(rr.get("rg_calls") or 0)
            rr["rg_zero_hit_ratio"] = (
                float(int(rr.get("rg_zero_hit_calls") or 0)) / float(rg_calls)
            ) if rg_calls else 0.0

            enriched.append(rr)

    meta = {
        "instances": len(grouped),
        "rows": len(enriched),
        "baseline": "min(total_tokens) among successful runs if available else min overall (per instance)",
    }
    return enriched, meta


def _write_pairs_outputs(
    *,
    out_jsonl: Path,
    out_md: Path,
    rows: List[Dict[str, Any]],
    ratio_threshold: float,
) -> Dict[str, Any]:
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        inst = str(r.get("instance_id") or "")
        if not inst:
            continue
        grouped.setdefault(inst, []).append(r)

    numeric_fields = [
        "rounds",
        "commands",
        "failed_commands",
        "unique_files_viewed",
        "lines_viewed_total",
        "reasoning_chars",
        "command_output_chars_total",
        "rg_calls",
        "rg_zero_hit_calls",
        "python_calls",
        "repeated_command_ratio",
        "failed_command_ratio",
        "rg_zero_hit_ratio",
    ]

    pairs: List[Dict[str, Any]] = []
    counts = {"success_flip": 0, "token_ratio": 0, "any": 0}
    ratio_threshold = float(ratio_threshold)

    for inst, inst_rows in grouped.items():
        inst_rows = [r for r in inst_rows if int(r.get("total_tokens") or 0) > 0]
        if len(inst_rows) < 2:
            continue
        # All pairs (<= 45 per instance for 10 counts).
        for i in range(len(inst_rows)):
            for j in range(i + 1, len(inst_rows)):
                a = inst_rows[i]
                b = inst_rows[j]
                ta = int(a.get("total_tokens") or 0)
                tb = int(b.get("total_tokens") or 0)
                if ta <= 0 or tb <= 0:
                    continue
                low, high = (a, b) if ta <= tb else (b, a)
                tlow = min(ta, tb)
                thigh = max(ta, tb)
                ratio = (float(thigh) / float(tlow)) if tlow else 0.0

                types: List[str] = []
                succ_low = bool(low.get("function_match_at_k"))
                succ_high = bool(high.get("function_match_at_k"))
                if succ_low != succ_high:
                    types.append("success_flip")
                if ratio_threshold and ratio >= ratio_threshold:
                    types.append("token_ratio")
                if not types:
                    continue

                delta: Dict[str, Any] = {}
                for f in numeric_fields:
                    try:
                        delta[f] = float(high.get(f) or 0.0) - float(low.get(f) or 0.0)
                    except Exception:
                        delta[f] = None

                pair = {
                    "instance_id": inst,
                    "types": types,
                    "ratio_threshold": ratio_threshold,
                    "token_ratio": round(ratio, 4),
                    "low": {
                        "run_id": low.get("run_id"),
                        "total_tokens": int(low.get("total_tokens") or 0),
                        "function_match_at_k": bool(low.get("function_match_at_k")),
                        "trace_path": low.get("trace_path"),
                    },
                    "high": {
                        "run_id": high.get("run_id"),
                        "total_tokens": int(high.get("total_tokens") or 0),
                        "function_match_at_k": bool(high.get("function_match_at_k")),
                        "trace_path": high.get("trace_path"),
                    },
                    "delta_high_minus_low": delta,
                }
                pairs.append(pair)
                counts["any"] += 1
                if "success_flip" in types:
                    counts["success_flip"] += 1
                if "token_ratio" in types:
                    counts["token_ratio"] += 1

    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    out_jsonl.write_text(
        "\n".join(json.dumps(p, ensure_ascii=False) for p in pairs) + ("\n" if pairs else ""),
        encoding="utf-8",
    )

    # Write a compact summary.
    top_by_ratio = sorted(pairs, key=lambda p: float(p.get("token_ratio") or 0.0), reverse=True)[:30]
    flips = [p for p in pairs if "success_flip" in (p.get("types") or [])]
    top_flips = sorted(flips, key=lambda p: float(p.get("token_ratio") or 0.0), reverse=True)[:30]

    lines: List[str] = []
    lines.append("# Pairwise comparison candidates")
    lines.append("")
    lines.append(f"- instances: {len(grouped)}")
    lines.append(f"- pairs_emitted: {counts['any']}")
    lines.append(f"- success_flip_pairs: {counts['success_flip']}")
    lines.append(f"- token_ratio_pairs (>= {ratio_threshold:g}): {counts['token_ratio']}")
    lines.append("")
    lines.append("## Top pairs by token ratio")
    lines.append("")
    for p in top_by_ratio[:20]:
        low = p["low"]
        high = p["high"]
        lines.append(
            f"- `{p['instance_id']}`: {low['total_tokens']:,} ({low['run_id']}, succ={int(low['function_match_at_k'])}) "
            f"→ {high['total_tokens']:,} ({high['run_id']}, succ={int(high['function_match_at_k'])}), "
            f"ratio={float(p['token_ratio']):.2f}, types={','.join(p['types'])}"
        )
    lines.append("")
    lines.append("## Top success-flip pairs")
    lines.append("")
    for p in top_flips[:20]:
        low = p["low"]
        high = p["high"]
        lines.append(
            f"- `{p['instance_id']}`: {low['total_tokens']:,} ({low['run_id']}, succ={int(low['function_match_at_k'])}) "
            f"→ {high['total_tokens']:,} ({high['run_id']}, succ={int(high['function_match_at_k'])}), "
            f"ratio={float(p['token_ratio']):.2f}"
        )
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {"counts": counts, "total_pairs": len(pairs)}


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


def _learn_simple_rules(
    rows: List[Dict[str, Any]],
    *,
    positive_predicate,
    exclude_features: Optional[Sequence[str]] = None,
    max_rules: int,
    min_support: int,
    min_precision: float,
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
        "python_calls": [2, 3, 5],
        "failed_command_ratio": [0.05, 0.1, 0.2],
        "repeated_command_ratio": [0.1, 0.2, 0.3],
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
            if _apply_rule(best_rule, rows[i]):
                covered.add(i)
        if len(covered) / len(pos_set) >= 0.9:
            break
    return selected


def _write_rules_outputs(
    *,
    rules_json: Path,
    rules_md: Path,
    meta: Dict[str, Any],
    ineff_rules: List[SimpleRule],
    fail_rules: List[SimpleRule],
    ineff_label_def: str,
) -> None:
    payload = {
        "version": 1,
        "meta": meta,
        "labels": {
            "inefficient": ineff_label_def,
            "failure": "function_match_at_k == false",
        },
        "rules": {
            "inefficiency": [asdict(r) for r in ineff_rules],
            "failure": [asdict(r) for r in fail_rules],
        },
    }
    rules_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    lines: List[str] = []
    lines.append("# Inefficiency detector rules")
    lines.append("")
    lines.append(f"- rows: {meta.get('rows', 0)}")
    lines.append(f"- instances: {meta.get('instances', 0)}")
    lines.append(f"- inefficient label: {ineff_label_def}")
    lines.append("")
    lines.append("## Inefficiency rules")
    lines.append("")
    for r in ineff_rules:
        lines.append(f"- `{r.description}` (precision={r.precision:.2f}, recall={r.recall:.2f}, support={r.support})")
    lines.append("")
    lines.append("## Failure rules")
    lines.append("")
    for r in fail_rules:
        lines.append(f"- `{r.description}` (precision={r.precision:.2f}, recall={r.recall:.2f}, support={r.support})")
    rules_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("rq4_trace_inefficiency_out"),
        help="Directory to write all outputs (default: rq4_trace_inefficiency_out).",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("."),
        help="Directory containing `count_*` runs (default: current directory).",
    )
    parser.add_argument("--runs", nargs="+", help="Optional run directories (e.g., count_0 count_1).")
    parser.add_argument("--dataset", default="swe-bench-lite", help="Dataset key (default: swe-bench-lite).")
    parser.add_argument("--split", default="test", help="Split (SWE-bench Lite only, default: test).")
    parser.add_argument("--gt-file", type=Path, help="Optional override path for GT JSONL.")
    parser.add_argument("--k", type=int, default=1, help="Top-k for match success labeling (default: 1).")
    parser.add_argument(
        "--output-json",
        type=Path,
        default=None,
        help="Override path for extracted features JSON (default: <out-dir>/trace_inefficiency.json).",
    )
    parser.add_argument(
        "--output-md",
        type=Path,
        default=None,
        help="Override path for markdown report (default: <out-dir>/trace_inefficiency.md).",
    )
    parser.add_argument(
        "--pairs-jsonl",
        type=Path,
        default=None,
        help="Override path for pairwise comparisons JSONL (default: <out-dir>/comparisons/pairs.jsonl).",
    )
    parser.add_argument(
        "--pair-ratio-threshold",
        type=float,
        default=2.0,
        help="Emit token-ratio pairs when max/min >= this (default: 2.0).",
    )
    parser.add_argument("--top-outliers", type=int, default=20, help="Instances to show in report (default: 20).")
    parser.add_argument(
        "--learn-rules",
        action="store_true",
        help="Learn multiple detector rules from the extracted records.",
    )
    parser.add_argument(
        "--ineff-ratio-threshold",
        type=float,
        default=2.0,
        help="Label a run inefficient if total_tokens / best_total_tokens_per_instance >= this (default: 2.0).",
    )
    parser.add_argument(
        "--ineff-global-quantile",
        type=float,
        default=None,
        help="Optional: also label inefficient if total_tokens is >= this global quantile (0..1).",
    )
    parser.add_argument(
        "--rules-json",
        type=Path,
        default=None,
        help="Override path for learned detector rules JSON (default: <out-dir>/detectors/detector_rules.json).",
    )
    parser.add_argument(
        "--rules-md",
        type=Path,
        default=None,
        help="Override path for learned detector rules summary (default: <out-dir>/detectors/detector_rules.md).",
    )
    parser.add_argument("--max-rules", type=int, default=12, help="Max rules per label (default: 12).")
    parser.add_argument("--min-rule-support", type=int, default=15, help="Min support for a rule (default: 15).")
    parser.add_argument(
        "--min-rule-precision",
        type=float,
        default=0.75,
        help="Min precision for a learned rule (default: 0.75).",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    features_path = Path(args.output_json) if args.output_json else (out_dir / "trace_inefficiency.json")
    report_path = Path(args.output_md) if args.output_md else (out_dir / "trace_inefficiency.md")
    pairs_path = Path(args.pairs_jsonl) if args.pairs_jsonl else (out_dir / "comparisons" / "pairs.jsonl")
    pairs_md = out_dir / "comparisons" / "pairs_summary.md"
    detector_rules_json = (
        Path(args.rules_json) if args.rules_json else (out_dir / "detectors" / "detector_rules.json")
    )
    detector_rules_md = (
        Path(args.rules_md) if args.rules_md else (out_dir / "detectors" / "detector_rules.md")
    )
    root = args.root.resolve()
    if not root.exists():
        raise SystemExit(f"Missing root directory: {root}")

    dataset_key = eval_loc.DATASET_ALIASES.get(args.dataset, args.dataset)
    gt_lookup = eval_loc.load_ground_truth(dataset_key, args.gt_file, args.split)
    runs = _discover_runs(root, args.runs)
    if not runs:
        raise SystemExit(f"No runs found under {root}")

    k = int(args.k)
    run_records: Dict[str, List[TraceFeatures]] = {}
    per_instance: Dict[str, List[TraceFeatures]] = {}

    for run_id, run_dir in runs:
        pred_dir = run_dir / "predictions"
        trace_dir = run_dir / "trace"
        pred_lookup = eval_loc.load_predictions(pred_dir) if pred_dir.exists() else {}
        records: List[TraceFeatures] = []
        run_instances = _load_run_instances(run_dir) or sorted(pred_lookup.keys())
        for instance_id in run_instances:
            if instance_id not in gt_lookup:
                continue
            preds = pred_lookup.get(instance_id, {})
            labels = {
                "file": _match_at_k(preds.get("files", []), gt_lookup[instance_id].get("files", []), "file", k),
                "module": _match_at_k(
                    preds.get("modules", []),
                    gt_lookup[instance_id].get("modules", []),
                    "module",
                    k,
                ),
                "function": _match_at_k(
                    preds.get("functions", []),
                    gt_lookup[instance_id].get("functions", []),
                    "function",
                    k,
                ),
            }
            trace_file = trace_dir / f"trace_{_slugify(instance_id)}.jsonl"
            if not trace_file.exists():
                continue
            feat = extract_trace_features(
                trace_file, instance_id=instance_id, run_id=run_id, match_labels=labels, k=k
            )
            records.append(feat)
            per_instance.setdefault(instance_id, []).append(feat)
        run_records[run_id] = records

    # Correlations across all (instance,run) rows.
    flat: List[TraceFeatures] = [r for group in run_records.values() for r in group if r.total_tokens]
    y = [float(r.total_tokens) for r in flat]
    feature_fields = [
        "commands",
        "failed_commands",
        "rg_calls",
        "rg_zero_hit_calls",
        "rg_unique_patterns",
        "rg_repeated_patterns",
        "unique_files_viewed",
        "lines_viewed_total",
        "python_calls",
        "docs_views",
        "tests_views",
        "rounds",
        "reasoning_chars",
    ]
    correlations: List[Tuple[str, float]] = []
    for field_name in feature_fields:
        xs = [float(getattr(r, field_name)) for r in flat]
        corr = _pearson(xs, y)
        if corr is None or math.isnan(corr):
            continue
        correlations.append((field_name, float(corr)))
    correlations.sort(key=lambda kv: abs(kv[1]), reverse=True)

    # Flag counts across all rows.
    flag_counter: Dict[str, int] = {}
    for r in flat:
        for flag in r.flags:
            flag_counter[flag] = flag_counter.get(flag, 0) + 1
    flag_counts = sorted(flag_counter.items(), key=lambda kv: kv[1], reverse=True)

    # Write JSON (raw extracted features).
    payload = {
        "root": str(root),
        "dataset": args.dataset,
        "split": args.split,
        "k": k,
        "runs": [run_id for run_id, _ in runs],
        "records": [asdict(r) for r in flat],
    }
    features_path.parent.mkdir(parents=True, exist_ok=True)
    features_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Write a short markdown report.
    _render_markdown_report(
        root=root,
        mode="(cwd)",
        dataset=args.dataset,
        split=args.split,
        k=k,
        run_records=run_records,
        per_instance=per_instance,
        correlations=correlations,
        flag_counts=flag_counts,
        out_path=report_path,
        top_outliers=int(args.top_outliers),
    )

    learning_rows, meta = _derive_learning_rows(payload["records"])
    _write_pairs_outputs(
        out_jsonl=pairs_path,
        out_md=pairs_md,
        rows=learning_rows,
        ratio_threshold=float(args.pair_ratio_threshold),
    )

    rules_written = False
    if args.learn_rules:
        detectors = [
            InefficiencyDetector(
                ratio_threshold=float(args.ineff_ratio_threshold),
                global_quantile=(float(args.ineff_global_quantile) if args.ineff_global_quantile is not None else None),
            ),
            FailureDetector(),
            OutputBloatDetector(quantile=0.9),
            RetryWasteDetector(quantile=0.9),
            SearchWasteDetector(rg_calls_q=0.9, zero_hit_ratio_q=0.75),
        ]
        for det in detectors:
            det.calibrate(learning_rows)
        rules_by_detector = {}
        for det in detectors:
            min_precision = float(args.min_rule_precision)
            if det.name == "failure":
                min_precision = max(0.5, min_precision - 0.15)
            rules_by_detector[det.name] = det.learn(
                learning_rows,
                max_rules=int(args.max_rules),
                min_support=int(args.min_rule_support),
                min_precision=min_precision,
            )
        detector_rules_json.parent.mkdir(parents=True, exist_ok=True)
        save_detectors_rules(
            detector_rules_json,
            meta=meta,
            detectors=detectors,
            rules_by_detector=rules_by_detector,
        )
        detector_rules_md.parent.mkdir(parents=True, exist_ok=True)
        write_detectors_summary_md(
            detector_rules_md,
            meta=meta,
            payload=json.loads(detector_rules_json.read_text(encoding="utf-8")),
        )
        rules_written = True

    if rules_written:
        print(
            f"[ok] outputs in `{out_dir}` (features, report, pairs, detector rules)"
        )
    else:
        print(f"[ok] outputs in `{out_dir}` (features, report, pairs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
