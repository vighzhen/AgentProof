import unittest

from agentproof.testsyntax import tests_in as collect_tests


SOURCE = """\
import pytest
import unittest

__test__ = False
pytestmark = pytest.mark.skip(reason="module")

@pytest.mark.skip(reason="function")
def test_function():
    pass

@pytest.mark.skip(reason="class")
@unittest.skip("class")
class TestClass(unittest.TestCase):
    def test_inherits(self):
        pass

class TestMethods(unittest.TestCase):
    @pytest.mark.skip(reason="first")
    @unittest.skip("second")
    def test_first(self):
        pass

    @unittest.skip("first")
    @pytest.mark.skip(reason="second")
    def test_second(self):
        pass

    def test_plain(self):
        pass

@pytest.mark.skip(reason="class")
class TestOrdinary:
    def test_method(self):
        pass
"""


def evidence(source):
    entries, _ = collect_tests(source)
    return {name: (tests[0].skip, tests[0].fingerprint) for name, tests in entries.items()}


class ModuleCollectionTests(unittest.TestCase):
    def test_literal_module_disable_preserves_only_unittest_marks(self):
        result = evidence(SOURCE)
        expected = {
            "test_function": None,
            "TestClass.test_inherits": "unittest.skip",
            "TestMethods.test_first": "unittest.skip",
            "TestMethods.test_second": "unittest.skip",
            "TestMethods.test_plain": None,
            "TestOrdinary.test_method": None,
        }
        self.assertEqual(
            {name: marker[0] if marker else None for name, (marker, _) in result.items()},
            expected,
        )
        enabled = evidence(SOURCE.replace("__test__ = False", "__test__ = True"))
        self.assertEqual({n: v[1] for n, v in result.items()}, {n: v[1] for n, v in enabled.items()})

    def test_reassignments_and_dynamic_flags_are_not_inferred(self):
        for source in (
            SOURCE + "\n__test__ = True\n",
            SOURCE.replace("__test__ = False", "__test__ = bool(0)"),
            SOURCE.replace("__test__ = False", "if False:\n    __test__ = False"),
        ):
            with self.subTest(source=source):
                self.assertEqual(evidence(source)["test_function"][0][0], "pytest.mark.skip")

    def test_explicit_module_namespace_access_preserves_skip_evidence(self):
        for mutation in (
            "globals()['__test__'] = True",
            "locals()['__test__'] = True",
            "import builtins; builtins.globals()['__test__'] = True",
            "from builtins import globals as namespace; namespace()['__test__'] = True",
            "import sys; sys.modules[__name__].__test__ = True",
            "ns = vars(); ns.update({'__test__': True})",
            "exec('__test__ = True')",
            "def enable():\n    global __test__\n    __test__ = True\nenable()",
        ):
            with self.subTest(mutation=mutation):
                marker = evidence(SOURCE + "\n" + mutation + "\n")["test_function"][0]
                self.assertIsNotNone(marker)
                self.assertEqual(marker[0], "pytest.mark.skip")
