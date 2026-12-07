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
