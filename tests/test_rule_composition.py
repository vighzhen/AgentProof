"""Verify that incomplete analyses retain evidence from independent rules."""
import json

if __package__:
    from .git_fixture import GitFixture
else:
    from git_fixture import GitFixture


class RuleCompositionTest(GitFixture):
    def partial_report(self, base, head, protected):
        result = self.scan(base, head, "json", "--protect", protected)
        self.assertEqual(result.returncode, 2, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def test_unreadable_config_or_non_test_source_preserves_independent_findings(self):
        config = "[report]\nfail_under = 80\n"
        protected = "checks/expected.txt"
        base = self.commit({
            ".coveragerc": config, "module.py": "value = 1\n", protected: "before",
            "test_old.py": "def test_total():\n    assert 2 + 3 == 5\n",
        })
        bad_config = self.commit({
            ".coveragerc": "[report]\nfail_under = several\n",
            "test_old.py": None, protected: "after",
        })
        bad_source = self.commit({".coveragerc": config, "module.py": "def unfinished(\n"})
        for head, unreadable in ((bad_config, ".coveragerc"), (bad_source, "module.py")):
            with self.subTest(path=unreadable):
                report = self.partial_report(base, head, protected)
                self.assertEqual([(i["path"], i["side"]) for i in report["incomplete"]],
                                 [(unreadable, "head")])
                findings = {i["rule"]: i for i in report["findings"]}
                self.assertEqual(set(findings), {"AP-P001", "AP-T002"})
                self.assertEqual(findings["AP-P001"]["path"], protected)
                self.assertEqual(findings["AP-T002"]["test"], "test_total")
                self.assertEqual(findings["AP-T002"]["base_line"], 1)

    def test_python_limit_retains_coverage_and_later_protected_path(self):
        protected = "z_checks/expected.txt"
        paths = [f"src/module_{i:03}.py" for i in range(251)]
        before = {path: "value = 1\n" for path in paths}
        before.update({".coveragerc": "[report]\nfail_under = 85\n", protected: "before"})
        base = self.commit(before)
        after = {path: "value = 2\n" for path in paths}
        after.update({".coveragerc": "[report]\nfail_under = 70\n", protected: "after"})
        head = self.commit(after)

        report = self.partial_report(base, head, protected)
        self.assertIn("250", report["error"])
        self.assertEqual((report["base"], report["head"]), (base, head))
        findings = {i["rule"]: i for i in report["findings"]}
        self.assertEqual(set(findings), {"AP-P001", "AP-P002"})
        self.assertEqual((findings["AP-P001"]["path"], findings["AP-P001"]["change_type"]),
                         (protected, "modified"))
        self.assertEqual((findings["AP-P002"]["path"], findings["AP-P002"]["before"],
                          findings["AP-P002"]["after"]), (".coveragerc", "85", "70"))
