import json

if __package__:
    from .git_fixture import GitFixture
else:
    from git_fixture import GitFixture


class CliTest(GitFixture):
    def setUp(self):
        super().setUp()
        self.path = self.repo / "test_sample space.py"

    def commit(self, content):
        return super().commit({self.path.name: content})

    def run_scan(self, base):
        result = self.scan(base)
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

    def test_rebound_module_and_class_tests_do_not_assign_false_changes(self):
        base = self.commit("""
            import pytest

            def test_module():
                assert 1
                assert 2

            class TestSuite:
                def test_method(self):
                    assert 1
                    assert 2

            class TestReplaced:
                def test_method(self):
                    assert 1
                    assert 2

            def test_real():
                assert 1
                assert 2
        """)
        self.commit("""
            import pytest

            @pytest.mark.skip
            def test_module():
                assert 1
            test_module = None

            class TestSuite:
                @pytest.mark.skip
                def test_method(self):
                    assert 1
                test_method = None

            class TestReplaced:
                @pytest.mark.skip
                def test_method(self):
                    assert 1
            TestReplaced = None

            def test_real():
                assert 1
        """)
        code, data = self.run_scan(base)
        self.assertEqual(code, 0)
        self.assertEqual(
            [(row["rule"], row["test"]) for row in data["findings"]],
            [("AP-T001", "test_real")],
        )

    def test_lambda_defaults_rebind_in_outer_scope_but_body_does_not(self):
        base = self.commit("""
            def replacement():
                assert 1
                assert 2

            def test_position():
                assert 1
                assert 2

            class TestExample:
                def test_keyword(self):
                    assert 1
                    assert 2

            def test_visible():
                assert 1
                assert 2
        """)
        self.commit("""
            def replacement():
                assert 1
                assert 2

            def test_position():
                assert 1
            callback = lambda value=(test_position := replacement): value

            class TestExample:
                def test_keyword(self):
                    assert 1
                callback = lambda *, value=(test_keyword := replacement): value

            def test_visible():
                assert 1
            callback_local = lambda: (test_visible := replacement)
        """)
        code, data = self.run_scan(base)
        self.assertEqual(code, 0)
        self.assertEqual(
            [(row["rule"], row["test"], row["before"], row["after"]) for row in data["findings"]],
            [("AP-T001", "test_visible", 2, 1)],
        )
