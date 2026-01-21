#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
import sys
import re
import bashlex
from enum import Enum
from pathlib import Path
from typing import Dict, List, Any, Tuple, Optional, Union, Literal
from pydantic import BaseModel, Field

# Pre-compiled regex for wildcard detection
WILDCARD_PATTERN = re.compile(r'[*?\[\]]')
# --- Global Regex Constants (performance: compiled once) ---
BROKEN_PIPE_RE = re.compile(r"\bbroken pipe\b", flags=re.IGNORECASE)
PIPE_WRITE_ERROR_RE = re.compile(r"^\s*(?:grep|find|xargs|rg|ripgrep):.*\bwrite error\b", flags=re.IGNORECASE)
BINARY_FILE_MATCH_RE = re.compile(r"^Binary file (.+) matches$")
FILE_LINE_RE = re.compile(r"^(?P<file>[^:\n]+):(?P<line>\d+):")
FILE_PREFIX_RE = re.compile(r"^(?P<file>[^:\n]+):(?P<rest>.*)$")
LINE_PREFIX_RE = re.compile(r"^(?P<line>\d+):")

KNOWN_DOT_DIRS = {
    '.git', '.svn', '.hg', '.vscode', '.idea', '.github', 
    '.tox', '.pytest_cache', '.mypy_cache'
}
KNOWN_NO_EXT_FILES = {
    'dockerfile', 'makefile', 'license', 'cname', 'readme', 
    'changelog', 'procfile', 'gemfile', 'jenkinsfile'
}
# Set of recursive options for faster lookup
RECURSIVE_OPTIONS = {"-r", "-R", "--recursive"}

# Set of shell operators for command parsing
GREP_VERBS = {"grep", "egrep", "fgrep", "rg", "ripgrep"}
PIPE_SINK_VERBS = {"head", "tail"}

# Grep-like options that take a following value (or accept --opt=value).
GREP_LIKE_VALUE_OPTS = {
    "-e", "--regexp",            # explicit pattern
    "-f", "--file",              # pattern file
    "-A", "--after-context",
    "-B", "--before-context",
    "-C", "--context",
    "-m", "--max-count",
    "--include", "--exclude", "--exclude-dir",
    "-g", "--glob", "--iglob",   # ripgrep
    "--type", "--type-add",      # ripgrep
    "--max-depth", "--encoding",
}

# xargs options that take a value (we only need a small subset for common cases)
XARGS_VALUE_OPTS = {"-n", "-L", "-P", "-s", "-I", "-E", "--max-args", "--max-lines", "--replace", "--delimiter"}

# Bash write detection heuristics (verb- and redirect-based)
WRITE_VERBS = {
    "touch", "mkdir", "rm", "rmdir", "mv", "cp", "install", "truncate",
    "dd", "tar", "zip", "unzip", "chmod", "chown", "ln",
}
GIT_WRITE_SUBCOMMANDS = {
    "apply", "checkout", "restore", "commit", "reset", "rebase", "merge",
    "cherry-pick", "revert", "add", "rm", "mv", "switch", "pull", "clean",
}
WRITE_REDIRECT_TYPES = {">", ">>", "2>", "2>>", "&>", ">|"}


class Scope(Enum):
    """Enum for action scope types."""
    NONE = "none"
    MODULE = "module"
    SNIPPET = "snippet"  # 统一 snippet 和 code_snippet
    FILE = "file"
    GIT = "git"
    REPO = "repo"
    DIR = "dir"

class ActionModel(BaseModel):
    type: str = "unknown"
    tool: Optional[str] = None
    verb: Optional[str] = None
    query: Optional[str] = None     # Added for grep/rg pattern
    targets: List[str] = Field(default_factory=list)
    other_args: Dict[str, Any] = Field(default_factory=dict)
    scope: Scope = Scope.NONE
    is_write: bool = False
    raw_action: str = ""
    thought: str = ""
    tool_calls_ids: List[str] = Field(default_factory=list)

class ObservationModel(BaseModel):
    type: str
    content: str
    result_kind: str = "unknown"
    signals: List[str] = Field(default_factory=list)
    metrics: Dict[str, Any] = Field(default_factory=dict)
    anchors: Dict[str, Any] = Field(default_factory=dict)
    fingerprint: str = ""

class PhaseModel(BaseModel):
    phase_main: str
    phase_sub: str
    phase: str

class TrajStep(BaseModel):
    event_id: int
    raw_message_index: int
    action: ActionModel
    observation: Optional[ObservationModel] = None
    phase: Optional[str] = None
    phase_main: Optional[str] = None
    phase_sub: Optional[str] = None

class TrajState(BaseModel):
    """Maintain trajectory state for phase classification."""
    has_code_edit: bool = False
    dirty_since_last_test: bool = False
    last_test_fingerprint: str = ""
    last_edit_step_index: int = -1
    current_phase: Optional[str] = None

# ===== TOOL FUNCTION =====

def _safe_bashlex_parse(command: str):
    """Parse bash command into bashlex AST nodes. Return [] on failure."""
    try:
        return bashlex.parse(command)
    except Exception:
        return []

def _safe_parse_tool_args(x) -> dict:
    if isinstance(x, dict): return x
    if isinstance(x, str):
        try:
            return json.loads(x)
        except Exception:
            return {}
    return {}


def _extract_command_parts(cmd_node) -> Tuple[str, List[str], List[str], List[Dict[str, Any]]]:
    """Extract (verb, argv, assignments, redirects) from a bashlex 'command' node.
    
    Return:
        (verb, argv, assignments, redirects)
        verb: main verb of the command, usually the first argv element
        argv: list of arguments ("word"), excluding assignments & redirects
        assignments: list of assignment strings (e.g., "x=1")
        redirects: list of redirect dictionaries (e.g., {"type": ">", "target": "output.txt"})
    Examlpe:
        `ENV_TYPE=prod python main.py --verbose > log.txt`
        (verb, argv, assignments, redirects) = ("python", ["python", "main.py"], ["ENV_TYPE=prod"], [{"type": ">", "target": "log.txt"}])
    """
    argv: List[str] = []
    assignments: List[str] = []
    redirs: List[Dict[str, Any]] = []

    for p in getattr(cmd_node, "parts", []) or []:
        k = getattr(p, "kind", None)

        if k == "word":
            argv.append(getattr(p, "word", ""))

        elif k == "assignment":
            assignments.append(getattr(p, "word", ""))

        elif k == "redirect":
            rtype = getattr(p, "type", None)
            out = getattr(p, "output", None)
            inp = getattr(p, "input", None)

            target = None
            if out is not None:
                if getattr(out, "kind", None) == "word":
                    target = getattr(out, "word", None)
                elif type(out) == int:  # out & inp could be int (e.g., 2>&1)
                    target = str(out)
            if target is None and inp is not None:
                if getattr(inp, "kind", None) == "word":
                    target = getattr(inp, "word", None)
                elif type(inp) == int:
                    target = str(inp)

            # NOTE: For now we don't handle Heredoc because it's not common in SWE.
            redirs.append({
                "type": rtype,
                "target": target,
                # "pos": getattr(p, "pos", None),
            })

    argv = [a for a in argv if a]
    verb = (argv[0] if argv else "")
    return verb, argv, [a for a in assignments if a], redirs


