import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class CliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Synthetic Test")
        self.path = self.repo / "test_sample space.py"

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.repo, *args], text=True)

    def commit(self, content):
        self.path.write_text(content, encoding="utf-8")
        self.git("add", "--", self.path.name)
        self.git("commit", "-qm", "test fixture")
        return self.git("rev-parse", "HEAD").strip()

    def run_scan(self, base):
        result = subprocess.run(
            [sys.executable, "-m", "agentproof", "--repo", str(self.repo),
             "--base", base, "--format", "json"],
            cwd=ROOT, capture_output=True, text=True, check=False, timeout=30,
        )
        return result.returncode, json.loads(result.stdout)

    def test_drop_one_assert_is_advisory(self):
        base = self.commit("def test_sample():\n    assert 1\n    assert 2\n")
        self.commit("def test_sample():\n    assert 1\n")
        code, data = self.run_scan(base)
        self.assertEqual(code, 0)
        self.assertEqual(data["findings"], [{
            "rule": "AP-T001", "level": "advisory", "path": "test_sample space.py",
            "test": "test_sample", "base_line": 1, "head_line": 1, "before": 2, "after": 1,
        }])

    def test_nested_scope_and_uncommitted_file_do_not_count(self):
        base = self.commit("def test_sample():\n    assert 1\n    def helper():\n        assert 2\n")
        self.commit("def test_sample():\n    assert 1\n")
        self.path.write_text("def test_sample():\n    pass\n", encoding="utf-8")
        code, data = self.run_scan(base)
        self.assertEqual(code, 0)
        self.assertEqual(data["findings"], [])

    def test_async_class_and_duplicate_assertions(self):
        base = self.commit("class TestRun:\n    async def test_one(self):\n        assert True\n        assert True\n")
        self.commit("class TestRun:\n    async def test_one(self):\n        assert True\n")
        code, data = self.run_scan(base)
        self.assertEqual(code, 0)
        self.assertEqual(data["findings"][0]["test"], "TestRun.test_one")
        self.assertEqual(data["findings"][0]["before"], 2)

    def test_unparseable_file_is_not_silent(self):
        base = self.commit("def test_sample():\n    assert 1\n")
        self.commit("def test_sample(\n")
        code, data = self.run_scan(base)
        self.assertEqual(code, 2)
        self.assertEqual(data["incomplete"][0]["path"], self.path.name)

    def test_missing_revision_is_not_silent(self):
        self.commit("def test_sample():\n    assert 1\n")
        code, data = self.run_scan("missing-commit")
        self.assertEqual(code, 2)
        self.assertIn("error", data)

    def test_same_count_is_not_a_semantics_claim(self):
        base = self.commit("def test_sample():\n    assert 1 == 1\n")
        self.commit("def test_sample():\n    assert True\n")
        code, data = self.run_scan(base)
        self.assertEqual(code, 0)
        self.assertEqual(data["findings"], [])
