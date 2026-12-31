import unittest

from agentproof.testsyntax import tests_in as parse_tests


class TestXfailNone(unittest.TestCase):
    def test_module_and_class_markers(self):
        cases = (
            ("pytest.mark.xfail(None)", True),
            ("pytest.mark.xfail(raises=None)", True),
            ("pytest.mark.xfail(None, raises=None)", True),
            ("pytest.mark.xfail(raises=Factory())", False),
        )
        for scope in ("module", "class"):
            for expression, expected in cases:
                with self.subTest(scope=scope, expression=expression):
                    assignment = f"pytestmark = [{expression}, pytest.mark.skip(reason='maintenance')]"
                    source = (
                        f"import pytest\n{assignment}\ndef test_case(): assert True\n"
                        if scope == "module" else
                        f"import pytest\nclass TestCases:\n    {assignment}\n    def test_case(self): assert True\n"
                    )
                    ((_, (test,)),) = parse_tests(source)[0].items()
                    self.assertIs(test.skip is not None, expected)