def _flatten_list_or_pipeline(node) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Flatten a bashlex list/pipeline/command node into ordered segments and connectors."""
    segs: List[Dict[str, Any]] = []
    ops: List[str] = []

    kind = getattr(node, "kind", None)
    parts = getattr(node, "parts", []) or []

    if kind == "command":
        verb, argv, assignments, redirs = _extract_command_parts(node)
        segs.append({
            "verb": verb,
            "argv": argv,
            "assignments": assignments,
            "redirs": redirs,
            # "pos": getattr(node, "pos", None),
        })
        return segs, ops

    if kind == "pipeline":
        for p in parts:
            pk = getattr(p, "kind", None)
            if pk == "command":
                verb, argv, assignments, redirs = _extract_command_parts(p)
                segs.append({
                    "verb": verb,
                    "argv": argv,
                    "assignments": assignments,
                    "redirs": redirs,
                    # "pos": getattr(p, "pos", None),
                })
            elif pk == "pipe":
                ops.append(getattr(p, "pipe", "|") or "|")
        return segs, ops

    if kind == "list":
        for p in parts:
            pk = getattr(p, "kind", None)
            if pk in {"command", "pipeline", "list"}:
                s2, o2 = _flatten_list_or_pipeline(p)
                segs.extend(s2)
                ops.extend([x for x in o2 if x])
            elif pk == "operator":
                ops.append(getattr(p, "op", "") or "")
        return segs, ops

    for p in parts:
        s2, o2 = _flatten_list_or_pipeline(p)
        segs.extend(s2)
        ops.extend([x for x in o2 if x])

    return segs, ops


def parse_find_command(argv: List[str]) -> Tuple[List[str], List[str], Dict[str, Union[str, List[str]]], Optional[List[str]]]:
    """Parse a find command into (roots, flags, kv, exec_argv).

    - roots: positional paths immediately after `find` before the expression starts.
    - flags: expression flags like `-type`, `-name` etc that do not take a value (best-effort).
    - kv: mapping for common `-key value` pairs (best-effort). If a key appears multiple times,
          its value will be a list containing all values.
    - exec_argv: argv of `-exec ... \\;` / `-exec ... +` if present (best-effort, first occurrence).

    This is intentionally lightweight: it exists to recover semantic scope (roots) and common `find -exec grep ...` patterns.
    """
    if not argv or argv[0] != "find":
        return [], [], {}, None

    roots: List[str] = []
    flags: List[str] = []
    kv: Dict[str, Union[str, List[str]]] = {}
    exec_argv: Optional[List[str]] = None

    i = 1
    # roots until expression begins
    while i < len(argv):
        tok = argv[i]
        if tok.startswith("-") or tok in {"!", "(", ")"}:
            break
        roots.append(tok)
        i += 1

    takes_value = {
        "-name", "-iname", "-path", "-ipath",
        "-maxdepth", "-mindepth",
        "-type", "-perm",
        "-size", "-mtime", "-mmin", "-ctime", "-cmin", "-atime", "-amin",
        "-user", "-group",
    }

    while i < len(argv):
        tok = argv[i]
        # -exec/-execdir recovery (first occurrence only)
        if tok in {"-exec", "-execdir"} and exec_argv is None:
            j = i + 1
            cmd: List[str] = []
            while j < len(argv):
                t = argv[j]
                if t in {";", "+", "\\;"}:
                    break
                cmd.append(t)
                j += 1
            exec_argv = cmd if cmd else None
            i = j + 1  # skip terminator if present
            continue

        if tok in takes_value:
            if i + 1 < len(argv):
                value = argv[i + 1]
                if tok in kv:
                    # If key already exists, convert to list if needed
                    if isinstance(kv[tok], list):
                        kv[tok].append(value)
                    else:
                        kv[tok] = [kv[tok], value]
                else:
                    kv[tok] = value
                i += 2
                continue
            flags.append(tok)
            i += 1
            continue

        if tok.startswith("-"):
            flags.append(tok)
        i += 1

    return roots, flags, kv, exec_argv


def _strip_leading_cd_prefix(command: str) -> Tuple[str, Optional[str]]:
    """Remove leading `cd <dir> &&` (or `cd <dir> ;`) using AST positions."""
    stripped = command.lstrip()
    if not stripped.startswith("cd"):
        return command, None
    if len(stripped) == 2 or not stripped[2].isspace():
        return command, None
    nodes = _safe_bashlex_parse(command)

    if nodes and getattr(nodes[0], "kind", None) == "list":
        parts = getattr(nodes[0], "parts", [])
        if len(parts) >= 3:
            match parts:
                case [first, op, rest, *_] if (
                    getattr(first, "kind", None) == "command" and
                    len(getattr(first, "parts", [])) >= 2 and
                    getattr(getattr(first, "parts", [])[0], "word", "") == "cd" and
                    getattr(op, "kind", None) == "operator" and
                    getattr(op, "op", None) in {"&&", ";"}
                ):
                    target_dir = first.parts[1].word
                    pos = getattr(rest, "pos", None)
                    cleaned = command[pos[0]:].lstrip()
                    return cleaned, target_dir

    return command, None


def build_bash_compound_info(command: str) -> Dict[str, Any]:
    """Parse a bash command string into a lightweight compound representation.

    Uses bashlex AST to:
      - strip leading `cd <dir> &&/;` prefixes safely
      - flatten compound commands / pipelines into segments + ops
      - enrich grep-like and find segments with structured fields
      - recover common wrappers (xargs grep/rg, find -exec grep/rg) to improve semantic extraction

    Output keys used downstream:
      - segments: list of {verb, argv, assignments, redirs, ...enrichment...}
      - ops: connectors between segments (e.g. |, &&)
      - semantic_index / semantic_verb: chosen "intent" segment (last grep-like if present)
      - stdin_mode + upstream_find_roots: for pipe-driven grep-like commands
      - has_head_tail: pipeline sinks (head/tail) for NON_FATAL Broken pipe filtering
    """
    cleaned, working_dir = _strip_leading_cd_prefix(command)
    nodes = _safe_bashlex_parse(cleaned)

    segments: List[Dict[str, Any]] = []
    ops: List[str] = []

    for n in nodes:
        s2, o2 = _flatten_list_or_pipeline(n)
        segments.extend(s2)
        ops.extend([x for x in o2 if x])

    if not segments:
        return {
            "segments": [],
            "ops": ops,
            "semantic_index": 0,
            "semantic_verb": "",
            "stdin_mode": False,
            "upstream_find_roots": [],
            "has_head_tail": False,
        }
    
    # --- 1) First-pass enrichment for find/grep-like ---
    for seg in segments:
        v = (seg.get("verb") or "")
        argv = seg.get("argv") or []

        if v in GREP_VERBS:
            pattern, paths, options = parse_grep_like_command(argv)
            seg["grep_pattern"] = pattern
            seg["grep_paths"] = paths
            seg["grep_options"] = options

        if v == "find":
            roots, flags, kv, exec_argv = parse_find_command(argv)
            seg["find_roots"] = roots
            seg["find_flags"] = flags
            seg["find_kv"] = kv
            if exec_argv:
                seg["find_exec_argv"] = exec_argv

    # --- 2) Recover common wrappers to improve semantic extraction ---
    def _extract_xargs_inner(argv: List[str]) -> Optional[List[str]]:
        if not argv or argv[0] != "xargs":
            return None
        i = 1
        while i < len(argv):
            tok = argv[i]
            if tok == "--":
                i += 1
                break
            if tok.startswith("-") and tok != "-":
                if tok in XARGS_VALUE_OPTS and i + 1 < len(argv):
                    i += 2
                else:
                    i += 1
                continue
            break
        return argv[i:] if i < len(argv) else None

    for seg in segments:
        # xargs grep/rg wrapper (common: find ... | xargs grep ...)
        if (seg.get("verb") or "") == "xargs":
            inner = _extract_xargs_inner(seg.get("argv") or [])
            if inner and inner[0] in GREP_VERBS:
                seg["wrapper"] = "xargs"
                seg["wrapper_argv"] = seg.get("argv") or []
                seg["verb"] = inner[0]
                seg["argv"] = inner
                pattern, paths, options = parse_grep_like_command(inner)
                seg["grep_pattern"] = pattern
                seg["grep_paths"] = paths
                seg["grep_options"] = options

        # find -exec grep/rg wrapper
        if (seg.get("verb") or "") == "find" and seg.get("find_exec_argv"):
            exec_argv = seg.get("find_exec_argv") or []
            if exec_argv and exec_argv[0] in GREP_VERBS:
                seg["wrapper"] = "find_exec"
                seg["wrapper_argv"] = seg.get("argv") or []
                seg["verb"] = exec_argv[0]
                seg["argv"] = exec_argv
                pattern, paths, options = parse_grep_like_command(exec_argv)
                # '{}' is a placeholder, not a meaningful static path
                paths = [p for p in paths if p not in {"{}"}]
                seg["grep_pattern"] = pattern
                seg["grep_paths"] = paths
                seg["grep_options"] = options

    # --- 3) Semantic selection: prefer the last grep-like segment ---
    # if there is no grep-like segment, then the first segment is the semantic segment
    semantic_index = 0
    for i in range(len(segments) - 1, -1, -1):
        if (segments[i].get("verb") or "") in GREP_VERBS:
            semantic_index = i
            break

    semantic_seg = segments[semantic_index]
    semantic_verb = semantic_seg.get("verb") or ""

    # --- 4) Pipeline sink detection (head/tail) for non-fatal Broken pipe ---
    has_head_tail = any((seg.get("verb") or "") in PIPE_SINK_VERBS for seg in segments)

    # --- 5) stdin-mode inference for grep-like segments that get input from a pipe ---
    stdin_mode = False
    upstream_find_roots: List[str] = []
    if semantic_verb in GREP_VERBS:
        sem_paths = semantic_seg.get("grep_paths") or []
        pipe_in = (semantic_index > 0) and (len(ops) >= semantic_index) and (ops[semantic_index - 1] in {"|", "|&"})
        if not sem_paths and pipe_in:
            stdin_mode = True
            upstream_find_roots = infer_upstream_roots(segments, semantic_index)

    return {
        "segments": segments,
        "ops": ops,
        "semantic_index": semantic_index,
        "semantic_verb": semantic_verb.lower(),
        "stdin_mode": stdin_mode,
        "upstream_find_roots": upstream_find_roots,
        "has_head_tail": has_head_tail,
    }


def infer_upstream_roots(segments: List[Dict[str, Any]], upto_index: int) -> List[str]:
    """Infer an approximate scope (roots/paths) for stdin-mode grep-like segments.

    We walk backwards to find a meaningful producer:
      - find roots
      - grep/rg explicit paths
      - cat <file>
    """
    for i in range(upto_index - 1, -1, -1):
        seg = segments[i]
        if seg.get("find_roots"):
            return [p for p in (seg.get("find_roots") or []) if p]
        if (seg.get("verb") or "") in GREP_VERBS:
            paths = [p for p in (seg.get("grep_paths") or []) if p and p not in {"{}"}]
            if paths:
                return paths
        if (seg.get("verb") or "") == "cat":
            argv = seg.get("argv") or []
            if len(argv) >= 2:
                return [argv[1]]
    return []


def detect_bash_write(compound: Dict[str, Any]) -> bool:
    """Conservative heuristic detection of write operations for bash commands.

    This version is intentionally *not* backward compatible with token-list inputs:
    the pipeline now uses bashlex-derived `compound` consistently.

    Signals:
      - any output redirection (>, >>, 2>, &>, >|)
      - tee
      - common write verbs
      - sed/perl in-place edits
      - git subcommands that modify the worktree/history
    """
    segments = (compound or {}).get("segments") or []
    if not segments:
        return False

    # 1) redirects are the clearest sign of writing
    for seg in segments:
        for r in (seg.get("redirs") or []):
            rtype = (r.get("type") or "").strip()
            if rtype in WRITE_REDIRECT_TYPES:
                return True
            # fallback: any token containing '>' (write) but not '<'
            if ">" in rtype and "<" not in rtype:
                return True

    # 2) tee commonly writes
    for seg in segments:
        if (seg.get("verb") or "").lower() == "tee":
            return True

    # 3) common write verbs and special cases
    for seg in segments:
        v = (seg.get("verb") or "").lower()
        argv = seg.get("argv") or []
        if v in WRITE_VERBS:
            return True
        if v in {"sed", "perl"} and "-i" in argv:
            return True
        if v == "git" and len(argv) > 1 and argv[1].lower() in GIT_WRITE_SUBCOMMANDS:
            return True

    return False


def parse_grep_like_command(argv: List[str]) -> Tuple[Optional[str], List[str], List[str]]:
    """Parse grep/rg/ripgrep argv into (pattern, paths, options).

    Goals:
      - Robust to option/value pairs like `-A 10 -B 10`, `--include=*.py`, options appearing after pattern/path.
      - Avoid treating option values (e.g. `10`, `*.py`) as pattern/paths.

    Note:
      - We do not fully emulate grep's CLI; this is intentionally conservative for downstream semantics.
      - Rare edge cases (paths starting with '-') are not handled unless users add `--`.
    """
    if not argv:
        return None, [], []

    options: List[str] = []
    operands: List[str] = []
    patterns: List[str] = []
    end_of_opts = False

    i = 1
    while i < len(argv):
        tok = argv[i]

        if tok == "--":
            end_of_opts = True
            i += 1
            continue

        # Option parsing (we allow options anywhere; grep/rg accept this in practice)
        if (not end_of_opts) and tok.startswith("-") and tok != "-":
            # --opt=value form
            if tok.startswith("--") and "=" in tok:
                opt, val = tok.split("=", 1)
                options.extend([opt, val])
                if opt in {"--regexp"}:
                    patterns.append(val)
                i += 1
                continue

            # short option with attached value (e.g. -A10, -B5, -m3, -ePAT)
            m = re.match(r"^(-[A-Za-z])(.+)$", tok)
            if m and m.group(1) in GREP_LIKE_VALUE_OPTS:
                opt = m.group(1)
                val = m.group(2)
                options.extend([opt, val])
                if opt == "-e":
                    patterns.append(val)
                i += 1
                continue

            # short/long option that consumes the next token as a value
            if tok in GREP_LIKE_VALUE_OPTS:
                options.append(tok)
                if i + 1 < len(argv):
                    val = argv[i + 1]
                    options.append(val)
                    if tok in {"-e", "--regexp"}:
                        patterns.append(val)
                    i += 2
                else:
                    i += 1
                continue

            # normal flag (no value)
            options.append(tok)
            i += 1
            continue

        # operand (pattern and/or path)
        operands.append(tok)
        i += 1

    # Determine pattern + paths
    if patterns:
        pattern = patterns[0]
        paths = operands[:]  # remaining operands are paths
    else:
        pattern = operands[0] if operands else None
        paths = operands[1:] if len(operands) > 1 else []

    return pattern, paths, options


def determine_path_scope(path: str, check_wildcard: bool = True) -> Scope:
    """Determine if a single target path is a file or directory."""
    if path.strip().endswith(('/', '\\')):
        return Scope.DIR
    # Check for wildcards if requested
    if check_wildcard and WILDCARD_PATTERN.search(path):
        return Scope.DIR
    path_obj = Path(path)
    name_lower = path_obj.name.lower()
    # Check if path has a file extension (and not a hidden file without extension)
    if path_obj.suffix:
        return Scope.FILE
    if name_lower.startswith('.') and name_lower not in KNOWN_DOT_DIRS:
        return Scope.FILE
    if name_lower in KNOWN_NO_EXT_FILES:
        return Scope.FILE
    # fallback: no extension, no startswith('.'), assume directory
    return Scope.DIR


def _has_recursive_flag(options: List[str]) -> bool:
    """Return True if options contain a recursive flag (-r/-R/--recursive) or combined short flags like -rn, -Rf."""
    if not options:
        return False
    for opt in options:
        if opt in RECURSIVE_OPTIONS:
            return True
        # Combined short flags, e.g. "-rn", "-rni", "-Rf".
        if opt.startswith("-") and not opt.startswith("--") and len(opt) > 2:
            body = opt[1:]
            if body.isalpha() and ("r" in body or "R" in body):
                return True
    return False


def determine_operation_scope(targets: List[str], options: List[str]) -> Scope:
    """
    Determine the final operation scope based on targets and options.
    
    Args:
        targets: List of cleaned target paths
        options: List of cleaned option strings
        
    Returns:
        Scope enum value representing the overall operation scope
    """
    # Recursive flags indicate repository-level impact.
    # NOTE: support combined short flags like "-rn" / "-Rf".
    if _has_recursive_flag(options):
        # If we only target explicit files, keep FILE scope; recursion is irrelevant.
        if not targets:
            return Scope.REPO
        if any(determine_path_scope(t) != Scope.FILE for t in targets):
            return Scope.REPO
    if not targets:
        return Scope.NONE
    if len(targets) == 1:
        return determine_path_scope(targets[0])
    else:
        # Multiple targets typically indicate directory/batch operations
        return Scope.DIR


def is_test_file(target: str) -> bool:
    """Determine if a target is a test file based on filename and directory structure."""
    path = Path(target)
    
    # Check filename for test-related patterns
    filename_lower = path.name.lower()
    if "test" in filename_lower:
        return True
    
    # Check if the file is located in a test directory
    test_dirs = ["tests", "test", "testing"]
    return any(part.lower() in test_dirs for part in path.parts)


def is_reproduce_file(target: str) -> bool:
    """Determine if a target is a reproduce file based on filename."""
    path = Path(target)
    
    # REPRO_LIKE = {"reproduce", "repro", "debug", "trace", "verify", "issue"}
    REPRO_LIKE = {"reproduce", "repro", "debug",  "verify"}

    filename_lower = path.name.lower()
    if any(k in filename_lower for k in REPRO_LIKE):
        return True
    return False


def _normalize_text_for_fingerprint(text: str) -> str:
    text = re.sub(r"\x1b\[[0-9;]*[mK]", "", text)  # ANSI
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\bin\s+\d+(?:\.\d+)?s\b", "in <TIME>s", text)
    text = re.sub(r"\b\d+(?:\.\d+)?s\b", "<TIME>s", text)
    text = re.sub(r"0x[0-9a-fA-F]+", "0x<ADDR>", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()

def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()

# ===== PARSE ACTION & OBSERVATION =====

def parse_bash_action(command: str) -> Dict[str, Any]:
    """Parse a bash command string into normalized semantic fields.

    This function centralizes bash parsing so both `tool_calls` and fallback
    action-string paths produce consistent results.

    Returns a dict with keys:
      - compound: result of `build_bash_compound_info(command)`
      - verb: normalized verb (may include "python -m" / "python -c" / "git <subcmd>")
      - query: grep/rg pattern (if applicable)
      - targets: extracted targets (paths/modules/etc.)
      - scope: inferred scope
      - is_write: conservative write detection
    """
    compound = build_bash_compound_info(command)

    segs = compound.get("segments") or []
    semantic_idx = compound.get("semantic_index", 0)
    semantic_seg = segs[semantic_idx] if segs else {}
    semantic_argv = semantic_seg.get("argv") or []
    semantic_verb = compound.get("semantic_verb", "")

    verb_out: str = semantic_verb
    query: Optional[str] = None
    targets: List[str] = []
    scope: Scope = Scope.NONE

    if semantic_verb in GREP_VERBS:
        query = semantic_seg.get("grep_pattern")
        paths = semantic_seg.get("grep_paths") or []
        opts = semantic_seg.get("grep_options") or []

        if compound.get("stdin_mode"):
            upstream_find_roots = compound.get("upstream_find_roots") or []
            targets = upstream_find_roots
            scope = determine_operation_scope(upstream_find_roots, opts) if upstream_find_roots else Scope.NONE
        else:
            # `find -exec grep/rg ...` behaves like a scoped search under find roots
            if (not paths) and semantic_seg.get("wrapper") == "find_exec":
                roots = semantic_seg.get("find_roots") or []
                targets = roots
                scope = determine_operation_scope(roots, opts) if roots else Scope.NONE
            else:
                targets = paths
                # `rg PATTERN` commonly omits paths (implicit repo search)
                if semantic_verb in {"rg", "ripgrep"} and not paths:
                    scope = Scope.REPO
                else:
                    scope = determine_operation_scope(paths, opts)

    elif semantic_verb == "find":
        targets = semantic_seg.get("find_roots") or []
        # `find` with no explicit roots defaults to current directory.
        #  e.g. `find -name "*.py"` ≈ `find . -name "*.py"`
        if not targets:
            targets = ["."]
        scope = Scope.DIR

    elif semantic_verb in {"python", "python3"}:
        if len(semantic_argv) >= 3 and semantic_argv[1] == "-m":
            verb_out = f"{semantic_verb} -m"
            targets = [semantic_argv[2]]
            scope = Scope.MODULE
        elif len(semantic_argv) >= 3 and semantic_argv[1] == "-c":
            verb_out = f"{semantic_verb} -c"
            targets = [" ".join(semantic_argv[2:])]
            scope = Scope.SNIPPET
        elif len(semantic_argv) >= 2:
            targets = [semantic_argv[1]]
            scope = determine_path_scope(semantic_argv[1], check_wildcard=False)
        else:
            targets = []
            scope = Scope.NONE

    elif semantic_verb == "git":
        if len(semantic_argv) >= 2:
            verb_out = f"{semantic_verb} {semantic_argv[1].lower()}"
            targets = semantic_argv[2:]
        scope = Scope.GIT

    else:
        args = semantic_argv[1:]
        # Generic argv parsing: respect `--` end-of-options separator.
        # After `--`, treat everything as positional (targets)
        targets, options = [], []
        after_double_dash = False
        for tok in args:
            if after_double_dash:
                if tok != "--":
                    targets.append(tok)
            elif tok == "--":
                after_double_dash = True
            elif tok.startswith("-"):
                options.append(tok)
            else:
                targets.append(tok)
        scope = determine_operation_scope(targets, options)

    return {
        "compound": compound,
        "verb": verb_out,
        "query": query,
        "targets": targets,
        "scope": scope,
        "is_write": detect_bash_write(compound),
    }


def normalize_action(action_data: Dict[str, Any]) -> ActionModel:
    """Normalize action data from the JSON file into a structured format."""
    normalized = ActionModel(
        raw_action=action_data.get("action", ""),
        thought=action_data.get("thought", ""),
    )
    
    # Process tool_calls if available
    tool_calls = action_data.get("tool_calls")
    # When `Exit due to cost limit`, "tool_calls" is None
    if tool_calls is not None and isinstance(tool_calls, list):
        # NOTE: In fact, SWE-agent can ensure that there is only 1 tool call in each step.
        for tool_call in tool_calls:
            function_info = tool_call.get("function", {})
            tool_name = function_info.get("name", "")
            # NOTE: "arguments" is a JSON string to record tool arguments
            tool_args = _safe_parse_tool_args(function_info.get("arguments", "{}"))
            tool_call_id = tool_call.get("id")
            if tool_call_id:
                normalized.tool_calls_ids.append(tool_call_id)
            
            # Parse arguments for submit commands
            if tool_name == "submit":
                normalized.type = "submit"
                normalized.tool = "submit"
                normalized.verb = "submit"
                normalized.targets = []
            
            # Parse arguments for bash commands
            elif tool_name == "bash":
                normalized.type = "bash"
                normalized.tool = "bash"

                try:
                    command = tool_args.get("command", "")
                    parsed = parse_bash_action(command)
                    normalized.other_args["bash_compound"] = parsed.get("compound")
                    normalized.verb = parsed.get("verb")
                    normalized.query = parsed.get("query")
                    normalized.targets = parsed.get("targets") or []
                    normalized.scope = parsed.get("scope") or Scope.NONE
                    normalized.is_write = bool(parsed.get("is_write"))
                except (json.JSONDecodeError, ValueError):
                    pass
            elif tool_name == "str_replace_editor":
                normalized.type = "editor"
                normalized.tool = "str_replace_editor"
                try:
                    # all str_replace_editor commands has "path" argument
                    command = tool_args.get("command", "")
                    path = tool_args.get("path", "")
                    normalized.verb = command
                    normalized.targets = [path] if path else []
                    # record other arguments (excluding "command" and "path")
                    normalized.other_args.update({
                        k: v for k, v in tool_args.items()
                        if k not in ["command", "path"]
                    })
                    # Determine scope
                    if path:
                        normalized.scope = determine_path_scope(path, check_wildcard=False)
                    # Check if it's a write operation
                    if command in ["create", "str_replace"]:
                        normalized.is_write = True
                except (json.JSONDecodeError, ValueError):
                    pass
    else:
        # Check for cost limit exit
        content = action_data.get("content", "")
        thought = action_data.get("thought", "")
        if tool_calls is None and ("Exit due to cost limit" in content or "Exit due to cost limit" in thought):
            normalized.type = "submit(exit cost)"
            normalized.verb = "exit"

        # NOTE: Fallback to action field if tool_calls not available (almost impossible)
        elif "action" in action_data:
            action = action_data["action"]
            
            # Try to detect tool from action string
            if action == "submit":
                normalized.type = "submit"
                normalized.tool = "submit"
                normalized.verb = "submit"
                normalized.targets = []
            elif action.startswith("str_replace_editor"):
                normalized.type = "editor"
                normalized.tool = "str_replace_editor"
                parts = action.split()
                if len(parts) >= 2:
                    command = parts[1]
                    normalized.verb = command
                    path = ""
                    other_args = {}
                    
                    if len(parts) >= 3:
                        path = parts[2]
                        normalized.targets = [path] if path else []
                        
                        # Determine scope
                        if path:
                            normalized.scope = determine_path_scope(path, check_wildcard=False)
                        
                        # Parse additional parameters
                        i = 3
                        while i < len(parts):
                            arg = parts[i]
                            if arg.startswith("--"):
                                param_name = arg[2:]
                                i += 1
                                if i < len(parts) and not parts[i].startswith("--"):
                                    # Parameter has a value
                                    other_args[param_name] = parts[i]
                                    i += 1
                                else:
                                    # Parameter is a flag
                                    other_args[param_name] = True
                            else:
                                i += 1
                        
                        normalized.other_args.update(other_args)
                    
                    # Check if it's a write operation
                    if command in ["create", "str_replace"]:
                        normalized.is_write = True
            elif action.startswith("bash") or "=" in action or "/" in action:
                normalized.type = "bash"
                normalized.tool = "bash"

                try:
                    parsed = parse_bash_action(action)
                    normalized.other_args["bash_compound"] = parsed.get("compound")
                    normalized.verb = parsed.get("verb")
                    normalized.query = parsed.get("query")
                    normalized.targets = parsed.get("targets") or []
                    normalized.scope = parsed.get("scope") or Scope.NONE
                    normalized.is_write = bool(parsed.get("is_write"))
                except (json.JSONDecodeError, ValueError):
                    pass
    
    return normalized


def _extract_search_partial_error_lines(lines: List[str], limit: int = 20) -> List[str]:
    """Extract diagnostics that explain why a grep-like search is incomplete.

    Typical cases: Permission denied / No such file or directory emitted by grep/rg/find/xargs.
    We keep these lines out of `content` and surface them via anchors.
    """
    out: List[str] = []
    for ln in lines or []:
        s = (ln or "").strip()
        if not s:
            continue
        # Ignore broken pipe / write error noise (common with `| head` / `| tail`)
        if BROKEN_PIPE_RE.search(s) or PIPE_WRITE_ERROR_RE.search(s):
            continue
        low = s.lower()
        if ("permission denied" in low) or ("no such file or directory" in low):
            out.append(s)
            if len(out) >= limit:
                break
    return out


def parse_observation(observation_data: Dict[str, Any], action: Optional[ActionModel] = None) -> ObservationModel:
    """
    Parse observation data from the JSON file into a structured format.
    
    Improvements:
      - Tool-aware parsing (uses `action` when available)
      - More reliable signal extraction (reduces false ERROR)
      - Stable fingerprinting with SHA256 over normalized content
    """
    def _strip_observation_prefix(text: str) -> str:
        if "OBSERVATION:" in text:
            return text.replace("OBSERVATION:", "", 1).strip()
        return text.strip()

    raw_content = observation_data.get("content", "")
    # NOTE: in SWE-agent, observation message's role is always "tool"
    role = observation_data.get("role", "")
    text = _strip_observation_prefix(raw_content)
    lowered = text.lower()
    text_eff = text
    lowered_eff = lowered


    parsed = ObservationModel(
        type="tool_response" if role == "tool" else "observation",
        content=text,  # keep original without prefix
        result_kind="unknown"
    )

    # region 0: Tool-agnostic hints
    if "ran successfully and did not produce any output" in lowered:
        # next_step_no_output_template
        parsed.result_kind = "empty_output"
        parsed.signals.append("EMPTY_OUTPUT")

    if "internet access disabled" in lowered:
        # NOTE: indeed happend in some cases
        parsed.signals.append("ENV_LIMIT")
        parsed.result_kind = "env_limit"

    if ("thank you for your work" in lowered and "list of all of your changes" in lowered) or "diff --git" in lowered:
        # SUBMIT_REVIEW_MESSAGES
        parsed.result_kind = "submit_review_msg"
        parsed.signals.append("HAS_DIFF")

    # ???
    has_success_marker = bool(re.search(r"(^|\n)\s*(✓\s*)?success\b", text, flags=re.IGNORECASE)) or ("our fix works" in lowered)
    if has_success_marker and parsed.result_kind == "unknown":
        parsed.result_kind = "success"
    # endregion 0

    # region 1: Tool-aware parsing
    a_type = action.type if action else None
    verb = action.verb if action else ""
    raw_action = action.raw_action if action else ""
    targets = action.targets if action else []
    query = action.query if action else None
    scope = action.scope if action else None

    other_args = action.other_args if action else {}
    compound = other_args.get("bash_compound") or {}
    has_head_tail = bool(compound.get("has_head_tail")) or ("| head" in raw_action) or ("| tail" in raw_action)
    # Preserve grep diagnostics to distinguish execution errors from content matches later.
    grep_diag_lines: List[str] = []

    all_lines = text.splitlines()
    eff_lines = all_lines
    broken_pipe_lines = [ln for ln in all_lines if BROKEN_PIPE_RE.search(ln)]
    pipe_diag_lines = [ln for ln in all_lines if (BROKEN_PIPE_RE.search(ln) or PIPE_WRITE_ERROR_RE.search(ln))]
    # NOTE: Common when piping into `head`/`tail`: upstream processes report broken pipe / write error.
    if pipe_diag_lines and has_head_tail:
        if broken_pipe_lines:
            parsed.signals.append("NON_FATAL_PIPE_BROKEN")
            parsed.metrics["broken_pipe_line_count"] = len(broken_pipe_lines)
        parsed.metrics["pipe_diag_line_count"] = len(pipe_diag_lines)
        parsed.anchors.setdefault("diagnostics", []).extend(pipe_diag_lines[:20])

        kept = [ln for ln in all_lines if not (BROKEN_PIPE_RE.search(ln) or PIPE_WRITE_ERROR_RE.search(ln))]
        text_eff = "\n".join(kept).strip()
        lowered_eff = text_eff.lower()
        eff_lines = kept

    def _is_grep_like() -> bool:
        if a_type != "bash":
            return False

        if verb in GREP_VERBS:
            return True

        for seg in (compound.get("segments") or []):
            if (seg or {}).get("verb") in GREP_VERBS:
                return True

        if verb == "find" and "grep" in raw_action:
            return True

        return False

    def _looks_like_path_token(tok: str) -> bool:
        s = (tok or "").strip()
        if not s: return False
        if s.startswith("./"): s = s[2:]
        if "/" in s: return True
        return determine_path_scope(s,check_wildcard=False) == Scope.FILE

    if _is_grep_like():
        # Grep-like output forms we support (prioritized):
        #   A) file:line:match  -> search_hit_file_line
        #   B) file:match       -> search_hit_file_only
        #   C) line:match       -> search_hit_line_only (single-file context)
        #   D) path-only list   -> search_hit_file_only
        #   E) non-empty output -> hit (fallback), but avoid calling it a miss
        file_hint: Optional[str] = targets[0] if (scope == Scope.FILE and len(targets) == 1) else None

        diag_prefixes = ("grep:", "find:", "xargs:", "rg:", "ripgrep:")
        diag_lines: List[str] = []
        non_diag_lines: List[str] = []

        for ln in eff_lines:
            s = ln.strip()
            if not s:
                continue
            low = s.lower()
            if low.startswith(diag_prefixes):
                diag_lines.append(s)
                continue
            # Common grep message: "Binary file <path> matches"
            m_bin = BINARY_FILE_MATCH_RE.match(s)
            if m_bin:
                non_diag_lines.append(m_bin.group(1).strip())
                continue
            non_diag_lines.append(s)

        if diag_lines:
            parsed.anchors.setdefault("diagnostics", []).extend(diag_lines[:20])
            grep_diag_lines = diag_lines[:] # copy full grep diagnostics for later use

        # A) file:line:match
        file_lines: List[Dict[str, Any]] = []
        for s in non_diag_lines:
            m = FILE_LINE_RE.match(s)
            if not m:
                continue
            file_lines.append({"file": m.group("file"), "line": int(m.group("line"))})

        if file_lines:
            parsed.result_kind = "search_hit_file_line"
            parsed.signals.extend(["SEARCH_HIT", "HIT"])
            parsed.metrics["hit_file_line_count"] = len(file_lines)
            parsed.anchors["file_lines"] = file_lines[:200]

        # B) file:match (no explicit line number)
        if parsed.result_kind in {"unknown", "empty_output"}:
            files_only: List[str] = []
            for s in non_diag_lines:
                if FILE_LINE_RE.match(s):
                    continue  # already handled by A
                m = FILE_PREFIX_RE.match(s)
                if not m:
                    continue
                f = m.group("file").strip()
                # Heuristic: treat as a file prefix only if it looks like a path or filename
                if f.isdigit():
                    continue
                if _looks_like_path_token(f):
                    files_only.append(f)

            if files_only:
                uniq = list(dict.fromkeys(files_only))
                parsed.result_kind = "search_hit_file_only"
                parsed.signals.extend(["SEARCH_HIT", "HIT"])
                parsed.metrics["hit_file_count"] = len(uniq)
                parsed.anchors["files"] = uniq[:500]

        # C) line:match (single-file context)
        if parsed.result_kind in {"unknown", "empty_output"} and file_hint:
            line_nums: List[int] = []
            for s in non_diag_lines:
                m = LINE_PREFIX_RE.match(s)
                if m:
                    line_nums.append(int(m.group("line")))
            if line_nums:
                parsed.result_kind = "search_hit_line_only"
                parsed.signals.extend(["SEARCH_HIT", "HIT"])
                parsed.anchors["file"] = file_hint
                parsed.anchors["line_numbers"] = line_nums[:200]

        # D) path-only list (e.g., grep -l / rg -l / find|grep pipelines)
        if parsed.result_kind in {"unknown", "empty_output"}:
            files: List[str] = []
            for s in non_diag_lines:
                if ":" in s:
                    continue
                if " " in s or "\t" in s:
                    continue
                if _looks_like_path_token(s):
                    files.append(s)

            if files:
                parsed.result_kind = "search_hit_file_only"
                parsed.signals.extend(["SEARCH_HIT", "HIT"])
                parsed.metrics["hit_file_count"] = len(files)
                parsed.anchors["files"] = files[:500]

        # E) Non-empty output: treat as hit (do not downgrade to MISS just because it isn't file:line:)
        if parsed.result_kind in {"unknown", "empty_output"}:
            if non_diag_lines:
                parsed.result_kind = "search_hit_unstructured"
                parsed.signals.extend(["SEARCH_HIT", "HIT"])
                parsed.metrics["hit_line_count"] = len(non_diag_lines)
                if file_hint:
                    parsed.anchors["file"] = file_hint
                parsed.anchors["sample_lines"] = non_diag_lines[:50]
            else:
                # Only mark a true miss when there is no output at all (after filtering diagnostics).
                if not diag_lines and not text_eff.strip():
                    parsed.result_kind = "search_miss"
                    parsed.signals.extend(["SEARCH_MISS", "MISS"])

    def _is_pytest_like() -> bool:
        if a_type != "bash":
            return False
        if verb == "pytest":
            return True
        if verb in {"python -m", "python3 -m"} and targets and targets[0] == "pytest":
            return True
        return False

    if _is_pytest_like():
        counts = {}
        for key in ["passed", "failed", "skipped", "error", "errors", "xfailed", "xpassed", "deselected"]:
            m = re.search(rf"(\d+)\s+{key}\b", lowered)
            if m:
                counts[key] = int(m.group(1))
        if counts:
            parsed.metrics["pytest_counts"] = counts

        failed_tests = []
        for line in all_lines:
            if line.startswith("FAILED "):
                failed_tests.append(line[len("FAILED "):].strip())
        if failed_tests:
            parsed.anchors["failed_tests"] = failed_tests[:100]

        # ignore xpassed & deselected
        n_failed = counts.get("failed", 0) + counts.get("errors", 0) + counts.get("error", 0)
        n_passed = counts.get("passed", 0)
        n_skipped = counts.get("skipped", 0) + counts.get("xfailed", 0)
        if n_failed > 0 or failed_tests:
            parsed.result_kind = "pytest_fail"
            parsed.signals.append("TEST_FAIL")
        elif n_passed > 0:
            parsed.result_kind = "pytest_pass"
            parsed.signals.append("TEST_PASS")
        elif n_skipped > 0:
            parsed.result_kind = "pytest_skip"
            parsed.signals.append("TEST_SKIP")
        elif "collected 0 items" in lowered or "no tests ran" in lowered:
            parsed.result_kind = "pytest_empty"
            parsed.signals.append("TEST_EMPTY")
        # fallback
        elif not counts:
            if "failed" in lowered and "0 failed" not in lowered:
                parsed.result_kind = "pytest_fail"
                parsed.signals.append("TEST_FAIL")
            elif "passed" in lowered:
                parsed.result_kind = "pytest_pass"
                parsed.signals.append("TEST_PASS")
            elif "skipped" in lowered:
                parsed.result_kind = "pytest_skip"
                parsed.signals.append("TEST_SKIP")
    # Generic unittest / framework-style test output (e.g., Django `python tests/runtests.py ...`)
    def _is_unittest_like() -> bool:
        if a_type != "bash":
            return False
        if not verb.startswith("python"):
            return False
        # Signal from output format
        if re.search(r"\bran\s+\d+\s+tests?\b", lowered):
            return True
        # Or from common runner filenames
        if "runtests.py" in (raw_action or "").lower() or "unittest" in (raw_action or "").lower():
            return True
        return False

    if parsed.result_kind in {"unknown", "empty_output"} and _is_unittest_like():
        ran_tests = None
        m_ran = re.search(r"Ran\s+(?P<n>\d+)\s+tests?\s+in\s+", text)
        if m_ran:
            ran_tests = int(m_ran.group("n"))

        failures = None
        errors = None
        m_failed = re.search(r"FAILED\s*\((?P<body>[^)]+)\)", text)
        if m_failed:
            body = m_failed.group("body")
            m_f = re.search(r"failures\s*=\s*(\d+)", body)
            m_e = re.search(r"errors?\s*=\s*(\d+)", body)
            if m_f:
                failures = int(m_f.group(1))
            if m_e:
                errors = int(m_e.group(1))

        if ran_tests is not None:
            parsed.metrics["unittest_counts"] = {
                "ran": ran_tests,
                "failures": failures if failures is not None else 0,
                "errors": errors if errors is not None else 0,
            }

        is_ok = bool(re.search(r"(^|\n)\s*OK\b", text))
        is_failed = "failed" in lowered and "failed (" in lowered or bool(re.search(r"(^|\n)\s*FAILED\b", text))

        if is_failed:
            parsed.result_kind = "unittest_fail"
            parsed.signals.append("TEST_FAIL")
        elif is_ok and (ran_tests is not None):
            parsed.result_kind = "unittest_pass"
            parsed.signals.append("TEST_PASS")

    if a_type == "editor":
        # str_replace_editor: view, str_replace, create
        if verb == "view":
            if "the files and directories up to 2 levels deep in" in lowered:
                parsed.result_kind = "view_ok"
                parsed.signals.append("VIEW_DIR_OK")
            elif "the result of running `cat -n` on" in lowered:
                parsed.result_kind = "view_ok"
                parsed.signals.append("VIEW_FILE_OK")
            elif re.search(r"file is too large|showing abbrev|abbreviated|eliding lines", lowered):
                parsed.result_kind = "view_truncated"
                parsed.signals.append("VIEW_FILE_TRUNCATED")
            else:
                parsed.result_kind = "view_fail"
                parsed.signals.append("VIEW_FAIL")
        elif verb == "create":
            if "file created successfully" in lowered:
                parsed.result_kind = "create_ok"
                parsed.signals.append("CREATE_OK")
            else:
                parsed.result_kind = "create_fail"
                parsed.signals.append("CREATE_FAIL")
        elif verb == "str_replace":
            if "has been edited" in lowered and "a snippet of" in lowered:
                parsed.result_kind = "replace_ok"
                parsed.signals.append("REPLACE_OK")
            elif "no replacement was performed" in lowered:
                parsed.result_kind = "replace_miss"
                parsed.signals.append("REPLACE_MISS")
            else:
                parsed.result_kind = "replace_fail"
                parsed.signals.append("REPLACE_FAIL")
    # endregion 1

    # region 2: Error detection (conservative)
    # NOTE: For test runners, stack traces are often expected as part of TEST_FAIL and should not be treated as fatal errors.
    is_test_result = (
        "TEST_PASS" in parsed.signals
        or "TEST_FAIL" in parsed.signals
        or parsed.result_kind.startswith(("pytest", "unittest"))
    )
    # Grep/search hits can legitimately coexist with diagnostic text (permission denied, etc.).
    # Keep HIT semantics and record a partial-error signal instead of overriding result_kind to error.
    is_search_hit = parsed.result_kind.startswith("search_hit") # NOTE: for now only grep-like search has `search_hit`.
    fatal_error = False
    if not is_test_result and not is_search_hit:
        if "traceback (most recent call last)" in lowered_eff:
            fatal_error = True
        if re.search(r"(^|\n)\s*syntaxerror\b", lowered_eff):
            fatal_error = True
        if re.search(r"(^|\n)\s*(modulenotfounderror|importerror|assertionerror|typeerror|valueerror|keyerror|indexerror)\b", lowered_eff):
            fatal_error = True

    verb_low = (verb or "").lower()
    is_python_invoke = verb_low.startswith("python")

    # Detect Python CLI errors, and don't consider the result of grep
    python_cli_error_text = is_python_invoke and (
        "no module named" in lowered_eff
        or "is a package and cannot be directly executed" in lowered_eff
        or "can't open file" in lowered_eff
        or "cannot open file" in lowered_eff
    )

    is_grep_action = _is_grep_like()
    search_partial_error_lines: List[str] = []
    if is_grep_action:
        src_lines = grep_diag_lines if grep_diag_lines else eff_lines
        search_partial_error_lines = _extract_search_partial_error_lines(src_lines, limit=20)
    search_partial_error_text = bool(search_partial_error_lines)
    fs_error_text = (
        search_partial_error_text
        if is_grep_action
        else ("permission denied" in lowered_eff or "no such file or directory" in lowered_eff)
    )

    shell_error_text = (
        "command not found" in lowered_eff
        or fs_error_text
        or python_cli_error_text
    )

    def _attach_search_partial_error_info() -> None:
        if "SEARCH_PARTIAL_ERROR" not in parsed.signals:
            parsed.signals.append("SEARCH_PARTIAL_ERROR")
        if not search_partial_error_lines: return
        existing = parsed.anchors.get("search_partial_error_lines")
        if isinstance(existing, list):
            seen = set(existing)
            for ln in search_partial_error_lines:
                if ln not in seen and len(existing) < 20:
                    existing.append(ln)
                    seen.add(ln)
        else:
            parsed.anchors["search_partial_error_lines"] = search_partial_error_lines[:20]
        parsed.metrics["search_partial_error_line_count"] = len(search_partial_error_lines)


    if parsed.result_kind != "submit_review_msg" and not is_test_result:
        if fatal_error:
            if is_search_hit and search_partial_error_text:
                _attach_search_partial_error_info()
            else:
                parsed.signals.append("ERROR")
                if parsed.result_kind in {"unknown", "success"}:
                    parsed.result_kind = "error"
        elif shell_error_text:
            if has_success_marker:
                parsed.signals.append("NON_FATAL_ERROR_TEXT")
            if is_search_hit and search_partial_error_text:
                _attach_search_partial_error_info()       
            if not has_success_marker and not is_search_hit:
                parsed.signals.append("ERROR")
                if parsed.result_kind == "unknown":
                    parsed.result_kind = "error"
        elif a_type != "editor": # editor has file context that may contain error/exception
            has_error_context = False
            # Avoid false positives: grep-like hits may contain the words 'error/exception' as match text.
            if not (_is_grep_like() and str(parsed.result_kind).startswith("search_hit")):
                for line in eff_lines:
                    line_lower = line.lower()
                    # Detect error/exception text with word boundaries to avoid false positives:
                    # - Paths containing "error" (e.g., errorbar3d.png)
                    # - Success phrases like "without error" / "no error occurred"
                    # Real Python exceptions (TypeError, ValueError, Traceback) are handled above by fatal_error detection.
                    if re.search(r"\b(error|exception)\b", line_lower):
                        if re.search(r"\b(no|without)\s+(error|exception)\b", line_lower):
                            continue
                        stripped = line.strip()
                        # Skip if the line looks like a pure path (listing) rather than an error message.
                        # Error messages usually contain ':' or spaces (e.g., '/path: No such file...').
                        if (stripped.startswith("/") or stripped.startswith("./")) and (":" not in stripped) and (" " not in stripped):
                            continue
                        has_error_context = True
                        break

            if has_error_context:
                if has_success_marker:
                    parsed.signals.append("NON_FATAL_ERROR_TEXT")
                if is_search_hit and "SEARCH_PARTIAL_ERROR" not in parsed.signals:
                    parsed.signals.append("SEARCH_PARTIAL_ERROR")
                if not has_success_marker and not is_search_hit:
                    parsed.signals.append("ERROR_TEXT")
                    if parsed.result_kind == "unknown":
                        parsed.result_kind = "error_text"
    # endregion 2

    # region 3: Fingerprint (stable)
    if parsed.result_kind == "search_hit_file_line" and "file_lines" in parsed.anchors:
        fp_basis = "grep|HIT_FILE_LINE|" + "|".join(f'{x["file"]}:{x["line"]}' for x in parsed.anchors["file_lines"])
        parsed.fingerprint = _sha256(fp_basis)

    elif parsed.result_kind == "search_hit_line_only" and "line_numbers" in parsed.anchors:
        file_hint = parsed.anchors.get("file", "")
        fp_basis = "grep|HIT_LINE_ONLY|file=" + str(file_hint) + "|lines=" + "|".join(str(x) for x in parsed.anchors["line_numbers"][:200])
        parsed.fingerprint = _sha256(fp_basis)

    elif parsed.result_kind == "search_hit_file_only" and "files" in parsed.anchors:
        fp_basis = "grep|HIT_FILE_ONLY|" + "|".join(parsed.anchors["files"][:500])
        parsed.fingerprint = _sha256(fp_basis)

    elif parsed.result_kind == "search_miss":
        q = (query or "")
        scope_val = scope.value if isinstance(scope, Scope) else (scope or "")
        fp_basis = (
            "grep|MISS|"
            + f"q={q}|"
            + "paths=" + "|".join(targets[:50]) + "|"
            + f"scope={scope_val}|"
            + f"verb={verb}"
        )
        parsed.fingerprint = _sha256(fp_basis)

    elif parsed.result_kind.startswith("pytest") and "pytest_counts" in parsed.metrics:
        counts = parsed.metrics["pytest_counts"]
        failed_tests = parsed.anchors.get("failed_tests", [])
        fp_basis = "pytest|" + "|".join([f"{k}={counts[k]}" for k in sorted(counts.keys())]) + "|fails=" + "|".join(failed_tests[:50])
        parsed.fingerprint = _sha256(fp_basis)

    elif parsed.result_kind.startswith("unittest") and "unittest_counts" in parsed.metrics:
        c = parsed.metrics["unittest_counts"]
        fp_basis = "unittest|" + "|".join([f"{k}={c.get(k)}" for k in ["ran", "failures", "errors"]])
        parsed.fingerprint = _sha256(fp_basis)

    elif parsed.result_kind in {"replace_miss", "replace_ok", "create_ok"}:
        fp_basis = f"{parsed.result_kind}|targets=" + "|".join(targets[:5])
        parsed.fingerprint = _sha256(fp_basis)

    elif parsed.result_kind == "empty_output":
        fp_basis = f"empty_output|type={a_type}|verb={verb}|targets=" + "|".join(targets[:5])
        parsed.fingerprint = _sha256(fp_basis)

    else:
        parsed.fingerprint = _sha256(_normalize_text_for_fingerprint(text))
    # endregion 3
    return parsed


# ===== PHASE CLASSIFICATION =====

def classify_phase(action: ActionModel, observation: Optional[ObservationModel] = None, state: TrajState = None) -> PhaseModel:
    """Classify an action into a coarse (phase_main) and fine (phase_sub) phase label.

    This is designed to support *downstream* semantic behavior statistics, so we prioritize:
      - RunTests detection (to reset edit/test state and measure "edit→test delay")
      - Locate/Search detection (grep/find pipelines)
      - GenerateFix/Reproduce for editor writes
    """
    def _make(main: str, sub: str, label: Optional[str] = None) -> PhaseModel:
        label = label or main
        return PhaseModel(
            phase_main=main,
            phase_sub=sub,
            phase=f"{label}: {sub.replace('_', ' ')}",
        )

    a_type = action.type
    verb = (action.verb or "").strip()
    targets = action.targets or []
    scope = action.scope
    other_args = action.other_args or {}

    # Default
    phase: Optional[PhaseModel] = _make("Other", "OTHER", "Other")
    
    # ===== STRONG RULES =====
    # Git / Submit / Submit(exit cost) / Clean (bash rm)
    # Ignore git grep, as it almost impossible to happen
    if a_type == "bash" and (verb == "git" or verb.startswith("git ")):
        return _make("Git", "GIT")
    elif a_type == "submit":
        return _make("Submit", "SUBMIT")
    elif a_type == "submit(exit cost)":
        return _make("Submit", "SUBMIT_EXIT_COST")
    elif a_type == "bash" and verb == "rm":
        return _make("Clean", "RM")

    # 1) High-signal non-bash types
    if a_type == "editor":
        if verb == "view":
            if scope == Scope.DIR:
                return _make("Explore", "VIEW_DIR")
            elif scope in [Scope.FILE, Scope.SNIPPET]:
                return _make("Locate", "VIEW_FILE")
        # NOTE: GenerateFix phase & Reproduce phase
        if verb in {"create", "str_replace"}:
            is_test = any(is_test_file(t) for t in targets)
            is_reproduce = any(is_reproduce_file(t) for t in targets)
            if is_test or is_reproduce:
                return _make("Reproduce", "EDIT_REPRO_OR_TEST", "Reproduce")
            return _make("GenerateFix", "EDIT_CODE", "GenerateFix")
        # NOTE: for now, this should not happen.
        return _make("Other", "EDIT_OTHER")

    if a_type != "bash":
        return _make("Other", "NO_BASH")

    # 2) Bash: use compound info when present
    compound = other_args.get("bash_compound") or {}
    segments: List[Dict[str, Any]] = compound.get("segments") or []
    seg_verbs = [(s.get("verb") or "") for s in segments]
    # if len(seg_verbs) > 1:
    #     print("🐟 seg_verbs:", seg_verbs)

    has_grep = (verb in GREP_VERBS) or any(v in GREP_VERBS for v in seg_verbs)
    has_find_ctx = ("find" in seg_verbs) \
        or any((s.get("wrapper") == "find_exec") for s in segments)
    has_find_grep = has_find_ctx and has_grep
    
    # 2.1 RunTests (highest priority for downstream state)
    v_low = verb.lower()
    # NOTE: for now, this should not happen.
    # if v_low in {"pytest", "tox", "nox", "nosetests"}:
    #     return _make("RunTests", "RUN_TEST_COMMAND")

    # python <file> (runtests.py, manage.py test, etc.)
    if v_low in {"python", "python3"}:
        is_testish = any(is_test_file(t) for t in targets) or any("runtests.py" in (t or "").lower() for t in targets)
        if is_testish:
            return _make("RunTests", "RUN_TEST_FILE")

        # `python manage.py test` style (need argv because `targets` keeps only the first operand)
        semantic_idx = int(compound.get("semantic_index", 0) or 0)
        semantic_seg = segments[semantic_idx] if segments else {}
        semantic_argv = semantic_seg.get("argv") or []
        if len(semantic_argv) >= 3 and (semantic_argv[1] or "").endswith("manage.py") and (semantic_argv[2] or "").lower() == "test":
            return _make("RunTests", "RUN_MANAGEPY_TEST")

        # Reproduce scripts (e.g. reproduce_issue.py)
        is_reproduce = any(is_reproduce_file(t) for t in targets)
        if is_reproduce:
            return _make("Reproduce", "RUN_REPRO_SCRIPT", "Reproduce")

        # fallthrough: treat other files as "run python file" (not necessarily tests)
        return _make("Other", "RUN_PYTHON_FILE")
    # python -m <module>
    if v_low in {"python -m", "python3 -m"} and targets:
        mod = (targets[0] or "").lower()
        if mod in {"pytest"}:
            return _make("RunTests", "RUN_PYTEST_MODULE")
        if mod in {"unittest"}:
            return _make("RunTests", "RUN_UNITTEST_MODULE")
        if "test" in mod:
            return _make("RunTests", "RUN_TEST_MODULE")
        # fallthrough: treat other modules as "run module" (not necessarily tests)
        return _make("Other", "RUN_PYTHON_MODULE")
    # python -c <code>
    if v_low in {"python -c", "python3 -c"}:
        return _make("Other", "RUN_PYTHON_CODE")

    # bare runner: ./runtests.py
    # if "runtests.py" in v_low or v_low.endswith("runtests"):
    #     return _make("RunTests", "RUN_TEST_FILE_BARE")

    # 2.2 Locate
    if has_find_grep:
        return _make("Locate", "FIND_GREP")
    if has_grep:
        return _make("Locate", "GREP_FILE")

    # 2.3 Explore / Other (lightweight)
    if verb in {"ls", "tree"}:
        return _make("Explore", "LIST_DIR")
    if verb == "find":
        # a_type == "bash" and verb == "find" and "grep" not in raw_action
        return _make("Explore", "FIND_FILE")

    # Update state (use phase_main, not display label)
    # if state:
    #     phase_main = phase.phase_main
    #     if action.is_write:
    #         state.has_code_edit = True
    #     if phase_main == "RunTests":
    #         state.dirty_since_last_test = False
    #     state.current_phase = phase_main
    
    return phase


# ===== MAIN JSON FILE PROCESSOR =====

def process_json_file(file_path: str, skip_phase_classification: bool = False) -> Dict[str, Any]:
    """
    Process a single JSON file containing agent trajectory data.
    
    Notes:
      - `event_id` is a contiguous 0..N-1 index over ACTION events only.
      - `raw_message_index` keeps the original index in the raw history list.
    """
    with open(file_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    
    processed_steps = []
    state = TrajState()
    
    # Iterate through each step in the JSON data
    event_id = 0
    for raw_i, step in enumerate(data):
        step_type = step.get("message_type", "unknown")
        if step_type != "action":
            continue
        
        # Process action
        normalized_action = normalize_action(step)
        
        # Find corresponding observation if available
        observation = None
        if raw_i + 1 < len(data) and data[raw_i + 1].get("message_type") == "observation":
            observation = parse_observation(data[raw_i + 1], normalized_action)
        
        # Classify phase using action, observation, and current state only if not skipping
        phase_label = None
        phase_main = None
        phase_sub = None
        if not skip_phase_classification:
            phase_struct = classify_phase(normalized_action, observation, state)
            phase_label = phase_struct.phase
            phase_main = phase_struct.phase_main
            phase_sub = phase_struct.phase_sub
            
            
        # Update dirty_since_last_test flag if there's a write operation (regardless of phase classification)
        if normalized_action.is_write:
            state.dirty_since_last_test = True
            state.last_edit_step_index = event_id

        processed_steps.append(TrajStep(
            event_id=event_id,
            raw_message_index=raw_i,
            action=normalized_action,
            observation=observation,
            phase=phase_label,
            phase_main=phase_main,
            phase_sub=phase_sub,
        ))
        event_id += 1
    
    return {
        "file_name": os.path.basename(file_path),
        "steps": processed_steps,
        "total_steps": len(processed_steps)
    }


def main():
    parser = argparse.ArgumentParser(description="Phase A: Data Pipeline for Agent Behavior Modeling")
    parser.add_argument("model", help="Model name to process (e.g., qwen3-coder-flash, deepseek-v3.2)")
    parser.add_argument("--output-dir", default="./phase_a_output", help="Output directory for processed results")
    parser.add_argument("--skip-phase-classification", action="store_true", help="Skip phase classification, only parse action & observation")
    
    args = parser.parse_args()
    
    # Construct path to history directory
    history_dir = f"./data/{args.model}/history"
    # Construct path to output directory: ./phase_a_output/{model}
    output_dir = os.path.join(args.output_dir, args.model)
    os.makedirs(output_dir, exist_ok=True)
    
    if not os.path.exists(history_dir):
        print(f"Error: History directory not found: {history_dir}")
        sys.exit(1)

    
    # Get list of JSON files
    json_files = [f for f in os.listdir(history_dir) if f.endswith(".json")]
    
    print(f"Found {len(json_files)} JSON files in {history_dir}")
    
    # Process each JSON file
    all_processed = []
    failed_files = []
    for i, json_file in enumerate(json_files):
        if i % 10 == 0:
            print(f"Processing file {i+1}/{len(json_files)}: {json_file}")
        
        file_path = os.path.join(history_dir, json_file)
        try:
            processed = process_json_file(file_path, args.skip_phase_classification)
            all_processed.append(processed)

            # Save intermediate results
            output_file = os.path.join(output_dir, f"e_{json_file}")
            with open(output_file, "w", encoding="utf-8") as f:
                json.dump(processed, f, ensure_ascii=False, indent=2, default=lambda x: x.model_dump() if hasattr(x, 'model_dump') else x.value if isinstance(x, Scope) else x)
                    
        except Exception as e:
            print(f"Error processing {json_file}: {str(e)}")
            failed_files.append(json_file)
            continue
    
    # Save failed files list if there are any
    if failed_files:
        failed_file_path = os.path.join(output_dir, f"_failed_files_{args.model}.txt")
        with open(failed_file_path, "w", encoding="utf-8") as f:
            for failed_file in failed_files:
                f.write(failed_file + "\n")
        print(f"\nList of failed files saved to {failed_file_path}")
    
    print(f"\nProcessed {len(all_processed)} out of {len(json_files)} files successfully")
    
    # Generate summary
    summary = {
        "model": args.model,
        "total_files": len(json_files),
        "processed_files": len(all_processed),
        "total_steps": sum(file_data["total_steps"] for file_data in all_processed),
        "action_types": {},
        "phase_distribution": {},
        "phase_main_distribution": {},
    }
    
    # Count action types and phase distribution
    for file_data in all_processed:
        for step in file_data["steps"]:
            action_type = step.action.type
            summary["action_types"][action_type] = summary["action_types"].get(action_type, 0) + 1
            
            # Count phase distribution
            phase = step.phase if step.phase is not None else "Unknown"
            summary["phase_distribution"][phase] = summary["phase_distribution"].get(phase, 0) + 1

            # Count phase distribution (main phase for stats/detectors)
            phase_main = step.phase_main if step.phase_main is not None else "Unknown"
            summary["phase_main_distribution"][phase_main] = summary["phase_main_distribution"].get(phase_main, 0) + 1

    # Sort phase_distribution by key
    summary["phase_distribution"] = {k: summary["phase_distribution"][k] for k in sorted(summary["phase_distribution"].keys())}
    summary["phase_main_distribution"] = {k: summary["phase_main_distribution"][k] for k in sorted(summary["phase_main_distribution"].keys())}

    # Print summary
    print("\nSummary:")
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=lambda x: x.model_dump() if hasattr(x, 'model_dump') else x.value if isinstance(x, Scope) else x))
    
    # Save summary
    summary_file = os.path.join(output_dir, f"_summary.json")
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2, default=lambda x: x.model_dump() if hasattr(x, 'model_dump') else x.value if isinstance(x, Scope) else x)
    print(f"\nSummary saved to {summary_file}")


if __name__ == "__main__":
    main()
