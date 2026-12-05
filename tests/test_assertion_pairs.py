"""Compare identity assertions through the CLI against committed Python sources."""
import json

if __package__:
    from .git_fixture import GitFixture
else:
    from git_fixture import GitFixture


class TestAssertionPairs(GitFixture):
    def pairs(self, base):
        result = self.scan(base)
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        return [item for item in json.loads(result.stdout)["findings"] if item["rule"] == "AP-T004"]

    def test_other_operators_and_operands_stay_quiet(self):
        candidates = (
            ("equal", "flag == True", "flag is not None"),
            ("truthy", "flag", "flag is not None"),
            ("calls", "flag() is True", "flag() is not None"),
            ("attribute", "flag.ready is True", "flag.ready is not None"),
            ("integer", "flag is 1", "flag is not None"),
            ("chain", "flag is True is other", "flag is not None"),
            ("other_name", "flag is True", "other is not None"),
            ("global", "shared is True", "shared is not None"),
            ("reverse", "flag is not None", "flag is False"),
            ("new_equality", "flag is False", "flag != None"),
        )
        def source(index):
            return "".join(f"def test_{case[0]}(flag, other):\n    assert {case[index]}\n\n"
                           for case in candidates)

        base = self.commit({"test_operands.py": source(1)})
        self.commit({"test_operands.py": source(2)})
        self.assertEqual(self.pairs(base), [])

    def test_ambiguous_contexts_and_changed_signatures_stay_quiet(self):
        before = """
            def test_setup(flag):
                flag = prepare(flag)
                assert flag is True

            def test_multiple(flag):
                assert flag is True
                assert flag is True

            def test_variadic(flag, *others):
                assert flag is True

            def test_message(flag):
                assert flag is True, "ready"

            @parameterized
            def test_decorated(flag):
                assert flag is True

            @decorated
            class TestWrapped:
                def test_method(self, flag):
                    assert flag is True

            def test_duplicate(flag):
                assert flag is True

            def test_duplicate(flag):
                pass

            class TestShadowed:
                def test_first(self, flag):
                    assert flag is True

            class TestShadowed:
                def test_second(self, flag):
                    pass

            def test_default(flag=True):
                assert flag is True

            def test_sync(flag):
                assert flag is True
        """
        after = (before.replace("is True", "is not None")
                       .replace("flag=True", "flag=False")
                       .replace("def test_sync", "async def test_sync"))
        base = self.commit({"test_context.py": before})
        self.commit({"test_context.py": after})
        self.assertEqual(self.pairs(base), [])

    def test_shadowed_functions_classes_and_methods_are_excluded_locally(self):
        before = """
            def test_assigned(flag):
                assert flag is True
            test_assigned = replacement

            def test_imported(flag):
                assert flag is True
            from fixtures import replacement as test_imported

            def test_other_kind(flag):
                assert flag is True
            class test_other_kind:
                pass

            class TestImported:
                def test_one(self, flag):
                    assert flag is True
            from fixtures import TestImported

            class TestMethods:
                def test_hidden(self, flag):
                    assert flag is True
                test_hidden, another = replacements

                def test_visible(self, flag):
                    assert flag is True
        """
        base = self.commit({"test_bindings.py": before})
        self.commit({"test_bindings.py": before.replace("is True", "is not None")})
        self.assertEqual([item["test"] for item in self.pairs(base)], ["TestMethods.test_visible"])

    def test_locations_do_not_pair_across_paths_or_changed_test_names(self):
        before = "def test_first(flag):\n    assert flag is True\n"
        after = before.replace("is True", "is not None")
        base = self.commit({"test_old.py": before, "test_names.py": before})
        self.commit({"test_old.py": None, "test_new.py": after,
                     "test_names.py": after.replace("test_first", "test_second")})
        self.assertEqual(self.pairs(base), [])

    def test_only_leading_docstrings_allow_narrow_assertion_pairing(self):
        before = """
            def test_documented(flag):
                "A leading docstring."
                assert flag is True

            def test_trailing(flag):
                assert flag is True
                "not a docstring"

            def test_two_expressions(flag):
                "leading docstring"
                "not a docstring"
                assert flag is True

            class TestDocumented:
                async def test_ready(self, flag):
                    "async docstring"
                    assert flag is True
        """
        base = self.commit({"test_documented.py": before})
        head = before.replace("is True", "is not None").replace("async docstring", "updated docstring")
        self.commit({"test_documented.py": head})
        self.assertEqual(
            [(row["test"], row["base_line"], row["head_line"]) for row in self.pairs(base)],
            [("TestDocumented.test_ready", 17, 17), ("test_documented", 3, 3)],
        )

    def test_boolean_identity_to_non_none_locates_both_assertions(self):
        base = self.commit({"test_flags.py": """
            def test_enabled(flag):
                assert flag is True

            class TestFlags:
                async def test_disabled(self, flag):
                    assert flag is False
        """})
        self.commit({"test_flags.py": """
            # Document the values under review.
            def test_enabled(flag):
                assert flag is not None

            class TestFlags:
                async def test_disabled(self, flag):
                    assert flag is not None
        """})
        results = self.pairs(base)
        self.assertEqual(results, [
            {"rule": "AP-T004", "level": "advisory", "path": "test_flags.py",
             "test": "TestFlags.test_disabled", "base_line": 6, "head_line": 7,
             "old_check": "is_false", "new_check": "is_not_none"},
            {"rule": "AP-T004", "level": "advisory", "path": "test_flags.py",
             "test": "test_enabled", "base_line": 2, "head_line": 3,
             "old_check": "is_true", "new_check": "is_not_none"},
        ])

    def test_literal_on_either_side_preserves_identity_evidence(self):
        baseline = """
            def test_literal_left(flag):
                assert True is flag

            def test_candidate_left(flag):
                assert flag is False

            def test_equivalent(flag):
                assert flag is True

            def test_lookalike(flag):
                assert 1 is flag

            def test_reversed_attribute(flag):
                assert False is flag.ready
        """
        candidate = """
            def test_literal_left(flag):
                assert flag is not None

            def test_candidate_left(flag):
                assert None is not flag

            def test_equivalent(flag):
                assert True is flag

            def test_lookalike(flag):
                assert None is not flag

            def test_reversed_attribute(flag):
                assert None is not flag.ready
        """
        base = self.commit({"test_identity.py": baseline})
        self.commit({"test_identity.py": candidate})
        self.assertEqual(
            [(row["test"], row["base_line"], row["head_line"],
              row["old_check"], row["new_check"]) for row in self.pairs(base)],
            [
                ("test_candidate_left", 5, 5, "is_false", "is_not_none"),
                ("test_literal_left", 2, 2, "is_true", "is_not_none"),
            ],
        )

    def test_opposite_boolean_exclusion_weakens_identity_without_evaluation(self):
        base_source = """
            def test_enabled(flag):
                assert flag is True

            def test_disabled(flag):
                assert False is flag

            def test_wrong_polarity(flag):
                assert flag is True

            def test_numeric(flag):
                assert flag is True

            def test_call(flag):
                assert flag is False
        """
        candidate = """
            def test_enabled(flag):
                assert False is not flag

            def test_disabled(flag):
                assert flag is not True

            def test_wrong_polarity(flag):
                assert flag is not True

            def test_numeric(flag):
                assert flag is not 0

            def test_call(flag):
                assert flag is not enabled()
        """
        base = self.commit({"test_opposite.py": base_source})
        self.commit({"test_opposite.py": candidate})
        self.assertEqual([
            (f["test"], f["base_line"], f["head_line"], f["old_check"], f["new_check"])
            for f in self.pairs(base)
        ], [
            ("test_disabled", 5, 5, "is_false", "is_not_true"),
            ("test_enabled", 2, 2, "is_true", "is_not_false"),
        ])

    def test_comprehension_targets_do_not_shadow_tests_but_walrus_does(self):
        before = """
            def test_visible(flag):
                assert flag is True

            snapshots = [test_visible for test_visible in ()]

            def test_rebound(flag):
                assert flag is True

            snapshots = [(test_rebound := replacement) for replacement in (None,)]

            class TestVisible:
                def test_method(self, flag):
                    assert flag is True

                snapshots = {test_method: None for test_method in ()}

            snapshots = (TestVisible for TestVisible in ())
        """
        base = self.commit({"test_comprehensions.py": before})
        self.commit({"test_comprehensions.py": before.replace("is True", "is not None")})
        self.assertEqual(
            sorted(item["test"] for item in self.pairs(base)),
            ["TestVisible.test_method", "test_visible"],
        )

    def test_annotation_without_assignment_does_not_shadow_a_test(self):
        before = """
            def test_visible(flag):
                assert flag is True
            test_visible: object

            def test_hidden(flag):
                assert flag is True
            test_hidden: object = None

            class TestExample:
                def test_visible(self, flag):
                    assert flag is True
                test_visible: object

                def test_hidden(self, flag):
                    assert flag is True
                test_hidden: object = None
            TestExample: type
        """
        base = self.commit({"test_annotations.py": before})
        self.commit({"test_annotations.py": before.replace("is True", "is not None")})
        self.assertEqual(
            sorted(item["test"] for item in self.pairs(base)),
            ["TestExample.test_visible", "test_visible"],
        )

    def test_test_replaced_by_alias_is_not_reported_as_a_proven_deletion(self):
        before = """
            def test_alias(flag):
                assert flag is True

            def test_removed():
                assert 2 + 2 == 4

            class TestAlias:
                def test_method(self, flag):
                    assert flag is True
        """
        after = """
            from helpers import check_flag as test_alias

            class TestAlias:
                from helpers import check_method as test_method
        """
        base = self.commit({"test_aliases.py": before})
        self.commit({"test_aliases.py": after})
        result = self.scan(base)
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        finds = json.loads(result.stdout)["findings"]
        self.assertEqual(
            [f["test"] for f in finds if f["rule"] == "AP-T002"],
            ["test_removed"],
        )

    def test_definition_headers_can_rebind_names_but_function_bodies_do_not(self):
        before = """
            def test_shadowed_default(flag):
                assert flag is True
            def helper_default(value=(test_shadowed_default := None)):
                return value

            def test_shadowed_decorator(flag):
                assert flag is True
            @(test_shadowed_decorator := (lambda function: function))
            def helper_decorator():
                return None

            class TestShadowed:
                def test_method(self, flag):
                    assert flag is True
            class HelperBase((TestShadowed := object)):
                pass

            class TestVisible:
                def test_shadowed_keyword(self, flag):
                    assert flag is True
                def helper(self, *, value=(test_shadowed_keyword := None)):
                    return value

            def test_proven(flag):
                assert flag is True
            def helper_local():
                test_proven = None
                return test_proven
        """
        base = self.commit({"test_headers.py": before})
        self.commit({"test_headers.py": before.replace("is True", "is not None")})
        self.assertEqual([item["test"] for item in self.pairs(base)], ["test_proven"])
