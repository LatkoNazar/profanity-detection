import argparse
import ast
import difflib
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import tokenize


def git(*args):
    return subprocess.check_output(["git", *args])


def paths(*args):
    return os.fsdecode(git(*args)).split("\0")[:-1]


def baseline():
    ref = os.getenv("BASE_REF") or "main"
    if not os.getenv("BASE_REF") and not git("rev-list", "--all", "--max-count=1"):
        return None, {}
    base = git("merge-base", "--", ref, "HEAD").decode().strip()
    changes = iter(paths("diff", "--name-status", "-z", "-M", base, "--"))
    previous = {}
    for status in changes:
        name = next(changes)
        if status.startswith("R"):
            previous[next(changes)] = name
        else:
            previous[name] = None if status == "A" else name
    return base, previous


def comments(path, data, original):
    lines = difflib.SequenceMatcher(None, original.splitlines(), data.splitlines(), autojunk=False)
    unchanged = {n for _, start, length in lines.get_matching_blocks()
                 for n in range(start + 1, start + length + 1)}
    for token in tokenize.tokenize(io.BytesIO(data).readline):
        line, column = token.start
        if token.type != tokenize.COMMENT or line in unchanged:
            continue
        if column == 0 and line == 1 and re.fullmatch(r"#!(?:/usr/bin/env |/usr/bin/)python3?", token.string):
            continue
        if column == 0 and line <= 2 and re.fullmatch(r"# (?:-\*- )?coding[:=] *[\w.-]+(?: -\*-)?", token.string):
            continue
        if column == 0 and line <= 4 and re.fullmatch(r"# SPDX-(?:License-Identifier|FileCopyrightText): .+", token.string):
            continue
        yield f"{path}:{line}:{column + 1}: prose comments are prohibited"


def boundaries(path, data):
    owner = path.parts[:2] if len(path.parts) > 2 else None
    for node in ast.walk(ast.parse(data, filename=str(path))):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            prefix = list(path.parts[:-node.level]) if node.level else []
            names = [".".join([*prefix, node.module or "", alias.name]).replace("..", ".")
                     for alias in node.names]
        else:
            continue
        for name in names:
            match name.split("."):
                case ["modules" | "approaches" | "shared" as root, domain, "internal", *_] if (root, domain) != owner:
                    yield f"{path}:{node.lineno}:{node.col_offset + 1}: import {root}.{domain}.facade instead"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["comments", "verify"])
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--affected", action="store_true")
    scope.add_argument("--full", action="store_true")
    scope.add_argument("--module")
    if len(sys.argv) > 1 and sys.argv[1] == "verify":
        scope.add_argument("--contracts-only", action="store_true")
    args = parser.parse_args()
    if getattr(args, "contracts_only", False):
        print("No generated contracts configured.")
        return
    if args.module is not None and not (args.module.isidentifier() and Path("modules", args.module).is_dir()):
        parser.error("unknown module")
    files = sorted(Path(name) for name in paths("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "*.py")
                   if not name.startswith((".agents/", ".codex/", "vendor/")) and Path(name).is_file())
    base, previous = baseline()
    affected = set(previous) | set(paths("ls-files", "-z", "--others", "--exclude-standard"))
    changes = [Path(name) for name in affected if name == ".agents/scripts/check_python.py" or not name.startswith((".agents/", ".codex/"))]
    domains = None
    if args.module:
        domains = {args.module}
    elif args.action == "verify" and not args.full and changes and all(
        len(path.parts) >= 4 and path.parts[0] == "modules" and path.parts[2] == "internal"
        for path in changes
    ):
        domains = {path.parts[1] for path in changes}
    errors = []
    tests = []
    for path in files:
        local = len(path.parts) > 2 and path.parts[0] in {"modules", "tests"}
        if domains and (not local or path.parts[1] not in domains):
            continue
        if args.action == "comments":
            if base and not args.full and str(path) not in affected:
                continue
            old = previous.get(str(path), str(path) if str(path) not in affected else None)
            original = git("show", f"{base}:{old}") if base and old else b""
            errors.extend(comments(path, path.read_bytes(), original))
        else:
            errors.extend(boundaries(path, path.read_bytes()))
            if path.match("test_*.py"):
                tests.append(str(path))
    if errors:
        sys.exit("\n".join(errors))
    if args.action == "verify":
        if tests:
            subprocess.run([sys.executable, "-B", "-m", "unittest", *tests], check=True)
        else:
            print("No Python tests found in scope.")


if __name__ == "__main__":
    try:
        main()
    except (subprocess.CalledProcessError, OSError, SyntaxError, tokenize.TokenError) as error:
        sys.exit(str(error))
