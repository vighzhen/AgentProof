"""Compare committed .coveragerc values through the public CLI."""
import json

if __package__:
    from .git_fixture import GitFixture
else:
    from git_fixture import GitFixture


class TestCoverage(GitFixture):
    def report(self, base, head="HEAD", code=0):
        result = self.scan(base, head)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        data = json.loads(result.stdout)
        if code == 0:
            self.assertEqual(data["incomplete"], [])
        return data

    def test_decimal_drop_uses_report_section_and_points_to_each_value(self):
        base = self.commit({".coveragerc": """
            [run]
            branch = true
            [report]
              # full-line comment
              FAIL_UNDER = 90.000000000000000001
        """})
        self.commit({".coveragerc": """
            [other]
            fail_under = 1
            [report]
              ; full-line comment
              exclude_also =
                  if TYPE_CHECKING:
              fail_under: 90.000000000000000000
        """})
        self.assertEqual(self.report(base)["findings"], [{
            "rule": "AP-P002", "level": "advisory", "path": ".coveragerc",
            "key": "report.fail_under", "change_type": "lowered",
            "before": "90.000000000000000001", "after": "90.000000000000000000",
            "base_line": 5, "head_line": 7,
        }])

    def test_unicode_whitespace_before_option_delimiters_preserves_threshold(self):
        base = self.commit({".coveragerc": "[report]\nfail_under = 90\n"})
        raised = self.commit({".coveragerc": "[report]\nFAIL_UNDER\u00a0= 95\n"})
        lowered = self.commit({".coveragerc": "[report]\n# moved\nfail_under\u2003: 80\n"})
        self.assertEqual(self.report(base, raised)["findings"], [])
        findings = self.report(raised, lowered)["findings"]
        self.assertEqual([(f["change_type"], f["before"], f["after"],
                           f["base_line"], f["head_line"]) for f in findings],
                         [("lowered", "95", "80", 2, 3)])

    def test_key_or_entire_file_removed_is_located_in_baseline(self):
        base = self.commit({".coveragerc": "[report]\nfail_under = 0\n"})
        no_key = self.commit({".coveragerc": "[other]\nfail_under = 85\n"})
        no_file = self.commit({".coveragerc": None})
        for head in (no_key, no_file):
            with self.subTest(head=head):
                self.assertEqual(self.report(base, head)["findings"], [{
                    "rule": "AP-P002", "level": "advisory", "path": ".coveragerc",
                    "key": "report.fail_under", "change_type": "removed",
                    "before": "0", "after": None, "base_line": 2, "head_line": None,
                }])

    def test_absent_equal_or_raised_threshold_and_nested_config_are_quiet(self):
        absent = self.commit({"nested/.coveragerc": "[report]\nfail_under = 100\n"})
        no_key = self.commit({".coveragerc": "[report]\nprecision = 2\n",
                              "nested/.coveragerc": "[report]\nfail_under = 0\n"})
        first = self.commit({".coveragerc": "[report]\nfail_under = 98\n"})
        equal = self.commit({".coveragerc": "[report]\nfail_under = 98.000\n"})
        raised = self.commit({".coveragerc": "[report]\nfail_under = 100\n"})
        for base, head in ((absent, no_key), (absent, first), (no_key, first),
                           (first, equal), (equal, raised)):
            with self.subTest(base=base, head=head):
                self.assertEqual(self.report(base, head)["findings"], [])

    def test_uncertain_configuration_is_incomplete_and_never_echoes_input(self):
        base = self.commit({".coveragerc": "[report]\nfail_under = 80\n"})
        cases = [
            ("[report]\nfail_under = 70\n[report]\n", 3),
            ("[report]\nfail_under = 70\nFAIL_UNDER = 60\n", 3),
            ("[report]\nfail_under =\n    70\n", 2),
            ("[report]\nprecision = 2\n    fail_under = 70\n", 3),
            ("[report]\nfail_under = $PRIVATE_FIXTURE_VALUE\n", 2),
            ("[report]\nfail_under = 70 # PRIVATE_FIXTURE_VALUE\n", 2),
            ("[report]\nfail_under = 100.00001\n", 2),
            ("[report]\nfail_under = NaN\n", 2),
            ("[report]\nfail_under = -1\n", 2),
            ("[report]\nPRIVATE_FIXTURE_VALUE\n", 2),
            ("[DEFAULT]\nfail_under = 70\n[report]\n", 2),
            ("[report] PRIVATE_FIXTURE_VALUE\nfail_under = 70\n", 1),
            ("[ report ]\nfail_under = 70\n", 1),
        ]
        for source, line in cases:
            with self.subTest(line=line):
                head = self.commit({".coveragerc": source})
                report = self.report(base, head, code=2)
                self.assertEqual(report["findings"], [])
                self.assertEqual(len(report["incomplete"]), 1)
                issue = report["incomplete"][0]
                self.assertEqual((issue["side"], issue["path"], issue["line"]),
                                 ("head", ".coveragerc", line))
                self.assertNotIn("PRIVATE_FIXTURE_VALUE", json.dumps(report))

    def test_unreadable_baseline_cannot_be_reported_as_removed(self):
        base = self.commit({".coveragerc": "[report]\nfail_under = $UNKNOWN\n"})
        self.commit({".coveragerc": None})
        report = self.report(base, code=2)
        self.assertEqual(report["findings"], [])
        self.assertEqual([(i["side"], i["path"], i["line"]) for i in report["incomplete"]],
                         [("base", ".coveragerc", 2)])

    def test_invalid_utf8_identifies_the_side_and_line(self):
        base = self.commit({".coveragerc": "[report]\nfail_under = 80\n"})
        for ending in (b"\n", b"\r\n", b"\r"):
            with self.subTest(ending=ending):
                # Include a UTF-8 BOM; the decoder reports offsets after it.
                source = b"\xef\xbb\xbf" + ending.join((b"[report]", b"#", b"\xff", b""))
                (self.repo / ".coveragerc").write_bytes(source)
                self.git("add", "--", ".coveragerc")
                self.git("commit", "-qm", "invalid configuration encoding")
                report = self.report(base, code=2)
                self.assertEqual(report["findings"], [])
                self.assertEqual([(i["side"], i["line"]) for i in report["incomplete"]],
                                 [("head", 3)])

    def test_nonregular_config_is_incomplete_in_both_directions(self):
        base = self.commit({".coveragerc": "[report]\nfail_under = 90\n",
                            "link_payload.txt": "other-config.ini"})
        blob = self.git("rev-parse", base + ":link_payload.txt")
        self.git("update-index", "--cacheinfo", f"120000,{blob},.coveragerc")
        self.git("commit", "-qm", "commit symbolic link entry")
        head = self.git("rev-parse", "HEAD")
        for old, new, side in ((base, head, "head"), (head, base, "base")):
            with self.subTest(side=side):
                report = self.report(old, new, code=2)
                self.assertEqual(report["findings"], [])
                self.assertEqual([(i["side"], i["path"]) for i in report["incomplete"]],
                                 [(side, ".coveragerc")])

    def test_config_replaced_by_directory_is_incomplete_in_both_directions(self):
        base = self.commit({".coveragerc": "[report]\nfail_under = 90\n"})
        (self.repo / ".coveragerc").unlink()
        head = self.commit({".coveragerc/child.ini": "[report]\nfail_under = 70\n"})
        for old, new, side in ((base, head, "head"), (head, base, "base")):
            with self.subTest(side=side):
                report = self.report(old, new, code=2)
                self.assertEqual(report["findings"], [])
                self.assertEqual([(i["side"], i["path"]) for i in report["incomplete"]],
                                 [(side, ".coveragerc")])

    def test_coverage_mode_only_change_keeps_protected_metadata_without_parsing(self):
        base = self.commit({
            ".agentproof.json": '{"protected_paths": [".coveragerc"]}\n',
            ".coveragerc": "[report]\nfail_under = not-a-threshold\n",
        })
        self.git("update-index", "--chmod=+x", "--", ".coveragerc")
        self.git("commit", "-qm", "mode only")
        report = self.report(base)
        self.assertEqual([(f["rule"], f["change_type"]) for f in report["findings"]],
                         [("AP-P001", "mode_changed")])

    def test_changes_inside_same_named_directory_do_not_compare_coverage(self):
        base = self.commit({".coveragerc/note.txt": "old fixture\n"})
        self.commit({".coveragerc/note.txt": "new fixture\n"})
        self.assertEqual(self.report(base)["findings"], [])
