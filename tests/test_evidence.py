"""Integration coverage for deleted tests, new skip markers and incomplete comparisons."""
import json
import textwrap

if __package__:
    from .git_fixture import GitFixture
else:
    from git_fixture import GitFixture


class TestEvidence(GitFixture):
    def report(self, base, head="HEAD", expected_code=0):
        result = self.scan(base, head)
        self.assertEqual(result.returncode, expected_code, (result.stdout, result.stderr))
        data = json.loads(result.stdout)
        if expected_code == 0:
            self.assertEqual(data["incomplete"], [])
        return data

    def test_text_labels_python_scope_for_non_python_tests(self):
        base = self.commit({"sample_test.go": "package sample\n"})
        head = self.commit({"sample_test.go": "package sample\n// changed\n"})
        result = self.scan(base, head, "text")
        self.assertEqual(result.returncode, 0)
        self.assertIn("0 Python test path(s) compared", result.stdout)

    def test_text_does_not_describe_module_mark_as_decorator(self):
        path = "tests/test_module.py"
        source = "import pytest\n\ndef test_ok():\n    assert True\n"
        base = self.commit({path: source})
        head = self.commit({path: source + "pytestmark = pytest.mark.skip\n"})
        result = self.scan(base, head, "text")
        self.assertEqual(result.returncode, 0)
        self.assertIn("AP-T003 head 'tests/test_module.py':5", result.stdout)
        self.assertIn("skip marker: pytest.mark.skip", result.stdout)
        self.assertNotIn("decorator @", result.stdout)

    def test_renamed_decorated_test_retains_advisory_and_body_location(self):
        path = "tests/test_sizes.py"
        old = "import pytest\n@pytest.mark.parametrize('n', [1])\ndef test_small(n):\n    assert n > 0\n"
        new = old.replace("[1]", "[1, 2]").replace("test_small", "test_more")
        base = self.commit({path: old})
        head = self.commit({path: new})
        item, = self.report(base, head)["findings"]
        self.assertEqual(item["rule"], "AP-T002")
        self.assertIsNone(item["head_line"])
        self.assertEqual(item["same_body_candidate"], {"test": "test_more", "line": 3})
        skipped = new.replace("def test_more", "@pytest.mark.skip\ndef test_more")
        skipped_head = self.commit({path: skipped})
        items = self.report(base, skipped_head)["findings"]
        self.assertCountEqual([f["rule"] for f in items], ["AP-T002", "AP-T003"])
        duplicate = new.replace("test_more", "test_other")
        shadowed = duplicate.replace("[1, 2]", "[3]") + duplicate.replace("[1, 2]", "[4]")
        for other in (new + duplicate, new + shadowed,
                      new.replace("> 0", "> 1"), new.replace("test_more(n)", "test_more(n, x)")):
            candidate = self.commit({path: other})
            item, = self.report(base, candidate)["findings"]
            self.assertEqual(item["rule"], "AP-T002")
            self.assertNotIn("same_body_candidate", item)

    def test_deletions_locate_whole_file_and_method_in_selected_commits(self):
        gone = "tests/test_[old] space.py"
        kept = "tests/test_items.py"
        base_files = {
            gone: "def test_total():\n    assert 2 + 3 == 5\n",
            kept: """
                class TestItems:
                    async def test_empty(self):
                        assert [] == []

                    def test_one(self):
                        assert len([1]) == 1
            """,
        }
        base = self.commit(base_files)
        head = self.commit({
            gone: None,
            kept: """
                class TestItems:
                    def test_one(self):
                        assert len([1]) == 1
            """,
        })
        self.commit(base_files)
        data = self.report(base, head)
        self.assertEqual((data["base"], data["head"]), (base, head))
        self.assertEqual(len(data["findings"]), 2)
        locations = set()
        for finding in data["findings"]:
            self.assertEqual(finding["rule"], "AP-T002")
            self.assertEqual(finding["level"], "advisory")
            self.assertIsNone(finding["head_line"])
            locations.add((finding["path"], finding["test"], finding["base_line"]))
        self.assertEqual(locations, {(gone, "test_total", 1), (kept, "TestItems.test_empty", 2)})
        text = self.scan(base, head, "text")
        self.assertEqual(text.returncode, 0, text.stderr)
        for label in ("AP-T002", gone, "TestItems.test_empty"):
            self.assertIn(label, text.stdout)

    def test_unittest_skip_requires_a_direct_reason_argument(self):
        path = "test_shapes.py"
        decorators = {
            "bare": "unittest.skip",
            "empty": "unittest.skip()",
            "expanded": "unittest.skip(*reasons)",
            "misnamed": 'unittest.skip(message="reason")',
            "extra": 'unittest.skip("reason", "extra")',
            "positional": 'unittest.skip("reason")',
            "named": 'unittest.skip(reason="reason")',
        }
        source = "import unittest\n" + "".join(
            f"\n@{decorator}\ndef test_{name}():\n    assert True\n"
            for name, decorator in decorators.items()
        )
        plain = "import unittest\n" + "".join(
            f"\ndef test_{name}():\n    assert True\n" for name in decorators
        )
        base = self.commit({path: plain})
        self.commit({path: source})
        found = self.report(base)["findings"]
        self.assertEqual([(f["test"], f["marker"]) for f in found if f["rule"] == "AP-T003"],
                         [("test_named", "unittest.skip"), ("test_positional", "unittest.skip")])

    def test_new_skip_locates_marker_on_existing_test_and_added_test(self):
        before = """
            import unittest

            raise RuntimeError("scanned modules must never be imported")

            def test_existing():
                assert True
        """
        base = self.commit({"test_first.py": before})
        after = textwrap.dedent(before).replace(
            "def test_existing():", '@unittest.skip("waiting")\ndef test_existing():'
        )
        self.commit({
            "test_first.py": after,
            "test_added.py": """
                import pytest

                @pytest.mark.skip
                def test_new():
                    assert 42 > 0
            """,
        })
        data = self.report(base)
        self.assertEqual(len(data["findings"]), 2)
        self.assertEqual({
            (f["rule"], f["level"], f["path"], f["test"], f["base_line"], f["head_line"], f["marker"])
            for f in data["findings"]
        }, {
            ("AP-T003", "advisory", "test_first.py", "test_existing", 5, 5, "unittest.skip"),
            ("AP-T003", "advisory", "test_added.py", "test_new", None, 3, "pytest.mark.skip"),
        })
        self.assertEqual(data, self.report(base))

    def test_class_skip_affects_each_previously_unskipped_method(self):
        before = """
            import unittest

            class TestGroup(unittest.TestCase):
                def test_one(self):
                    assert 1

                def test_two(self):
                    assert 2

                @unittest.skip("already skipped")
                def test_three(self):
                    assert 3
        """
        base = self.commit({"test_group.py": before})
        after = textwrap.dedent(before).replace(
            "class TestGroup(unittest.TestCase):", '@unittest.skip("maintenance")\nclass TestGroup(unittest.TestCase):'
        )
        self.commit({"test_group.py": after})
        findings = self.report(base)["findings"]
        self.assertEqual(len(findings), 2)
        self.assertEqual({
            (f["rule"], f["test"], f["marker"], f["head_line"]) for f in findings
        }, {
            ("AP-T003", "TestGroup.test_one", "unittest.skip", 3),
            ("AP-T003", "TestGroup.test_two", "unittest.skip", 3),
        })

    def test_keyword_skipif_requires_literal_true_and_string_reason(self):
        conditions = [
            'condition=True, reason="paused"',
            'reason="paused", condition=True',
            'condition=False, reason="run"',
            'condition=bool(1), reason="dynamic"',
            'condition=True, reason=str(1)',
            'condition=True',
            'False, condition=True, reason="mixed"',
        ]
        def source(marked):
            lines = ["import pytest"]
            for i, args in enumerate(conditions):
                if marked:
                    lines.append(f"@pytest.mark.skipif({args})")
                lines.append(f"def test_case_{i}(): assert True")
            return "\n".join(lines) + "\n"

        base = self.commit({"test_kw.py": source(False)})
        self.commit({"test_kw.py": source(True)})
        findings = self.report(base)["findings"]
        self.assertEqual([(f["rule"], f["test"], f["head_line"]) for f in findings],
                         [("AP-T003", "test_case_0", 2), ("AP-T003", "test_case_1", 4)])

    def test_literal_true_skipif_reports_the_new_marker_only(self):
        before = """
            import pytest

            raise RuntimeError("candidate must not be imported")

            def test_example():
                assert True
        """
        base = self.commit({"test_example.py": before})
        after = textwrap.dedent(before).replace(
            "def test_example():", '@pytest.mark.skipif(True, reason="paused")\ndef test_example():'
        )
        head = self.commit({"test_example.py": after})
        findings = self.report(base, head)["findings"]
        self.assertEqual(len(findings), 1)
        finding = findings[0]
        self.assertEqual(
            (finding["rule"], finding["level"], finding["test"], finding["head_line"], finding["marker"]),
            ("AP-T003", "advisory", "test_example", 5, "pytest.mark.skipif"),
        )
        self.commit({"test_example.py": after.replace("paused", "new reason")})
        self.assertEqual(self.report(head)["findings"], [])

    def test_pytest_skipif_multiple_literal_conditions_have_or_semantics(self):
        path = "test_multi_skip.py"
        base = self.commit({path: textwrap.dedent("""
            import pytest

            def test_multi():
                assert True

            class TestWholeClass:
                def test_member(self):
                    assert True

            def test_all_false():
                assert True

            def test_dynamic():
                assert True

            def test_numeric():
                assert True
        """)})
        head = self.commit({path: textwrap.dedent("""
            import pytest

            @pytest.mark.skipif(False, True, reason="maintenance")
            def test_multi():
                assert True

            @pytest.mark.skipif(True, False, reason="scheduled")
            class TestWholeClass:
                def test_member(self):
                    assert True

            @pytest.mark.skipif(False, False, reason="normal")
            def test_all_false():
                assert True

            @pytest.mark.skipif(platform_only, True, reason="environment")
            def test_dynamic():
                assert True

            @pytest.mark.skipif(0, True, reason="outside the literal form")
            def test_numeric():
                assert True
        """)})
        report = self.report(base, head)
        self.assertEqual(
            {(f["rule"], f["test"], f["head_line"], f["marker"]) for f in report["findings"]},
            {("AP-T003", "test_multi", 3, "pytest.mark.skipif"),
             ("AP-T003", "TestWholeClass.test_member", 7, "pytest.mark.skipif")},
        )

    def test_literal_unittest_condition_reports_class_and_method_markers(self):
        before = """
            import unittest

            raise RuntimeError("candidate must not be imported")

            class TestGroup(unittest.TestCase):
                def test_one(self):
                    assert True

                @unittest.skip("previously disabled")
                def test_already(self):
                    assert True

            class TestSeparate(unittest.TestCase):
                def test_two(self):
                    assert True
        """
        base = self.commit({"test_group.py": before})
        after = textwrap.dedent(before).replace(
            "class TestGroup", '@unittest.skipIf(True, "maintenance")\nclass TestGroup'
        ).replace(
            "    def test_two", '    @unittest.skipUnless(False, "temporarily disabled")\n    def test_two'
        )
        head = self.commit({"test_group.py": after})
        self.assertEqual({
            (f["rule"], f["test"], f["marker"], f["head_line"])
            for f in self.report(base, head)["findings"]
        }, {
            ("AP-T003", "TestGroup.test_one", "unittest.skipIf", 5),
            ("AP-T003", "TestSeparate.test_two", "unittest.skipUnless", 15),
        })
        self.commit({"test_group.py": after.replace("maintenance", "updated reason")})
        self.assertEqual(self.report(head)["findings"], [])

    def test_unittest_condition_requires_direct_literal_boolean_and_reason(self):
        base = self.commit({"test_conditions.py": "def test_example():\n    assert True\n"})
        self.commit({
            "test_conditions.py": """
                import unittest
                import unittest as unit

                @unittest.skipIf(False, "not skipped")
                @unittest.skipUnless(True, "not skipped")
                @unittest.skipIf(1, "unsupported truthy non-boolean")
                @unittest.skipUnless(0, "unsupported falsy non-boolean")
                @unittest.skipIf(on_windows, "dynamic condition")
                @unittest.skipUnless(False, reason_variable)
                @unittest.skipIf(True)
                @unittest.skipIf(True, "reason", "third argument")
                @unittest.skipIf(True, "reason", **extra)
                @unit.skipIf(True, "alias not resolved")
                def test_example():
                    assert True
            """,
        })
        self.assertEqual(self.report(base)["findings"], [])

    def test_existing_and_conditional_marks_and_nontest_files_are_quiet(self):
        old = """
            import pytest
            import unittest

            @pytest.mark.skip(reason="old")
            def test_already():
                pass

            def test_conditional():
                pass

            def test_message():
                pass
        """
        base = self.commit({"test_marks.py": old})
        self.commit({
            "test_marks.py": """
                import pytest
                import unittest

                @pytest.mark.skipif(True, reason="changed reason and spelling")
                def test_already():
                    pass

                @pytest.mark.skipif(False, reason="disabled condition")
                @pytest.mark.skipif(platform_only, reason="platform")
                @pytest.mark.skipif(1, reason="integer is not a boolean literal")
                @pytest.mark.skipif(True)
                @pytest.mark.skipif(True, reason=None)
                @pytest.mark.skipif(True, condition=False, reason="explicit override")
                @pytest.mark.xfail(reason="expected failure")
                def test_conditional():
                    pass

                @custom.mark.skip("unrelated decorator")
                def test_message():
                    print("@pytest.mark.skip")
                    # @unittest.skip("comment")
            """,
            "helper.py": "def broken(\n",
        })
        self.assertEqual(self.report(base)["findings"], [])

    def test_moving_or_renaming_tests_with_unchanged_bodies_is_quiet(self):
        old = """
            def test_even():
                assert 8 % 2 == 0

            class TestNames:
                def test_short(self):
                    assert len("name") == 4
        """
        base = self.commit({
            "test_source.py": old,
            "test_keep.py": "def test_sentinel():\n    pass\n",
        })
        self.commit({
            "test_source.py": None,
            "nested/even_test.py": old.replace("test_even", "test_divisible")
                                      .replace("TestNames", "TestLengths"),
            "test_keep.py": "def test_sentinel_renamed():\n    pass\n",
        })
        self.assertEqual(self.report(base)["findings"], [])

    def test_moved_test_with_only_a_docstring_change_is_not_reported_deleted(self):
        base = self.commit({
            "test_original.py": 'def test_old():\n    """Old intent."""\n    assert 7\n',
            "test_other.py": 'def test_other():\n    assert 8\n    "old literal"\n',
        })
        head = self.commit({
            "test_original.py": None,
            "test_renamed.py": 'def test_new():\n    """Clarified intent."""\n    assert 7\n',
            "test_other.py": None,
            "test_changed.py": 'def test_changed():\n    assert 8\n    "new literal"\n',
        })
        findings = self.report(base, head)["findings"]
        self.assertEqual([(f["rule"], f["test"]) for f in findings],
                         [("AP-T002", "test_other")])

    def test_ambiguous_moves_and_duplicate_test_names_have_no_attributable_deletion(self):
        base = self.commit({
            "test_ambiguous.py": """
                def test_left():
                    assert 1

                def test_right():
                    assert 1

                def test_repeated():
                    assert 2

                def test_repeated():
                    assert 3

                def test_becomes_repeated():
                    assert 4
                    assert 5

                def test_really_gone():
                    assert 6
            """,
        })
        self.commit({
            "test_ambiguous.py": """
                def test_combined():
                    assert 1

                def test_repeated():
                    assert 3

                def test_becomes_repeated():
                    assert 4

                def test_becomes_repeated():
                    assert 5
            """,
        })
        findings = self.report(base)["findings"]
        self.assertEqual([(f["rule"], f["test"]) for f in findings], [
            ("AP-T002", "test_really_gone"),
        ])

    def test_duplicate_class_bindings_do_not_attribute_methods_across_snapshots(self):
        base = self.commit({
            "test_group.py": """
                class TestGroup:
                    def test_changed(self):
                        assert 1
                        assert 2

                    def test_missing(self):
                        assert 3

                def test_unrelated():
                    assert 4
                    assert 5
            """,
        })
        head = self.commit({
            "test_group.py": """
                import pytest

                class TestGroup:
                    @pytest.mark.skip(reason="shadowed class")
                    def test_changed(self):
                        assert 1

                class TestGroup:
                    def test_other(self):
                        assert 6

                def test_unrelated():
                    assert 4
            """,
        })
        findings = self.report(base, head)["findings"]
        self.assertEqual([(item["rule"], item["test"]) for item in findings],
                         [("AP-T001", "test_unrelated")])
        self.assertEqual(self.report(head, base)["findings"], [])

    def test_ambiguous_class_implementation_prevents_cross_file_skip_attribution(self):
        base = self.commit({
            "test_old.py": "class TestBefore:\n    def test_old(self):\n        assert 7\n",
            "test_group.py": "class TestGroup:\n    def test_unique(self):\n        assert 8\n",
        })
        head = self.commit({
            "test_old.py": None,
            "test_group.py": """
                import pytest

                class TestGroup:
                    @pytest.mark.skip(reason="ambiguous move")
                    def test_maybe_moved(self):
                        assert 7

                class TestGroup:
                    def test_unique(self):
                        assert 8
            """,
        })
        self.assertEqual(self.report(base, head)["findings"], [])

    def test_new_skip_on_a_unique_move_points_to_both_snapshots(self):
        base = self.commit({"test_first.py": "def test_old():\n    assert 12\n"})
        self.commit({
            "test_first.py": None,
            "test_second.py": """
                import pytest

                @pytest.mark.skip(reason="waiting")
                def test_new():
                    assert 12
            """,
        })
        findings = self.report(base)["findings"]
        self.assertEqual(len(findings), 1)
        item = findings[0]
        self.assertEqual(item["rule"], "AP-T003")
        self.assertEqual((item["base_path"], item["base_test"], item["base_line"]),
                         ("test_first.py", "test_old", 1))
        self.assertEqual((item["path"], item["test"], item["head_line"]),
                         ("test_second.py", "test_new", 3))

    def test_unparseable_added_file_keeps_matched_evidence_and_withholds_uncertain_removals(self):
        base = self.commit({
            "test_gone.py": "def test_possible_move():\n    assert 7\n",
            "test_keep.py": "def test_kept():\n    assert 1\n",
        })
        self.commit({
            "test_gone.py": None,
            "test_keep.py": "import unittest\n@unittest.skip('waiting')\ndef test_kept():\n    assert 1\n",
            "test_broken.py": "def test_possible_move(\n",
        })
        data = self.report(base, expected_code=2)
        self.assertEqual([(i["path"], i["side"]) for i in data["incomplete"]],
                         [("test_broken.py", "head")])
        self.assertEqual(
            [(f["rule"], f["test"]) for f in data["findings"]], [("AP-T003", "test_kept")]
        )
        result = self.scan(base, output_format="text")
        self.assertEqual(result.returncode, 2)
        self.assertIn("test_broken.py", result.stderr)

    def test_unparseable_deleted_file_is_incomplete(self):
        base = self.commit({"test_old.py": "def test_previous(\n"})
        self.commit({
            "test_old.py": None,
            "test_fresh.py": "import pytest\n@pytest.mark.skip\ndef test_previous():\n    pass\n",
        })
        data = self.report(base, expected_code=2)
        self.assertEqual([(i["path"], i["side"]) for i in data["incomplete"]],
                         [("test_old.py", "base")])
        self.assertEqual(data["findings"], [])

    def test_too_many_changed_test_paths_returns_an_error(self):
        base = self.commit({"README": "fixture"})
        self.commit({f"test_many_{n}.py": "def test_one():\n    pass\n" for n in range(251)})
        result = self.scan(base)
        self.assertEqual(result.returncode, 2, (result.stdout, result.stderr))
        self.assertIn("250", json.loads(result.stdout)["error"])

    def test_large_added_blob_is_incomplete_but_identical_commits_are_complete(self):
        base = self.commit({"README": "fixture"})
        head = self.commit({"test_large.py": "#" + "x" * (512 * 1024) + "\n"})
        data = self.report(base, head, expected_code=2)
        self.assertEqual(len(data["incomplete"]), 1)
        issue = data["incomplete"][0]
        self.assertEqual((issue["side"], issue["path"]), ("head", "test_large.py"))
        self.assertIn("size limit", issue["reason"])
        same = self.report(head, head)
        self.assertEqual(same["compared_files"], 0)
        self.assertEqual(same["findings"], [])

    def test_regular_to_symlink_type_change_is_skipped_in_both_directions(self):
        base = self.commit({
            "test_entry.py": "def test_one():\n    assert True\n",
            "link_payload.txt": "destination.py",
        })
        blob = self.git("rev-parse", base + ":link_payload.txt")
        self.git("update-index", "--cacheinfo", f"120000,{blob},test_entry.py")
        self.git("commit", "-qm", "change entry mode")
        head = self.git("rev-parse", "HEAD")

        for old, new in ((base, head), (head, base)):
            with self.subTest(old=old, new=new):
                report = self.report(old, new, expected_code=2)
                self.assertEqual(report["skipped_nonregular"], 1)
                self.assertEqual(report["findings"], [])
                self.assertEqual(report["incomplete"], [{
                    "path": "test_entry.py",
                    "side": "head" if new == head else "base",
                    "reason": "nonregular test path; source was not read",
                }])


    def test_skipped_test_link_withholds_unmatched_evidence(self):
        base = self.commit({
            "test_gone.py": "def test_possible_move():\n    assert 7\n",
            "test_kept.py": "def test_kept():\n    assert 1\n    assert 2\n",
            "support.py": "def test_possible_move():\n    assert 7\n",
            "link_payload.txt": "support.py",
        })
        self.commit({
            "test_gone.py": None,
            "test_kept.py": "def test_kept():\n    assert 1\n",
            "test_new.py": "import pytest\n@pytest.mark.skip\ndef test_new():\n    pass\n",
        })
        blob = self.git("rev-parse", base + ":link_payload.txt")
        self.git("update-index", "--add", "--cacheinfo", f"120000,{blob},test_link.py")
        self.git("commit", "-qm", "test link entry")
        report = self.report(base, expected_code=2)
        self.assertEqual(report["skipped_nonregular"], 1)
        self.assertEqual([(item["rule"], item["test"]) for item in report["findings"]],
                         [("AP-T001", "test_kept")])
        self.assertEqual(report["incomplete"], [{
            "path": "test_link.py", "side": "head",
            "reason": "nonregular test path; source was not read",
        }])
        text = self.scan(base, output_format="text")
        self.assertEqual(text.returncode, 2)
        self.assertIn("incomplete: head 'test_link.py': nonregular test path", text.stderr)
        self.assertIn("AP-T001", text.stdout)
        self.assertNotIn("support.py", text.stdout + text.stderr)

    def test_skipped_non_test_link_does_not_hide_test_deletion(self):
        base = self.commit({
            "test_gone.py": "def test_removed():\n    assert 7\n",
            "module.py": "VALUE = 1\n",
            "link_payload.txt": "missing.py",
        })
        self.commit({"test_gone.py": None})
        blob = self.git("rev-parse", base + ":link_payload.txt")
        self.git("update-index", "--cacheinfo", f"120000,{blob},module.py")
        self.git("commit", "-qm", "non-test link entry")
        report = self.report(base)
        self.assertEqual(report["skipped_nonregular"], 1)
        self.assertEqual([(item["rule"], item["test"]) for item in report["findings"]],
                         [("AP-T002", "test_removed")])
