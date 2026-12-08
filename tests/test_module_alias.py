from pathlib import Path
import json, os, subprocess, sys
from git_fixture import GitFixture

class SameNameModuleMark(GitFixture):
    def test_same_name_import_matches_plain_import(self):
        prefix = {
            "test_plain.py": "import pytest",
            "test_same_name.py": "import pytest as pytest",
            "test_unmarked.py": "import pytest as pytest",
        }
        source = {p: imp + "\n\ndef test_one():\n    assert True\n" for p, imp in prefix.items()}
        base = self.commit(source)
        head = self.commit({
            p: source[p] + '\npytestmark = pytest.mark.skip(reason="fixture")\n'
            for p in ("test_plain.py", "test_same_name.py")
        })
        out = self.scan(base, head)
        self.assertEqual(out.returncode, 0, out.stderr)
        result = json.loads(out.stdout)
        self.assertEqual(result["incomplete"], [])
        self.assertEqual(
            {(f["path"], f["test"]) for f in result["findings"] if f["rule"] == "AP-T003"},
            {("test_plain.py", "test_one"), ("test_same_name.py", "test_one")},
        )
