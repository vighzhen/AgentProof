"""Compare two local Git commits for reviewable changes."""
import argparse
import ast
from collections import defaultdict
import json
import sys
import warnings

from .assertion_pairs import compare_assertions
from .catches import compare_catches
from .coverage import compare_coverage, tomllib
from .gitio import ScanError, changes, read_blob, read_root_file, resolve
from .protected import protected_finding, protected_paths
from .testsyntax import tests_in


MAX_FILES = 250


def test_path(path):
    name = path.rsplit("/", 1)[-1]
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def collect_coverage(repo, base, head, report, path):
    # A recursive Git diff represents a file-to-directory change as delete plus children.
    values = []
    for side, commit in (("base", base), ("head", head)):
        try:
            values.append(read_root_file(repo, commit, path))
        except ScanError as exc:
            report["incomplete"].append({"path": path, "side": side, "reason": str(exc)})
    if len(values) == 2:
        findings, errors = compare_coverage(path, *values)
        report["findings"].extend(findings)
        report["incomplete"].extend(errors)


def python_pair(repo, change, incomplete, is_test):
    values = []
    for side, oid, mode in (("base", change.old_oid, change.old_mode),
                            ("head", change.new_oid, change.new_mode)):
        try:
            if mode == "000000":
                values.append(None)
                continue
            source = read_blob(repo, oid)
            values.append(parse_python(source, is_test))
        except (ScanError, SyntaxError, ValueError, RecursionError) as exc:
            reason = str(exc) if isinstance(exc, ScanError) else "could not parse a snapshot"
            entry = {"path": change.path, "side": side, "reason": reason}
            if isinstance(exc, SyntaxError) and exc.lineno and exc.lineno > 0:
                entry["line"] = exc.lineno
            incomplete.append(entry)
    return values if len(values) == 2 else None


def parse_python(source, include_tests):
    # The parser can issue warnings containing excerpts. Reports carry locations only.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        tree = ast.parse(source)
        # AST parsing omits scope checks for return/break. Compile without execution.
        compile(tree, "<git snapshot>", "exec", dont_inherit=True)
    return tree, tests_in(tree) if include_tests else None


def classes_with_bases(tree):
    if tree is None:
        return set()
    return {node.name for node in tree.body if isinstance(node, ast.ClassDef) and node.bases}


def remember_tests(path, old_index, new_index, before, after, ambiguous, old_tree, new_tree):
    old, old_ambiguous = old_index or ({}, set())
    new, new_ambiguous = new_index or ({}, set())
    ambiguous_names = old_ambiguous | new_ambiguous
    old_derived, new_derived = classes_with_bases(old_tree), classes_with_bases(new_tree)
    for name in old.keys() | new.keys():
        old_defs, new_defs = old.get(name, []), new.get(name, [])
        # A class rebinding can make even disjoint method names ambiguous.
        owner, separator, _ = name.partition(".")
        # Dropping a local override can expose an inherited method. Do not
        # import the module or guess what its bases actually collect.
        maybe_inherited = separator and (
            (not old_defs and owner in old_derived) or (not new_defs and owner in new_derived)
        )
        if name in ambiguous_names or (separator and owner in ambiguous_names) or maybe_inherited:
            ambiguous.update(test.fingerprint for test in old_defs + new_defs)
            # Scoped tuples cannot suppress the original byte-digest findings.
            ambiguous.update((path, name.rpartition(".")[0], test.body_key)
                             for test in old_defs + new_defs)
            continue
        key = (path, name)
        if old_defs:
            before[key] = old_defs[0]
        if new_defs:
            after[key] = new_defs[0]


def collect_python(repo, change, report, before, after, ambiguous):
    is_test = test_path(change.path)
    pair = python_pair(repo, change, report["incomplete"], is_test)
    if pair is None:
        return
    (old_tree, old_tests), (new_tree, new_tests) = (value or (None, None) for value in pair)
    if is_test:
        report["compared_files"] += 1
        unknown = [side for side, tree, tests in
                   (("base", old_tree, old_tests), ("head", new_tree, new_tests))
                   if tree is not None and tests is None]
        if unknown:
            report["incomplete"].extend(
                {"path": change.path, "side": side,
                 "reason": "wildcard import may replace collected test bindings"}
                for side in unknown
            )
        else:
            remember_tests(change.path, old_tests, new_tests, before, after, ambiguous, old_tree, new_tree)
    if old_tree is None or new_tree is None:
        return
    try:
        report["findings"].extend(compare_catches(change.path, old_tree, new_tree))
        if is_test:
            report["findings"].extend(compare_assertions(change.path, old_tree, new_tree))
    except RecursionError:
        report["incomplete"].append({"path": change.path, "side": "comparison",
                                     "reason": "syntax tree exceeds comparison depth"})
        return
    report["compared_python_pairs"] += 1


