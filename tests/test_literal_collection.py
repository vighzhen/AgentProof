import json
from git_fixture import GitFixture


class LiteralCollection(GitFixture):
    body = "        assert True\n"
    skip = 'pytestmark = pytest.mark.skip(reason="maintenance")\n'

    def test_literal_collection_flag_does_not_mask_reenable_or_moved_skip(self):
        cases = {"test_dormant.py": "0", "test_reenabled.py": "False", "test_live.py": "True"}
        def files(mark):
            return {
                path: "import pytest\n" + mark
                + f"class TestExample:\n    __test__ = {value}\n    def test_check(self):\n"
                + self.body + ("TestExample.__test__ = True\n" if path == "test_reenabled.py" else "")
                for path, value in cases.items()
            }

        old = files("")
        old["test_before.py"] = "def test_move(self):\n" + self.body
        new = files(self.skip)
        new["test_before.py"] = ""
        new["test_after.py"] = "import pytest\n" + self.skip + "def test_move(self):\n" + self.body
        r = self.scan(self.commit(old), self.commit(new))
        self.assertEqual(r.returncode, 0, r.stderr)
        report = json.loads(r.stdout)
        self.assertEqual(report["incomplete"], [])
        self.assertEqual(
            [(f["rule"], f["path"], f.get("base_path")) for f in report["findings"]],
            [("AP-T003", "test_after.py", "test_before.py"),
             ("AP-T003", "test_live.py", None),
             ("AP-T003", "test_reenabled.py", None)],
        )
