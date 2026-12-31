import json

from git_fixture import GitFixture


class InheritedBindings(GitFixture):
    def test_inherited_method_is_not_reported_as_deleted(self):
        base = self.commit({
            "test_shared.py": """
                class SharedChecks:
                    def test_inherited(self):
                        assert 2 + 2 == 4

                class TestChecks(SharedChecks):
                    def test_inherited(self):
                        assert 2 + 2 == 4

                    def test_local(self):
                        assert 3 + 3 == 6
                        assert 3 * 3 == 9

                class TestPlain:
                    def test_deleted(self):
                        assert 8 == 8
            """,
        })
        head = self.commit({
            "test_shared.py": """
                class SharedChecks:
                    def test_inherited(self):
                        assert 2 + 2 == 4

                class TestChecks(SharedChecks):
                    def test_local(self):
                        assert 3 + 3 == 6

                class TestPlain:
                    pass
            """,
        })
        forward = self.scan(base, head)
        self.assertEqual(forward.returncode, 0, forward.stderr)
        report = json.loads(forward.stdout)
        self.assertEqual(report["incomplete"], [])
        self.assertEqual(
            [(row["rule"], row["test"]) for row in report["findings"]],
            [("AP-T001", "TestChecks.test_local"), ("AP-T002", "TestPlain.test_deleted")],
        )

    def test_removed_subclass_still_reports_deleted_method(self):
        base = self.commit({
            "test_shared.py": """
                class SharedChecks:
                    pass

                class TestChecks(SharedChecks):
                    def test_deleted(self):
                        assert True
            """,
        })
        head = self.commit({"test_shared.py": "from helper import value\n"})
        actual = self.scan(base, head)
        self.assertEqual(actual.returncode, 0, actual.stderr)
        self.assertEqual(
            [(row["rule"], row["test"]) for row in json.loads(actual.stdout)["findings"]],
            [("AP-T002", "TestChecks.test_deleted")],
        )
