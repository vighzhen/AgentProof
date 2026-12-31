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

    def test_blank_identity_is_incomplete_without_normalizing_valid_names(self):
        for label, invalid in (
            ("suite", suite(case("valid"), name=" &#x9; ")),
            ("classname", suite(case("valid", classname=" &#xA; "))),
            ("name", suite(case("   "))),
        ):
            with self.subTest(label=label):
                result = self.run_reports(invalid, invalid)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("incomplete: base:", result.stderr)
                self.assertNotIn("valid", result.stderr)

        result = self.run_reports(suite(case(" name ")), suite(case("name", "<skipped/>")))
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["comparison"]["matched"], 0)
        self.assertEqual(report["findings"], [])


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

    def test_suite_level_text_does_not_validate_a_partial_report(self):
        before = suite(case("known"))
        after = suite(case("known", "<skipped/>"))
        for side in ("base", "head"):
            for bare in ("private fixture note", "<![CDATA[private fixture note]]>", "&#160;"):
                with self.subTest(side=side, form=bare[:2]):
                    original = before if side == "base" else after
                    damaged = original.replace("</testsuite>", bare + "</testsuite>")
                    result = self.run_reports(damaged if side == "base" else before,
                                              damaged if side == "head" else after)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(result.stderr.strip(),
                                     f"incomplete: {side}: unexpected text in testsuite")
        control = before.replace("</testsuite>", "\n\t<!-- allowed -->\n"
                                 "<system-out>private fixture note</system-out></testsuite>")
        result = self.run_reports(control, after)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(json.loads(result.stdout)["findings"]), 1)
        self.assertNotIn("private fixture note", result.stdout + result.stderr)

    def test_declared_total_counts_rows_not_distinct_test_identities(self):
        before = suite(case("duplicate"), case("duplicate"), case("known"))
        before = before.replace("<testsuite ", '<testsuite tests="3" ')
        after = suite(case("known", "<skipped/>")).replace("<testsuite ", '<testsuite tests="1" ')
        result = self.run_reports(before, after)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["comparison"]["ambiguous"], 1)
        self.assertEqual([item["name"] for item in report["findings"]], ["known"])

    def test_inconsistent_or_invalid_declared_total_is_incomplete(self):
        before = suite(case("known"))
        after = suite(case("known", "<skipped/>"))
        for side in ("base", "head"):
            for declaration in ("0", "2", "-1", "", "not-a-count", "\u0661", "9" * 5000):
                with self.subTest(side=side, length=len(declaration)):
                    modified = (before if side == "base" else after).replace(
                        "<testsuite ", f'<testsuite tests="{declaration}" '
                    )
                    result = self.run_reports(modified if side == "base" else before,
                                              modified if side == "head" else after)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(f"incomplete: {side}:", result.stderr)
                    self.assertNotIn("known", result.stderr)

    def test_declared_skips_must_match_explicit_skipped_rows(self):
        before = suite(case("known"))
        after = suite(case("known", "<skipped/>"))
        for side, report, declaration in (
            ("base", before, "1"), ("head", after, "0"),
            ("head", after, "-1"), ("head", after, "not-a-count"),
        ):
            with self.subTest(side=side, declaration=declaration):
                modified = report.replace("<testsuite ", f'<testsuite skipped="{declaration}" ')
                result = self.run_reports(modified if side == "base" else before,
                                          modified if side == "head" else after)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn(f"incomplete: {side}:", result.stderr)
                self.assertNotIn("known", result.stderr)

    def test_declared_skips_count_duplicate_rows_but_never_match_them(self):
        before = suite(case("known"), case("duplicate"), case("duplicate", "<skipped/>"))
        before = before.replace("<testsuite ", '<testsuite skipped="01" ')
        after = suite(case("known", "<skipped/>"), case("duplicate", "<skipped/>"))
        after = after.replace("<testsuite ", '<testsuite skipped="2" ')
        result = self.run_reports(before, after)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["comparison"]["ambiguous"], 1)
        self.assertEqual([item["name"] for item in report["findings"]], ["known"])

    def test_declared_failure_and_error_counts_cannot_hide_incomplete_evidence(self):
        before = suite(case("known"))
        after = suite(case("known", "<skipped/>"))
        for attribute, marker in (("failures", "failure"), ("errors", "error")):
            for side, report, declaration in (
                ("base", before, "1"),
                ("base", before, "not-a-count"),
                ("head", suite(case("known", "<skipped/>"), case("other", f"<{marker}/>")), "0"),
            ):
                with self.subTest(attribute=attribute, side=side, declaration=declaration):
                    modified = report.replace("<testsuite ", f'<testsuite {attribute}="{declaration}" ')
                    result = self.run_reports(modified if side == "base" else before,
                                              modified if side == "head" else after)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(f"incomplete: {side}:", result.stderr)
                    self.assertNotIn("known", result.stderr)

    def test_final_failure_counts_do_not_treat_reruns_as_new_test_rows(self):
        cases = (case("assertion", "<failure/><rerunFailure/>"),
                 case("runtime", "<error/><rerunError/>"),
                 case("flaky", "<flakyFailure/>"), case("known"))
        before = suite(*cases).replace("<testsuite ", '<testsuite tests="4" failures="1" errors="1" ')
        after = suite(*cases[:-1], case("known", "<skipped/>")).replace(
            "<testsuite ", '<testsuite tests="4" failures="1" errors="1" skipped="1" ')
        result = self.run_reports(before, after)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["comparison"]["matched"], 4)
        self.assertEqual([item["name"] for item in report["findings"]], ["known"])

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

    def test_nested_suite_or_testcase_is_incomplete_even_without_declared_counts(self):
        before = suite(case("known"))
        skipped = case("known", "<skipped/>")
        for unsupported in (
            suite(suite(skipped, name="private-fixture")),
            suite(f"<testsuites>{suite(skipped, name='private-fixture')}</testsuites>"),
            suite(f"<rows>{skipped}</rows>"),
            suite('<n:testcase xmlns:n="urn:fixture" classname="demo.PriceTest" name="known"/>'),
            suite(case("parent", skipped)),
        ):
            for side in ("base", "head"):
                with self.subTest(side=side, shape=unsupported):
                    result = self.run_reports(unsupported if side == "base" else before,
                                              unsupported if side == "head" else before)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(result.stderr.strip(),
                                     f"incomplete: {side}: nested suite or misplaced testcase")

    def test_console_output_that_mentions_report_tags_does_not_create_rows(self):
        logs = (
            "<system-out><![CDATA[<testsuite><testcase/></testsuite>]]></system-out>"
            "<system-err>&lt;testcase/&gt;</system-err>"
        )
        before = suite('<properties><property name="os" value="demo"/></properties>',
                       logs, case("known", logs))
        after = suite(case("known", "<skipped/>" + logs))
        result = self.run_reports(before, after)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([item["name"] for item in json.loads(result.stdout)["findings"]], ["known"])

    def test_bare_testcase_text_is_not_passing_evidence(self):
        valid = suite(case("known", "<skipped/>"))
        for body in ("private-fixture", "<![CDATA[private-fixture]]>", "&#xA0;"):
            for side in ("base", "head"):
                with self.subTest(side=side, body=body):
                    invalid = suite(case("known", body))
                    result = self.run_reports(
                        invalid if side == "base" else valid,
                        invalid if side == "head" else valid,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(
                        result.stderr.strip(),
                        f"incomplete: {side}: unexpected text in testcase",
                    )
        result = self.run_reports(
            suite(case("known", "\n\t<!-- local note -->\n<system-out>log</system-out>")),
            valid,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([item["name"] for item in json.loads(result.stdout)["findings"]], ["known"])
