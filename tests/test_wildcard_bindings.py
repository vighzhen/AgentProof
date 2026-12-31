import json

from git_fixture import GitFixture


class WildcardBindings(GitFixture):
    def test_wildcard_reports_unknown_and_keeps_other_paired_evidence(self):
        base = self.commit({
            "test_affected.py": "def test_visible():\n    assert True\n",
            "test_control.py": "def test_control():\n    assert True\n    assert True\n",
            "shared_cases.py": "def test_visible():\n    assert True\n",
        })
        head = self.commit({
            "test_affected.py": "from shared_cases import *\n",
            "test_control.py": "def test_control():\n    assert True\n",
        })
        for start, end, side, expected in (
            (base, head, "head", [("AP-T001", "test_control.py")]),
            (head, base, "base", []),
        ):
            with self.subTest(side=side):
                out = self.scan(start, end)
                self.assertEqual(out.returncode, 2, out.stderr)
                data = json.loads(out.stdout)
                self.assertEqual(
                    [(f["path"], f["side"]) for f in data["incomplete"]],
                    [("test_affected.py", side)],
                )
                self.assertEqual([(f["rule"], f["path"]) for f in data["findings"]], expected)

    def test_explicit_import_does_not_make_other_test_bindings_unknown(self):
        base = self.commit({
            "test_explicit.py": "from x import helper\ndef test_removed():\n    assert True\n",
        })
        head = self.commit({"test_explicit.py": "from x import helper\n"})
        out = self.scan(base, head)
        self.assertEqual(out.returncode, 0, out.stderr)
        data = json.loads(out.stdout)
        self.assertEqual(data["incomplete"], [])
        self.assertEqual([(f["rule"], f["test"]) for f in data["findings"]],
                         [("AP-T002", "test_removed")])