def finding(rule, key, base_line, head_line, **evidence):
    path, name = key
    return {"rule": rule, "level": "advisory", "path": path, "test": name,
            "base_line": base_line, "head_line": head_line, **evidence}


def skip_added(findings, key, new, old_key=None, old=None):
    if new.skip is None or (old is not None and old.skip is not None):
        return
    marker, line = new.skip
    item = finding("AP-T003", key, old.line if old else None, line, marker=marker)
    if old_key is not None and old_key != key:
        item.update(base_path=old_key[0], base_test=old_key[1])
    findings.append(item)


def group_by_implementation(tests):
    groups = defaultdict(list)
    for key, test in tests.items():
        groups[test.fingerprint].append(key)
    return groups


def body_groups(tests):
    groups = defaultdict(list)
    for key, test in tests.items():
        path, name = key
        groups[path, name.rpartition(".")[0], test.body_key].append(key)
    return groups


def compare(before, after, ambiguous, incomplete):
    findings = []
    for key in before.keys() & after.keys():
        old, new = before.pop(key), after.pop(key)
        if new.asserts < old.asserts:
            findings.append(finding("AP-T001", key, old.line, new.line,
                                    before=old.asserts, after=new.asserts))
        skip_added(findings, key, new, key, old)

    # A skipped or unreadable changed test path could be the other half of a move.
    if not incomplete:
        old_groups, new_groups = group_by_implementation(before), group_by_implementation(after)
        hints = {}
        old_bodies, new_bodies = body_groups(before), body_groups(after)
        for body in (old_bodies.keys() & new_bodies.keys()) - ambiguous:
            if len(old_bodies[body]) == len(new_bodies[body]) == 1:
                source, target = old_bodies[body][0], new_bodies[body][0]
                candidate = after[target]
                if candidate.fingerprint not in ambiguous and candidate.fingerprint not in old_groups:
                    hints[source] = {"test": target[1], "line": candidate.line}
        for digest in (old_groups.keys() | new_groups.keys()) - ambiguous:
            removed, added = old_groups[digest], new_groups[digest]
            if not added:
                for key in removed:
                    item = finding("AP-T002", key, before[key].line, None)
                    if key in hints:
                        item["same_body_candidate"] = hints[key]
                    findings.append(item)
            elif not removed:
                for key in added:
                    skip_added(findings, key, after[key])
            elif len(removed) == len(added) == 1:
                old_key, new_key = removed[0], added[0]
                skip_added(findings, new_key, after[new_key], old_key, before[old_key])
            # Multiple indistinguishable candidates cannot establish a move or deletion.

    return findings


def scan(repo, base, head, protect=(), *, coverage_pyproject=False):
    if coverage_pyproject and tomllib is None:
        raise ScanError("--coverage-pyproject requires Python 3.11 or newer")
    try:
        base = resolve(repo, base)
    except ScanError as exc:
        raise ScanError(f"cannot resolve base {ascii(base)} locally: {exc}") from exc
    try:
        head = resolve(repo, head)
    except ScanError as exc:
        raise ScanError(f"cannot resolve head {ascii(head)} locally: {exc}") from exc
    report = {"schema_version": 1, "base": base, "head": head,
              "findings": [], "incomplete": [], "compared_files": 0, "compared_python_pairs": 0,
              "skipped_nonregular": 0}
    before, after, ambiguous = {}, {}, set()
    protected = protected_paths(repo, base, protect)
    paths = []
    coverage_paths = {".coveragerc"}
    if coverage_pyproject:
        coverage_paths.add("pyproject.toml")
    coverage_changed = set()
    for change in changes(repo, base, head):
        item = protected_finding(change, protected)
        if item is not None:
            report["findings"].append(item)
        # Identical regular blobs cannot contribute a source change or an unmatched test.
        # Keep their metadata findings above, but do not parse them or spend the path budget.
        if change.old_oid == change.new_oid and not change.nonregular_sides:
            continue
        # A file/directory transition also changes the exact root entry in the recursive diff.
        if change.path in coverage_paths:
            coverage_changed.add(change.path)
        paired_python = (change.path.endswith(".py") and change.old_mode != "000000"
                         and change.new_mode != "000000" and change.old_oid != change.new_oid)
        if len(paths) <= MAX_FILES and (test_path(change.path) or paired_python):
            paths.append(change)
    for path in sorted(coverage_changed):
        collect_coverage(repo, base, head, report, path)
    if len(paths) > MAX_FILES:
        # Keep metadata and configuration evidence even when no Python pairs can be reviewed.
        reason = f"more than {MAX_FILES} changed Python paths in scope"
        report["error"] = reason
        report["incomplete"].append({"path": ".", "side": "comparison", "reason": reason})
        paths.clear()
    for change in paths:
        nonregular = change.nonregular_sides
        if nonregular:
            report["skipped_nonregular"] += 1
            if test_path(change.path):
                report["incomplete"].extend(
                    {"path": change.path, "side": side, "reason": "nonregular test path; source was not read"}
                    for side in nonregular
                )
            continue
        collect_python(repo, change, report, before, after, ambiguous)
    test_incomplete = any(
        test_path(error["path"]) for error in report["incomplete"]
    )
    report["findings"].extend(compare(before, after, ambiguous, test_incomplete))
    report["findings"].sort(key=lambda item: (item["path"], item.get("test", item.get("scope", "")),
                                              item["rule"], item.get("head_line") or 0))
    return report


