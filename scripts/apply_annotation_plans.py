"""Apply legacy semantic and relation plans to a disposable Python source tree."""
import argparse
import ast
import difflib
import io
import json
import os
import re
import stat
import tempfile
import tokenize
from collections import defaultdict
from pathlib import Path

MARKER = "# === CodeAnchor Plan Annotation ==="
COOKIE = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+")


def load_plans(root, inputs):
    plans = defaultdict(list)
    for path in inputs:
        with path.open(encoding="utf-8-sig") as stream:
            for number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                    rel = Path(record["file_path"])
                    if rel.is_absolute() or ".." in rel.parts or rel.suffix != ".py":
                        raise ValueError("expected a relative Python path")
                    dest = root / rel
                    if dest.resolve() != dest or not dest.is_file():
                        raise ValueError(f"missing or symlinked source {rel}")
                    if not ({"semantic", "relations"} & record.keys()):
                        raise ValueError("missing semantic or relations")
                    plans[dest].append(record)
                except (KeyError, ValueError, TypeError) as exc:
                    raise ValueError(f"{path}:{number}: {exc}") from exc
    return plans


def remove_previous(lines):
    clean = []
    active = False
    for line in lines:
        if line.strip() == MARKER:
            active = not active
        elif not active:
            clean.append(line)
        elif not line.lstrip().startswith("# | "):
            raise ValueError("unexpected content in existing plan block")
    if active:
        raise ValueError("unclosed plan block")
    return clean


class Definitions(ast.NodeVisitor):
    def __init__(self):
        self.stack = []
        self.locations = defaultdict(list)

    def visit_ClassDef(self, node):
        self.stack.append(node.name)
        line = min(d.lineno for d in [node, *node.decorator_list])
        self.locations[".".join(self.stack)].append(line - 1)
        self.generic_visit(node)
        self.stack.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef

    def resolve(self, name):
        hits = [pos for key, positions in self.locations.items()
                if key == name or ("." not in name and key.endswith("." + name))
                for pos in positions]
        if len(hits) != 1:
            raise ValueError(f"missing or ambiguous symbol {name!r}, use a qualified name")
        return hits[0]


def entries(record):
    for kind in ("semantic", "relations"):
        if kind not in record:
            continue
        section = record[kind]
        if not isinstance(section, dict) or not {"file", "functions"} & section.keys():
            raise ValueError(f"invalid {kind} section")
        funcs = section.get("functions", [])
        if not isinstance(funcs, list):
            raise ValueError("functions must be a list")
        for index, item in enumerate([section.get("file", {}), *funcs]):
            if not isinstance(item, dict):
                raise ValueError("expected a plan object")
            name = "<module>" if not index else (
                item.get("qualname_hint") or item.get("qualname") or item.get("name"))
            if not isinstance(name, str) or not name.strip():
                raise ValueError("function entry needs a name")
            if kind == "semantic":
                comment = item.get("comment", "")
                if not isinstance(comment, str):
                    raise ValueError("comment must be text")
                if comment.strip():
                    yield name, comment
            else:
                for key, values in item.items():
                    if key in ("qualname", "name", "qualname_hint"):
                        continue
                    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                        raise ValueError(f"{key} must be a list of strings")
                    if values:
                        yield name, key + ": " + ", ".join(dict.fromkeys(values))


def render(raw, records):
    encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
    original = raw.decode(encoding)
    newline = "\r\n" if "\r\n" in original else "\n"
    lines = remove_previous(original.splitlines(keepends=True))
    clean = "".join(lines)
    tree = ast.parse(clean)
    defs = Definitions()
    defs.visit(tree)
    header = int(bool(lines and lines[0].startswith("#!")))
    for i, line in enumerate(lines[:2]):
        if line.strip() and not line.lstrip().startswith("#"):
            break
        if COOKIE.match(line):
            header = i + 1
    blocks = defaultdict(dict)
    for record in records:
        for name, text in entries(record):
            pos = header if name == "<module>" else defs.resolve(name)
            indent = "" if name == "<module>" else re.match(r"[ \t]*", lines[pos]).group()
            blocks[pos, indent, name][text] = None
    for (pos, indent, _), texts in sorted(blocks.items(), reverse=True):
        body = ["# | " + line for text in texts for line in text.splitlines()]
        if pos and not lines[pos - 1].endswith(("\r", "\n")):
            raise ValueError("cannot insert after unterminated header")
        lines[pos:pos] = [indent + line + newline for line in [MARKER, *body, MARKER]]
    result = "".join(lines).encode(encoding)
    if ast.dump(ast.parse(result)) != ast.dump(ast.parse(raw)):
        raise ValueError("annotation would change Python syntax")
    return result


def apply(root, inputs, dry_run=False):
    changes = {}
    for path, records in load_plans(root.resolve(strict=True), inputs).items():
        raw = path.read_bytes()
        try:
            updated = render(raw, records)
        except (SyntaxError, ValueError) as exc:
            raise ValueError(f"{path}: {exc}") from exc
        if updated != raw:
            changes[path] = updated
            if dry_run:
                encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
                print("".join(difflib.unified_diff(
                    raw.decode(encoding).splitlines(True), updated.decode(encoding).splitlines(True),
                    str(path), str(path))), end="")
    if not dry_run:
        for path, data in changes.items():
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                temp = Path(tmp.name)
                try:
                    tmp.write(data)
                    tmp.close()
                    temp.chmod(stat.S_IMODE(path.stat().st_mode))
                    os.replace(temp, path)
                finally:
                    temp.unlink(missing_ok=True)
    return len(changes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", required=True, type=Path)
    parser.add_argument("--inputs", required=True, nargs="+", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        count = apply(args.dest, args.inputs, args.dry_run)
    except (OSError, ValueError, LookupError) as error:
        parser.error(str(error))
    print(f"{count} file(s) {'would change' if args.dry_run else 'changed'}")
