from git_fixture import GitFixture
import json


class TestModeOnlyEvidence(GitFixture):
    def test_unchanged_source_mode_does_not_hide_unrelated_test_deletion(self):
        base = self.commit({
            ".agentproof.json": '{"protected_paths": ["tests/test_legacy.py"]}\n',
            "tests/test_legacy.py": "def unfinished(\n",
            "tests/test_removed.py": "def test_removed():\n    assert 1 == 1\n",
        })
        self.git("update-index", "--chmod=+x", "--", "tests/test_legacy.py")
        self.git("rm", "-q", "--", "tests/test_removed.py")
        self.git("commit", "-qm", "mode and removal only")
        result = self.scan(base, "HEAD")
        report = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0, report)
        self.assertEqual(report["incomplete"], [])
        self.assertEqual(report["compared_files"], 1)
        self.assertEqual(report["compared_python_pairs"], 0)
        protected, removed = report["findings"]
        self.assertEqual((protected["rule"], protected["change_type"]),
                         ("AP-P001", "mode_changed"))
        self.assertEqual((protected["old_mode"], protected["new_mode"]), ("100644", "100755"))
        self.assertEqual(protected["old_oid"], protected["new_oid"])
        self.assertEqual((removed["rule"], removed["path"], removed["test"]),
                         ("AP-T002", "tests/test_removed.py", "test_removed"))
        self.assertEqual((removed["base_line"], removed["head_line"]), (1, None))