def show(report):
    print(f"base {report['base']} -> head {report['head']}")
    print(f"{report['compared_files']} Python test path(s) compared, {report['compared_python_pairs']} Python pair(s), "
          f"{len(report['findings'])} advisory finding(s), "
          f"{report['skipped_nonregular']} nonregular path(s) skipped")
    for item in report["findings"]:
        if item["rule"] == "AP-P001":
            print(f"AP-P001 {ascii(item['path'])}: {item['change_type']} "
                  f"base {item['old_mode']} {item['old_oid']} -> "
                  f"head {item['new_mode']} {item['new_oid']}")
            continue
        if item["rule"] == "AP-T004":
            print(f"AP-T004 {ascii(item['path'])} {ascii(item['test'])}: "
                  f"base line {item['base_line']} {item['old_check']} -> "
                  f"head line {item['head_line']} {item['new_check']}")
            continue
        if item["rule"] == "AP-C001":
            print(f"AP-C001 {ascii(item['path'])} {ascii(item['scope'])}: "
                  f"base line {item['base_line']} -> head line {item['head_line']}, "
                  f"new silent handler ({item['catch']}, {item['fallback']})")
            continue
        if item["rule"] == "AP-P002":
            bl = "base" if item["base_line"] is None else f"base line {item['base_line']}"
            hl = "head" if item["head_line"] is None else f"head line {item['head_line']}"
            candidate = "removed at head" if item["after"] is None else f"{hl} = {item['after']}"
            print(f"AP-P002 {ascii(item['path'])} {item['key']} {item['change_type']}: "
                  f"{bl} = {item['before']} -> {candidate}")
            continue
        if item["rule"] == "AP-T002":
            side = "base"
            message = "baseline test definition has no matching candidate"
            if "same_body_candidate" in item:
                hint = item["same_body_candidate"]
                message += (f"; same body at head line {hint['line']} {ascii(hint['test'])}"
                            " (decorators differ; review required)")
        else:
            side = "head"
            if item["rule"] == "AP-T001":
                message = f"bare assert count {item['before']} -> {item['after']}"
            else:
                message = f"new explicit skip marker: {item['marker']}"
        print(f"{item['rule']} {side} {ascii(item['path'])}:{item[side + '_line']} "
              f"{ascii(item['test'])}: {message}")
    for item in report["incomplete"]:
        location = ascii(item["path"])
        if "line" in item:
            location += f":{item['line']}"
        print(f"incomplete: {item['side']} {location}: {item['reason']}", file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", help="path to a local Git repository")
    parser.add_argument("--base", required=True, help="trusted base commit")
    parser.add_argument("--head", default="HEAD", help="candidate commit (default: HEAD)")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--protect", action="append", default=[], metavar="PATH",
                        help="also protect this literal repository path or subtree (repeatable)")
    parser.add_argument("--coverage-pyproject", action="store_true",
                        help="compare the committed pyproject.toml coverage floor (Python 3.11+)")
    args = parser.parse_args(argv)
    try:
        report = scan(args.repo, args.base, args.head, args.protect,
                      coverage_pyproject=args.coverage_pyproject)
    except ScanError as exc:
        if args.format == "json":
            print(json.dumps({"schema_version": 1, "error": str(exc)}))
        else:
            print(f"incomplete: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(report, indent=2))
    else:
        show(report)
    return 2 if report["incomplete"] else 0
