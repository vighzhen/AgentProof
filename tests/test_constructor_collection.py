import json
from git_fixture import GitFixture


class ConstructorCollection(GitFixture):
    def test_plain_constructed_classes_do_not_emit_new_skip_evidence(self):
        constructors = {
            "test_init.py": "    def __init__(self): pass\n",
            "test_new.py": "    def __new__(cls): return object.__new__(cls)\n",
            "test_plain.py": "",
            "test_rebound.py": (
                "    def __init__(self): pass\n"
                "    __init__ = object.__init__\n"
            ),
            "test_conditional.py": "    if False:\n        def __init__(self): pass\n",
            "test_external_reset.py": "    def __init__(self): pass\n",
            "test_decorated.py": "    @passthrough\n    def __init__(self): pass\n",
            "test_reflected.py": (
                "    def __init__(self): pass\n"
                "    locals()['__init__'] = object.__init__\n"
            ),
            "test_unittest.py": (
                "    def __init__(self, methodName='runTest'):\n"
                "        super().__init__(methodName)\n"
            ),
        }

        def files(marked):
            result = {}
            for name, constructor in constructors.items():
                base = "(unittest.TestCase)" if name == "test_unittest.py" else ""
                source = "import pytest\nimport unittest\n"
                if name == "test_decorated.py":
                    source += "def passthrough(fn): return object.__init__\n"
                source += "class TestExample" + base + ":\n" + constructor
                if marked:
                    marker = ("@unittest.skip" if base else "@pytest.mark.skip")
                    source += f"    {marker}('paused')\n"
                source += "    def test_case(self): assert True\n"
                if name == "test_external_reset.py":
                    source += "TestExample.__init__ = object.__init__\n"
                result[name] = source
            return result

        result = self.scan(self.commit(files(False)), self.commit(files(True)))
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["incomplete"], [])
        self.assertEqual(
            [(f["rule"], f["path"], f["test"]) for f in report["findings"]],
            [("AP-T003", path, "TestExample.test_case") for path in sorted(constructors)
             if path not in {"test_init.py", "test_new.py"}],
        )
