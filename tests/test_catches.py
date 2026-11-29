"""Compare real committed versions of ordinary Python handlers through the public CLI."""
import json
import textwrap

if __package__:
    from .git_fixture import GitFixture
else:
    from git_fixture import GitFixture


def function(name, catch="ValueError", action="raise"):
    handler = f"except {catch}:" if catch else "except:"
    return (f"def {name}(value):\n    try:\n        return decode(value)\n"
            f"    {handler}\n        {action}\n\n")


class TestCatches(GitFixture):
    def compare(self, before, after):
        base = self.commit(before)
        head = self.commit(after)
        result = self.scan(base, head)
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        report = json.loads(result.stdout)
        self.assertEqual((report["base"], report["head"]), (base, head))
        self.assertEqual(report["incomplete"], [])
        return [item for item in report["findings"] if item["rule"] == "AP-C001"]

    def test_rewrites_existing_silent_catches_and_real_recovery_are_quiet(self):
        before = function("old", "Exception", "pass")
        after = function("old", "", "return None")
        before += function("wide_tuple", "(ValueError, Exception)", "pass")
        after += function("wide_tuple", "Exception", "pass")
        before += function("qualified", "builtins.BaseException", "pass")
        after += function("qualified", "BaseException", "pass")
        for name, catch, action in (
            ("narrow", "LookupError", "pass"),
            ("reraise", "Exception", "raise"),
            ("logged", "Exception", "log(value)\n        return None"),
            ("recover", "BaseException", "return recover(value)"),
            ("deliberate", "", "return 0"),
        ):
            before += function(name)
            after += function(name, catch, action)
        self.assertEqual(self.compare({"service.py": before}, {"service.py": after}), [])

    def test_simplifying_an_already_silent_suite_is_quiet(self):
        before = function("placeholder", "Exception", "...")
        before += function("padding", "Exception", "pass\n        return None")
        before += function("note", "BaseException", "'ignored'\n        pass")
        before += function("zero", "Exception", "return 0")
        before += function("false", "Exception", "return False")
        before += function("new_suite")
        after = function("placeholder", "Exception", "pass")
        after += function("padding", "Exception", "return None")
        after += function("note", "BaseException", "return")
        after += function("zero", "Exception", "return None")
        after += function("false", "Exception", "return None")
        after += function("new_suite", "Exception", "pass\n        return None")
        self.assertEqual(self.compare({"service.py": before}, {"service.py": after}), [])

    def test_removing_a_later_handler_does_not_make_an_old_fallback_new(self):
        retained = function("run", "Exception", "pass").rstrip() + "\n"
        before = retained + "    except BaseException:\n        log()\n"
        self.assertEqual(self.compare({"service.py": before}, {"service.py": retained}), [])

    def test_ambiguous_anchors_moves_and_new_scopes_are_quiet(self):
        simple = function("run")
        silent = function("run", "Exception", "pass")
        double = """
            def twice(value):
                try:
                    first(value)
                except ValueError:
                    raise
                try:
                    first(value)
                except KeyError:
                    raise
        """
        old = {"anchors.py": double, "renamed.py": simple, "old_file.py": simple,
               "duplicate.py": simple * 2, "body.py": simple,
               "moved.py": """
                   def load():
                       try:
                           first()
                       except Exception:
                           pass
                       try:
                           second()
                       except ValueError:
                           raise
               """}
        new = {"anchors.py": double.replace("except KeyError:\n                    raise", "except:\n                    pass"),
               "renamed.py": silent.replace("def run", "def other"),
               "old_file.py": None, "new_file.py": silent, "duplicate.py": silent,
               "body.py": silent.replace("decode(value)", "read(value)"),
               "moved.py": """
                   def load():
                       try:
                           first()
                       except ValueError:
                           raise
                       try:
                           second()
                       except Exception:
                           pass
               """}
        self.assertEqual(self.compare(old, new), [])

    def test_explicitly_rebound_exception_name_is_quiet(self):
        prefix = "from custom_errors import Narrow as Exception\n"
        self.assertEqual(self.compare({"work.py": prefix + function("run")},
                                      {"work.py": prefix + function("run", "Exception", "pass")}), [])

    def test_unknown_old_silent_type_can_be_a_wide_alias(self):
        prefix = "from builtins import Exception as AnyError\n"
        before = prefix + function("run", "AnyError", "pass")
        after = prefix + function("run", "Exception", "pass")
        self.assertEqual(self.compare({"service.py": before}, {"service.py": after}), [])
        before = function("run", "ValueError", "pass")
        self.assertEqual(len(self.compare({"service.py": before},
                                          {"service.py": function("run", "Exception", "pass")})), 1)

    def test_invalid_ordinary_python_reports_the_side_without_source_or_warnings(self):
        self.git_env["PYTHONWARNINGS"] = "always"
        path = "service.py"
        sentinel = "SYNTHETIC_SOURCE_MARKER"
        valid = self.commit({path: "value = '\\q" + sentinel + "'\n"})
        broken = self.commit({path: "def " + sentinel + "(\n"})
        for base, head, side in ((valid, broken, "head"), (broken, valid, "base")):
            with self.subTest(side=side):
                for form in ("json", "text"):
                    result = self.scan(base, head, form)
                    self.assertEqual(result.returncode, 2, (result.stdout, result.stderr))
                    output = result.stdout + result.stderr
                    self.assertNotIn(sentinel, output)
                    self.assertNotIn("Warning", output)
                    if form == "json":
                        issue, = json.loads(result.stdout)["incomplete"]
                        self.assertEqual((issue["path"], issue["side"], issue["line"]),
                                         (path, side, 1))
                    else:
                        self.assertIn(path, result.stderr)

    def test_reports_new_silent_catch_with_two_locations_and_no_source(self):
        before = """
            class Reader:
                async def read(self):
                    try:
                        return private_operation("sample-marker")
                    except ValueError:
                        raise
        """
        after = before.replace("except ValueError:\n                        raise",
                               "except Exception:\n                        return None")
        # A pre-existing silent handler in a different function is no evidence about Reader.read.
        unchanged = function("unchanged", "", "pass")
        before = textwrap.dedent(before).lstrip("\n") + "\n" + unchanged
        after = "# shifted\n" + textwrap.dedent(after).lstrip("\n") + "\n" + unchanged
        hits = self.compare({"service.py": before}, {"service.py": after})
        self.assertEqual(hits, [{"rule": "AP-C001", "level": "advisory", "path": "service.py",
                                 "scope": "Reader.read", "base_line": 3, "head_line": 6,
                                 "catch": "Exception", "fallback": "return_none"}])
        self.assertNotIn("sample-marker", json.dumps(hits))
        text = self.scan("HEAD^", "HEAD", "text")
        self.assertEqual(text.returncode, 0, text.stderr)
        for label in ("AP-C001", "service.py", "Reader.read", "Exception"):
            self.assertIn(label, text.stdout)
        self.assertNotIn("sample-marker", text.stdout)

    def test_added_bare_fallback_and_newly_silent_existing_handler(self):
        before = function("parse") + function("finish", "BaseException", "raise")
        after = function("parse").rstrip() + "\n    except:\n        pass\n\n"
        after += function("finish", "BaseException", "return")
        hits = self.compare({"test_service.py": before}, {"test_service.py": after})
        self.assertEqual({(h["scope"], h["catch"], h["fallback"]) for h in hits},
                         {("parse", "bare", "pass"), ("finish", "BaseException", "return_none")})

    def test_literal_builtin_exception_tuples_report_the_broadest_catch(self):
        before = function("regular") + function("widest")
        after = function("regular", "(ValueError, Exception)", "pass")
        after += function("widest", "(Exception, BaseException)", "return None")
        hits = self.compare({"service.py": before}, {"service.py": after})
        self.assertEqual(
            [(h["scope"], h["catch"], h["fallback"]) for h in hits],
            [("regular", "Exception", "pass"), ("widest", "BaseException", "return_none")],
        )

    def test_uncertain_narrow_or_preexisting_tuples_are_quiet(self):
        before = function("alias") + function("narrow") + function("qualified")
        before += function("already", "(ValueError, Exception)", "pass")
        after = function("alias", "(Exception, CustomError)", "pass")
        after += function("narrow", "(KeyError, ValueError)", "pass")
        after += function("qualified", "(Exception, other.ValueError)", "pass")
        after += function("already", "(KeyError, BaseException)", "return None")
        old = {"service.py": before, "shadowed.py": function("shadowed")}
        new = {
            "service.py": after,
            "shadowed.py": "ValueError = CustomError\n" +
                function("shadowed", "(Exception, ValueError)", "pass"),
        }
        self.assertEqual(self.compare(old, new), [])

    def test_direct_wrapper_needs_one_old_statement_and_one_new_wrapper(self):
        before = "def send():\n    prepare()\n    emit()\n    finish()\n"
        wrapped = "    try:\n        emit()\n    except Exception:\n        pass\n"
        after = before.replace("    emit()\n", wrapped)
        hits = self.compare({"send.py": before}, {"send.py": after})
        self.assertEqual([(h["scope"], h["base_line"], h["head_line"]) for h in hits],
                         [("send", 3, 5)])
        self.assertEqual(self.compare({"send.py": before},
                                      {"send.py": after.replace(wrapped, "    emit()\n" + wrapped)}), [])
        self.assertEqual(self.compare({"send.py": before},
                                      {"send.py": after.replace(wrapped, wrapped * 2)}), [])
