"""Offline advisory checker. Never executes content from either revision."""
import argparse
import ast
from collections import Counter
import json
import os
import re
import subprocess
import sys


class ScanError(Exception):
    """The comparison could not be completed."""


MAX_FILES = 250
MAX_BLOB = 512 * 1024
OID = re.compile(rb"[a-f0-9]{40}|[a-f0-9]{64}")


def git(repo, *args):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env["GIT_ALLOW_PROTOCOL"] = ""
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", "--literal-pathspecs", "-C", repo, *args],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=12,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ScanError("Git unavailable or timed out") from exc
    if result.returncode:
        raise ScanError(f"Git {args[0]} failed (exit {result.returncode})")
    return result.stdout


def resolve(repo, ref):
    oid = git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").strip()
    if not OID.fullmatch(oid):
        raise ScanError("Git did not resolve exactly one commit")
    return oid.decode("ascii")


def snapshot(repo, path, oid):
    entry = git(repo, "ls-tree", "-z", oid, "--", path)
    if entry.count(b"\0") != 1 or b"\t" not in entry:
        raise ScanError("expected one literal tree entry")
    metadata, _ = entry[:-1].split(b"\t", 1)
    mode, kind, blob = metadata.split()
    if mode not in (b"100644", b"100755") or kind != b"blob":
        return None
    if not OID.fullmatch(blob):
        raise ScanError("invalid blob identity")
    name = blob.decode("ascii")
    size = int(git(repo, "cat-file", "-s", name))
    if size > MAX_BLOB:
        raise ScanError("test file exceeds size limit")
    return git(repo, "cat-file", "blob", name)


FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
NEW_SCOPE = (*FUNCTIONS, ast.ClassDef, ast.Lambda)


def bare_assertions(function):
    nodes = list(function.body)
    count = 0
    while nodes:
        node = nodes.pop()
        if isinstance(node, NEW_SCOPE):
            continue
        if isinstance(node, ast.Assert):
            count += 1
        nodes.extend(ast.iter_child_nodes(node))
    return count


def tests_in(source):
    top = ast.parse(source)
    entries = []
    for node in top.body:
        if isinstance(node, FUNCTIONS) and node.name.startswith("test_"):
            entries.append((node.name, node))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            entries.extend(
                (node.name + "." + method.name, method)
                for method in node.body
                if isinstance(method, FUNCTIONS) and method.name.startswith("test_")
            )
    counts = Counter(key for key, _ in entries)
    return {
        key: (node.lineno, bare_assertions(node))
        for key, node in entries if counts[key] == 1
    }


def test_path(path):
    name = path.rsplit("/", 1)[-1]
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def scan(repo, base, head):
    base = resolve(repo, base)
    head = resolve(repo, head)
    output = git(
        repo, "diff-tree", "-r", "--no-commit-id", "--no-renames", "--no-ext-diff",
        "--no-textconv", "--name-only", "-z", "--diff-filter=M", base, head, "--",
    )
    paths = [p for p in map(os.fsdecode, output.split(b"\0")) if test_path(p)]
    if len(paths) > MAX_FILES:
        raise ScanError("too many modified test files")
    report = {"schema_version": 1, "base": base, "head": head,
              "findings": [], "incomplete": [], "compared_files": 0,
              "skipped_nonregular": 0}
    for path in paths:
        try:
            old, new = snapshot(repo, path, base), snapshot(repo, path, head)
            if old is None or new is None:
                report["skipped_nonregular"] += 1
                continue
            before, after = tests_in(old), tests_in(new)
        except (ScanError, SyntaxError, ValueError, RecursionError) as exc:
            reason = str(exc) if isinstance(exc, ScanError) else "could not parse a snapshot"
            report["incomplete"].append({"path": path, "reason": reason})
            continue
        report["compared_files"] += 1
        for key in sorted(before.keys() & after.keys()):
            old_line, old_count = before[key]
            new_line, new_count = after[key]
            if new_count < old_count:
                report["findings"].append({
                    "rule": "AP-T001", "level": "advisory", "path": path,
                    "test": key, "base_line": old_line, "head_line": new_line,
                    "before": old_count, "after": new_count,
                })
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", help="path to a local Git repository")
    parser.add_argument("--base", required=True, help="trusted base commit")
    parser.add_argument("--head", default="HEAD", help="candidate commit (default: HEAD)")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        report = scan(args.repo, args.base, args.head)
    except ScanError as exc:
        if args.format == "json":
            print(json.dumps({"schema_version": 1, "error": str(exc)}))
        else:
            print(f"incomplete: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(report, indent=2))
    else:
        print(f"{report['compared_files']} test file(s) compared; "
              f"{len(report['findings'])} advisory finding(s)")
        for item in report["findings"]:
            print(f"{item['rule']} {ascii(item['path'])}:{item['head_line']} "
                  f"{ascii(item['test'])}: bare assert count "
                  f"{item['before']} -> {item['after']}")
        for item in report["incomplete"]:
            print(f"incomplete: {ascii(item['path'])}: {item['reason']}", file=sys.stderr)
    return 2 if report["incomplete"] else 0
