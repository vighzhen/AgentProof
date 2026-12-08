"""Check that an AST-only success cannot hide Python compilation errors."""
import ast
import json

if __package__:
    from .git_fixture import GitFixture
else:
    from git_fixture import GitFixture


class TestCompileContext(GitFixture):
    def test_contextual_syntax_diagnostics_suppress_unmatched_findings(self):
        invalid = {
            "test_return.py": "return 'private marker'\n",
            "test_break.py": "def test_break():\n    break\n",
            "test_nonlocal.py": "def test_nonlocal():\n    nonlocal missing\n",
            "test_duplicate_args.py": "def test_duplicate(x, x):\n    pass\n",
        }
        for path, source in invalid.items():
            ast.parse(source)
            with self.assertRaises(SyntaxError, msg=path):
                compile(source, path, "exec")
        base = self.commit({
            "test_removed.py": "def test_removed():\n    assert True\n",
            "test_control.py": "def test_control():\n    assert True\n    assert False\n",
            "test_bad_base.py": "continue\n",
        })
        self.commit({
            **invalid, "test_removed.py": None,
            "test_control.py": "def test_control():\n    assert True\n",
            "test_bad_base.py": "# corrected\n",
        })
        result = self.scan(base)
        self.assertEqual(result.returncode, 2, result.stdout)
        data = json.loads(result.stdout)
        self.assertEqual(
            {(item["path"], item["side"], item["line"]) for item in data["incomplete"]},
            {("test_return.py", "head", 1), ("test_break.py", "head", 2),
             ("test_nonlocal.py", "head", 2), ("test_duplicate_args.py", "head", 1),
             ("test_bad_base.py", "base", 1)},
        )
        self.assertEqual([item["rule"] for item in data["findings"]], ["AP-T001"])
        self.assertNotIn("private marker", result.stdout + result.stderr)

    def test_compile_does_not_execute_either_snapshot(self):
        prefix = "raise RuntimeError('must not execute source')\n"
        base = self.commit({"test_never_run.py": prefix + "def test_one():\n    assert True\n"})
        self.commit({"test_never_run.py": prefix + "def test_one():\n    pass\n"})
        result = self.scan(base)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([item["rule"] for item in json.loads(result.stdout)["findings"]], ["AP-T001"])
