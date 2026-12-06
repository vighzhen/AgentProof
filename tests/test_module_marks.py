import json

from git_fixture import GitFixture

class ModuleMarks(GitFixture):
    def test_module_mark_applies_to_function_and_method(self):
        source = ("import pytest\n\ndef test_one():\n    assert True\n\n"
                  "class TestGroup:\n    def test_two(self):\n        assert True\n")
        paths = ["test_scalar.py", "test_list.py", "test_reassigned.py", "test_conditional.py",
                 "test_false.py", "test_disabled.py", "test_unknown.py",
                 "test_tuple.py", "test_mixed.py", "test_shadowed.py", "test_missing_import.py"]
        base = self.commit(dict.fromkeys(paths, source))
        head = self.commit({
            paths[0]: source + '\npytestmark = pytest.mark.skip(reason="maintenance")\n',
            paths[1]: source + '\npytestmark = [pytest.mark.skipif(False, True, reason="maintenance")]\n',
            paths[2]: source + '\npytestmark = pytest.mark.skip(reason="maintenance")\npytestmark = []\n',
            paths[3]: source + '\nif False:\n    pytestmark = pytest.mark.skip(reason="maintenance")\n',
            paths[4]: source + '\npytestmark = [pytest.mark.skipif(False, reason="not active")]\n',
            paths[5]: source + '\npytestmark = []\n',
            paths[6]: source + '\npytestmark = marks_from_elsewhere\n',
            paths[7]: source + '\npytestmark = (pytest.mark.skip(reason="pause"),)\n',
            paths[8]: source + '\npytestmark = [pytest.mark.skip(reason="pause"), None]\n',
            paths[9]: source + '\npytest = other\npytestmark = pytest.mark.skip(reason="pause")\n',
            paths[10]: source.replace('import pytest', 'import another') + '\npytestmark = pytest.mark.skip()\n',
        })
        out = self.scan(base, head)
        self.assertEqual(out.returncode, 0, out.stderr)
        data = json.loads(out.stdout)
        self.assertEqual(data["incomplete"], [])
        self.assertEqual(
            {(x["path"], x["test"], x["head_line"]) for x in data["findings"] if x["rule"]=="AP-T003"},
            {(p, name, 10) for p in paths[:2] for name in ["test_one", "TestGroup.test_two"]},
        )

    def test_module_skip_requires_a_valid_argument_shape_and_explicit_reason(self):
        source = "import pytest\n\ndef test_example():\n    assert True\n"
        cases = {
            "test_empty.py": "pytest.mark.skip()",
            "test_positional.py": 'pytest.mark.skip("pause")',
            "test_reason.py": 'pytest.mark.skip(reason="pause")',
            "test_bad_keyword.py": 'pytest.mark.skip(note="pause")',
            "test_double_positional.py": 'pytest.mark.skip("pause", "extra")',
            "test_duplicate_reason.py": 'pytest.mark.skip("pause", reason="extra")',
            "test_dynamic_expansion.py": "pytest.mark.skip(*args)",
            "test_no_reason_value.py": "pytest.mark.skip(reason=None)",
            "test_blank_reason.py": 'pytest.mark.skip(reason="")',
            "test_int_reason.py": "pytest.mark.skip(reason=1)",
            "test_list_reason.py": "[pytest.mark.skip([])]",
            "test_unknown_reason.py": "pytest.mark.skip(reason=chosen_reason)",
        }
        base = self.commit(dict.fromkeys(cases, source))
        head = self.commit({path: source + f"\npytestmark = {expr}\n" for path, expr in cases.items()})
        out = self.scan(base, head)
        self.assertEqual(out.returncode, 0, out.stderr)
        data = json.loads(out.stdout)
        self.assertEqual(data["incomplete"], [])
        self.assertEqual(
            {f["path"] for f in data["findings"] if f["rule"] == "AP-T003"},
            {"test_empty.py", "test_positional.py", "test_reason.py",
             "test_no_reason_value.py", "test_blank_reason.py"},
        )

    def test_pytest_skip_decorators_require_proven_valid_reasons(self):
        prefix = 'import pytest\nchosen_reason = "maintenance"\n'
        definitions = {
            "function": "def test_one():\n    assert True\n",
            "class": "class TestGroup:\n    def test_one(self):\n        assert True\n",
        }
        expressions = {
            "bare": "pytest.mark.skip",
            "none": "pytest.mark.skip(None)",
            "text": 'pytest.mark.skip(reason="maintenance")',
            "int": "pytest.mark.skip(reason=1)",
            "list": "pytest.mark.skip([])",
            "unknown": "pytest.mark.skip(reason=chosen_reason)",
        }
        base = self.commit({
            f"test_{kind}_{name}.py": prefix + definition
            for kind, definition in definitions.items() for name in expressions
        })
        head = self.commit({
            f"test_{kind}_{name}.py": prefix + f"@{expr}\n" + definition
            for kind, definition in definitions.items() for name, expr in expressions.items()
        })
        out = self.scan(base, head)
        self.assertEqual(out.returncode, 0, out.stderr)
        data = json.loads(out.stdout)
        self.assertEqual(data["incomplete"], [])
        self.assertEqual(
            {(f["path"], f["head_line"]) for f in data["findings"] if f["rule"] == "AP-T003"},
            {(f"test_{kind}_{name}.py", 3)
             for kind in definitions for name in ("bare", "none", "text")},
        )
