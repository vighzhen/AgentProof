import json

from git_fixture import GitFixture


class MarkerBindings(GitFixture):
    def test_identity_skip_facade_is_not_pytest_but_real_import_is(self):
        facade = """
            class Marks:
                @staticmethod
                def skip(fn):
                    return fn

            class Facade:
                mark = Marks()
        """
        common = """
            def test_value():
                assert 2 + 2 == 4
        """
        before = self.commit({
            "test_shadow.py": facade + "\n            pytest = Facade()\n" + common,
            "test_real.py": "\n            import pytest\n" + common,
        })
        after = self.commit({
            "test_shadow.py": facade + "\n            pytest = Facade()\n"
                              + common.replace("def test_value", "@pytest.mark.skip\n            def test_value"),
            "test_real.py": "\n            import pytest\n"
                            + common.replace("def test_value", "@pytest.mark.skip\n            def test_value"),
        })
        result = self.scan(before, after)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["incomplete"], [])
        self.assertEqual(
            [(f["rule"], f["path"], f["test"]) for f in report["findings"]],
            [("AP-T003", "test_real.py", "test_value")],
        )

    def test_method_decorator_respects_shadowing_in_class_scope(self):
        original = """
            import unittest

            class TestOne:
                unittest = type("Facade", (), {"skip": staticmethod(lambda reason: lambda fn: fn)})()

                def test_value(self):
                    assert True
        """
        before = self.commit({"test_shadow.py": original})
        after = self.commit({"test_shadow.py": original.replace(
            "    def test_value", '    @unittest.skip("note")\n                def test_value'
        )})
        result = self.scan(before, after)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["incomplete"], [])

    def test_unittest_class_skip_requires_known_testcase_base(self):
        original = '''
            import unittest
            import pytest

            class TestPlain:
                def test_plain(self):
                    assert True

            class TestUnit(unittest.TestCase):
                def test_unit(self):
                    assert True

            class TestAsync(unittest.IsolatedAsyncioTestCase):
                async def test_async(self):
                    assert True

            class TestPytest:
                def test_pytest(self):
                    assert True
        '''
        before = self.commit({"test_groups.py": original})
        updated = original.replace(
            "class TestPlain", '@unittest.skip("note")\n            class TestPlain'
        ).replace(
            "class TestUnit", '@unittest.skip("note")\n            class TestUnit'
        ).replace(
            "class TestAsync", '@unittest.skip("note")\n            class TestAsync'
        ).replace(
            "class TestPytest", '@pytest.mark.skip(reason="note")\n            class TestPytest'
        )
        after = self.commit({"test_groups.py": updated})
        result = self.scan(before, after)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["incomplete"], [])
        self.assertEqual(
            [(f["test"], f["marker"]) for f in report["findings"]],
            [("TestAsync.test_async", "unittest.skip"),
             ("TestPytest.test_pytest", "pytest.mark.skip"),
             ("TestUnit.test_unit", "unittest.skip")],
        )

    def test_unittest_class_skip_recognizes_only_proven_imported_bases(self):
        cases = {
            "test_alias.py": (
                "from unittest import TestCase as UnitBase\n", "UnitBase", "def"
            ),
            "test_async_base.py": (
                "from unittest import IsolatedAsyncioTestCase\n",
                "IsolatedAsyncioTestCase", "async def"
            ),
            "test_rebound.py": (
                "from unittest import TestCase as UnitBase\nUnitBase = object\n",
                "UnitBase", "def"
            ),
            "test_conditional.py": (
                "if False:\n    from unittest import TestCase as UnitBase\n"
                "else:\n    UnitBase = object\n", "UnitBase", "def"
            ),
            "test_relative.py": (
                "from .unittest import TestCase as UnitBase\n", "UnitBase", "def"
            ),
        }

        def make(mark):
            return {
                path: "import unittest\n" + prefix + "\n" + mark
                + f"class TestExample({base}):\n    {definition} test_check(self):\n"
                + "        assert True\n"
                for path, (prefix, base, definition) in cases.items()
            }

        base = self.commit(make(""))
        head = self.commit(make('@unittest.skip("maintenance")\n'))
        result = self.scan(base, head)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["incomplete"], [])
        self.assertEqual(
            [(f["rule"], f["path"], f["test"], f["marker"]) for f in report["findings"]],
            [
                ("AP-T003", "test_alias.py", "TestExample.test_check", "unittest.skip"),
                ("AP-T003", "test_async_base.py", "TestExample.test_check", "unittest.skip"),
            ],
        )

    def test_module_skip_accepts_bare_pytest_mark(self):
        before_source = """
            import pytest

            def test_value():
                assert True
        """
        assignments = {
            "test_bare.py": "pytestmark = pytest.mark.skip",
            "test_list.py": 'pytestmark = [pytest.mark.skip, pytest.mark.skip(reason="note")]',
            "test_conditional.py": 'pytestmark = pytest.mark.skipif(False, reason="note")',
            "test_unknown.py": "pytestmark = [pytest.mark.skip, user_mark]",
        }
        before = self.commit({path: before_source for path in assignments})
        after = self.commit({
            path: before_source + "\n            " + assignment + "\n"
            for path, assignment in assignments.items()
        })
        result = self.scan(before, after)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["incomplete"], [])
        self.assertEqual(
            [(entry["rule"], entry["path"], entry["test"]) for entry in report["findings"]],
            [("AP-T003", "test_bare.py", "test_value"), ("AP-T003", "test_list.py", "test_value")],
        )
