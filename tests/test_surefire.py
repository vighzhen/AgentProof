"""Run the optional Surefire comparator on synthetic local report pairs."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


def case(name, children="", classname="demo.PriceTest"):
    return f'<testcase classname="{classname}" name="{name}">{children}</testcase>'


def suite(*cases, name="demo.PriceTest"):
    return f'<testsuite name="{name}">{"".join(cases)}</testsuite>'


class SurefireTests(unittest.TestCase):
    def run_reports(self, before, after):
        with tempfile.TemporaryDirectory() as directory:
            base, head = (Path(directory) / name for name in ("before.xml", "after.xml"))
            base.write_text(before, encoding="utf-8")
            head.write_text(after, encoding="utf-8")
            return subprocess.run(
                [sys.executable, "-m", "agentproof.surefire", "--base", base,
                 "--head", head, "--scope", "checkout/unit-java"],
                cwd=ROOT, capture_output=True, text=True, timeout=15,
            )

    def test_only_matched_unambiguous_pass_to_skip_is_reported(self):
        before = suite(case("known"), case("missing"), case("flaky", "<flakyFailure/>"),
                       case("retry"), case("duplicate"), case("duplicate"), case("otherClass"),
                       case("headDuplicate"), case("already", "<skipped/>"),
                       case("unknown", "<ambiguousStatus/>"))
        after = suite(case("known", '<skipped message="private fixture"/>'
                                   '<system-out>local output</system-out>'),
                      case("flaky", "<skipped/>"), case("retry", "<flakyError/>"),
                      case("duplicate", "<skipped/>"), case("new", "<skipped/>"),
                      case("otherClass", "<skipped/>", "demo.OtherClass"),
                      case("headDuplicate", "<skipped/>"), case("headDuplicate"),
                      case("already", "<skipped/>"), case("unknown", "<skipped/>"))
        result = self.run_reports(before, after)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "schema_version": 1,
            "scope": "checkout/unit-java",
            "comparison": {"matched": 5, "only_base": 2, "only_head": 2, "ambiguous": 2},
            "findings": [{"level": "advisory", "classname": "demo.PriceTest",
                          "name": "known", "base": "reported-pass", "head": "reported-skip"}],
        })
        self.assertEqual(result.stderr, "")

    def test_empty_findings_distinguish_no_overlap_from_no_change(self):
        for candidate, expected in (
            (suite(case("a")), {"matched": 1, "only_base": 0, "only_head": 0, "ambiguous": 0}),
            (suite(case("b")), {"matched": 0, "only_base": 1, "only_head": 1, "ambiguous": 0}),
            (suite(case("b"), case("b")),
             {"matched": 0, "only_base": 1, "only_head": 0, "ambiguous": 1}),
        ):
            with self.subTest(expected=expected):
                result = self.run_reports(suite(case("a")), candidate)
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report["findings"], [])
                self.assertEqual(report.get("comparison"), expected)

    def test_incomplete_reports_do_not_emit_advisories(self):
        baseline = suite(case("a"))
        for candidate, error in (
            (suite(case("a", "<skipped/>"), name="other"), "report suites differ"),
            ("<testsuites/>", "expected one named testsuite"),
            ("<testsuite name='demo.PriceTest'>", "invalid report XML"),
            ('<?xml version="1.0" encoding="unknown-fixture"?>' + baseline,
             "invalid report XML"),
            ('<?xml version="1.0" encoding="utf-32"?>' + baseline,
             "invalid report XML"),
            ("<!DOCTYPE testsuite>" + baseline, "document types are not supported"),
            (" " * (1024 * 1024) + baseline, "report exceeds 1 MiB limit"),
        ):
            with self.subTest(error=error):
                result = self.run_reports(baseline, candidate)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertIn(error, result.stderr)
