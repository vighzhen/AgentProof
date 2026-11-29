"""Test explicit root TOML coverage evidence via the offline CLI."""
import json
import sys
import unittest

if __package__:
    from .git_fixture import GitFixture
else:
    from git_fixture import GitFixture


PATH = "pyproject.toml"
FLAG = "--coverage-pyproject"


class TestTomlCoverage(GitFixture):
    def report(self, base, head, expected=0):
        result = self.scan(base, head, "json", FLAG)
        self.assertEqual(result.returncode, expected, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def test_default_does_not_read_toml(self):
        base = self.commit({PATH: "[tool.coverage.report]\nfail_under = 80\n"})
        head = self.commit({PATH: "invalid TOML [\n"})
        result = self.scan(base, head)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual((data["findings"], data["incomplete"]), ([], []))

    @unittest.skipIf(sys.version_info >= (3, 11), "legacy Python only")
    def test_opt_in_explains_requirement_on_python_310(self):
        base = self.commit({PATH: "[tool.coverage.report]\nfail_under = 80\n"})
        data = self.report(base, base, 2)
        self.assertIn("Python 3.11", data["error"])

    @unittest.skipIf(sys.version_info < (3, 11), "requires stdlib TOML parser")
    def test_lowered_removed_and_locations_are_truthful(self):
        base = self.commit({PATH: "[tool.coverage.report]\nfail_under = 80.125\n"})
        lowered = self.commit({PATH: "[tool.coverage]\nreport.fail_under = 70\n"})
        unconfigured = self.commit({PATH: "[tool.other.report]\nfail_under = 99\n"})
        deleted = self.commit({PATH: None})
        for head, change, value in ((lowered, "lowered", "70"), (unconfigured, "removed", None),
                                    (deleted, "removed", None)):
            with self.subTest(change=change, head=head):
                data = self.report(base, head)
                self.assertEqual(data["incomplete"], [])
                self.assertEqual(data["findings"], [{
                    "rule": "AP-P002", "level": "advisory", "path": PATH,
                    "key": "tool.coverage.report.fail_under", "change_type": change,
                    "before": "80.125", "after": value, "base_line": None, "head_line": None,
                }])
        text = self.scan(base, lowered, "text", FLAG)
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn("base = 80.125 -> head = 70", text.stdout)
        self.assertNotIn("line None", text.stdout)

    @unittest.skipIf(sys.version_info < (3, 11), "requires stdlib TOML parser")
    def test_equal_raised_and_multiline_decoys_do_not_report(self):
        base = self.commit({PATH: "[tool.coverage.report]\nfail_under = 8e1\n"})
        decoy = '[project]\ndescription = """\n[tool.coverage.report]\nfail_under = 5\n"""\n'
        equal = self.commit({PATH: decoy + "[tool.coverage]\nreport = { fail_under = 80 }\n"})
        raised = self.commit({PATH: "[tool.coverage.report]\nfail_under = 82\n"})
        for head in (equal, raised):
            data = self.report(base, head)
            self.assertEqual((data["findings"], data["incomplete"]), ([], []))
        plain = self.commit({PATH: "[project]\nname = 'fixture'\n"})
        fake = self.commit({PATH: decoy})
        self.assertEqual(self.report(plain, fake)["findings"], [])

    @unittest.skipIf(sys.version_info < (3, 11), "requires stdlib TOML parser")
    def test_invalid_or_nonliteral_toml_is_not_removal(self):
        base = self.commit({PATH: "[tool.coverage.report]\nfail_under = 80\n"})
        for value in ("true", "'${COVERAGE_FLOOR}'", "nan", "inf", "101", "-1", "80\nfail_under = 79"):
            with self.subTest(value=value):
                head = self.commit({PATH: "[tool.coverage.report]\nfail_under = " + value + "\n"})
                data = self.report(base, head, 2)
                self.assertEqual(data["findings"], [])
                self.assertEqual([(item["path"], item["side"]) for item in data["incomplete"]],
                                 [(PATH, "head")])
                self.assertNotIn("COVERAGE_FLOOR", json.dumps(data))

    @unittest.skipIf(sys.version_info < (3, 11), "requires stdlib TOML parser")
    def test_invalid_bytes_locate_each_snapshot_without_echoing_content(self):
        base = self.commit({PATH: "[tool.coverage.report]\nfail_under = 80\n"})
        for invalid in (b"\xff", b"\0"):
            with self.subTest(invalid=invalid):
                source = b'# fixture CLIP_MARKER\r\n# multibyte \xc3\xa9\r\n# ' + invalid + b"\r\n"
                (self.repo / PATH).write_bytes(source)
                self.git("add", "--", PATH)
                self.git("commit", "-qm", "invalid TOML bytes")
                malformed = self.git("rev-parse", "HEAD")
                for old, new, side in ((base, malformed, "head"), (malformed, base, "base")):
                    data = self.report(old, new, 2)
                    self.assertEqual(data["findings"], [])
                    self.assertEqual([(i["path"], i["side"], i.get("line"))
                                      for i in data["incomplete"]], [(PATH, side, 3)])
                    self.assertNotIn("CLIP_MARKER", json.dumps(data))
                rendered = self.scan(base, malformed, "text", FLAG)
                self.assertEqual(rendered.returncode, 2)
                self.assertIn("'pyproject.toml':3", rendered.stderr)
                self.assertNotIn("CLIP_MARKER", rendered.stdout + rendered.stderr)

    @unittest.skipIf(sys.version_info < (3, 11), "requires stdlib TOML parser")
    def test_toml_and_ini_are_independent_configured_values(self):
        before = {PATH: "[tool.coverage.report]\nfail_under = 80\n", ".coveragerc": "[report]\nfail_under = 90\n"}
        base = self.commit(before)
        head = self.commit({PATH: before[PATH].replace("80", "70"),
                            ".coveragerc": before[".coveragerc"].replace("90", "85")})
        data = self.report(base, head)
        self.assertEqual([(item["path"], item["after"]) for item in data["findings"]],
                         [(".coveragerc", "85"), (PATH, "70")])
