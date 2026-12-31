import json
from git_fixture import GitFixture


class ClassLocalSkip(GitFixture):
    def test_class_mark_respects_scope_and_collection_guards(self):
        plain = '    pytestmark = pytest.mark.skip(reason="halt")\n'
        def sources(with_marks):
            shapes = {
                "test_plain.py": ("", plain),
                "test_list.py": ("", '    pytestmark = [pytest.mark.skip(reason="halt")]\n'),
                "test_tuple.py": ("", '    pytestmark = (pytest.mark.skip(reason="halt"),)\n'),
                "test_shadow.py": ("    pytest = Facade()\n", plain),
                "test_disabled.py": ("    __test__ = 0\n", plain),
                "test_reenabled.py": ("    __test__ = False\n", plain),
                "test_conditional.py": ("", "    if False:\n    " + plain),
                "test_nested.py": ("", "    class Inner:\n    " + plain),
            }
            facade = ("import pytest\nclass Marks:\n    skip = staticmethod(lambda **_: [])\n"
                      "class Facade:\n    mark = Marks()\n")
            return {
                name: facade + "class TestSample:\n" + prelude + (mark if with_marks else "")
                + "    def test_class(self): assert True\n"
                + ("TestSample.__test__ = True\n" if name == "test_reenabled.py" else "")
                + "def test_module(): assert True\n" for name, (prelude, mark) in shapes.items()
            }

        r = self.scan(self.commit(sources(False)), self.commit(sources(True)))
        self.assertEqual(r.returncode, 0, r.stderr)
        report = json.loads(r.stdout)
        self.assertEqual(report["incomplete"], [])
        self.assertEqual(
            [(x["rule"], x["path"], x["test"]) for x in report["findings"]],
            [("AP-T003", name, "TestSample.test_class") for name in (
                "test_list.py", "test_plain.py", "test_reenabled.py")],
        )
        # Export the same fixtures to a temp directory as a real-pytest oracle
        # only in the separate experiment, not in this dependency-free suite.
