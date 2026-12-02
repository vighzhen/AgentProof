"""Compare one explicitly scoped pair of local Maven Surefire XML reports."""

import argparse
import json
from pathlib import Path
import sys
from xml.parsers import expat


MAX_REPORT_BYTES = 1024 * 1024
OUTPUT_TAGS = {"system-out", "system-err"}


class ReportError(Exception):
    """The selected report pair cannot support a comparison."""


def read_report(path):
    try:
        if not path.is_file():
            raise ReportError("expected a regular report file")
        with path.open("rb") as stream:
            data = stream.read(MAX_REPORT_BYTES + 1)
    except OSError as exc:
        raise ReportError("could not read report") from exc
    if len(data) > MAX_REPORT_BYTES:
        raise ReportError("report exceeds 1 MiB limit")

    depth = 0
    suite = None
    declared_counts = {}
    row_counts = dict.fromkeys(("tests", "skipped", "failures", "errors"), 0)
    case = None
    states = []
    cases = {}

    def start(tag, attributes):
        nonlocal depth, suite, case, states
        depth += 1
        if depth == 1:
            suite = attributes.get("name")
            if tag != "testsuite" or not suite or not suite.strip():
                raise ReportError("expected one named testsuite")
            declared_counts.update((key, attributes[key]) for key in row_counts if key in attributes)
        elif depth == 2 and tag == "testcase":
            row_counts["tests"] += 1
            case = (attributes.get("classname"), attributes.get("name"))
            if any(not part or not part.strip() for part in case):
                raise ReportError("testcase needs classname and name")
            states = []
        elif tag.rsplit(" ", 1)[-1] in {"testsuite", "testsuites", "testcase"}:
            # Do not silently discard rows from an unsupported report layout.
            raise ReportError("nested suite or misplaced testcase")
        elif depth == 3 and case is not None and tag not in OUTPUT_TAGS:
            states.append(tag)

    def end(tag):
        nonlocal depth, case
        if depth == 2 and case is not None:
            for marker, key in (("skipped", "skipped"), ("failure", "failures"), ("error", "errors")):
                if marker in states:
                    row_counts[key] += 1
            # Repeated case identities are ambiguous regardless of status.
            status = "passed" if not states else "skipped" if states == ["skipped"] else "other"
            cases[case] = status if case not in cases else "ambiguous"
            case = None
        depth -= 1

    def character_data(value):
        if not value.strip(" \t\r\n"):
            return
        if depth == 1:
            raise ReportError("unexpected text in testsuite")
        if depth == 2 and case is not None:
            raise ReportError("unexpected text in testcase")

    def reject_doctype(*_args):
        raise ReportError("document types are not supported")

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = character_data
    parser.StartDoctypeDeclHandler = reject_doctype
    try:
        parser.Parse(data, True)
    except (expat.ExpatError, LookupError, ValueError) as exc:
        raise ReportError("invalid report XML") from exc
    for key, declared in declared_counts.items():
        counted = row_counts[key]
        label = "test" if key == "tests" else key
        if not declared.isascii() or not declared.isdigit():
            raise ReportError(f"invalid declared {label} count")
        # Compare normalized decimal strings, without parsing unbounded integers.
        if (declared.lstrip("0") or "0") != str(counted):
            raise ReportError(f"declared {label} count does not match testcase rows")
    return suite, cases


def compare(base_path, head_path, scope):
    reports = []
    for side, path in (("base", base_path), ("head", head_path)):
        try:
            reports.append(read_report(path))
        except ReportError as exc:
            raise ReportError(f"{side}: {exc}") from exc
    (old_suite, old_cases), (new_suite, new_cases) = reports
    if old_suite != new_suite:
        raise ReportError("report suites differ; compare the same module and job")
    ambiguous = {key for cases in (old_cases, new_cases) for key, status in cases.items()
                 if status == "ambiguous"}
    old_keys = old_cases.keys() - ambiguous
    new_keys = new_cases.keys() - ambiguous
    matched = old_keys & new_keys
    comparison = {"matched": len(matched), "only_base": len(old_keys - new_keys),
                  "only_head": len(new_keys - old_keys), "ambiguous": len(ambiguous)}
    findings = [
        {"level": "advisory", "classname": classname, "name": name,
         "base": "reported-pass", "head": "reported-skip"}
        for classname, name in sorted(matched)
        if old_cases[classname, name] == "passed" and new_cases[classname, name] == "skipped"
    ]
    return {"schema_version": 1, "scope": scope, "comparison": comparison, "findings": findings}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True, help="baseline report file")
    parser.add_argument("--head", type=Path, required=True, help="candidate report file")
    parser.add_argument("--scope", required=True, help="caller-verified same module and job")
    args = parser.parse_args(argv)
    if not args.scope.strip():
        parser.error("--scope must not be empty")
    try:
        report = compare(args.base, args.head, args.scope)
    except ReportError as exc:
        print(f"incomplete: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
