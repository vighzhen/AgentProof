"""Verify SHA-256 Git object attribution through the public offline CLI."""
import json

if __package__:
    from .git_fixture import GitFixture
else:
    from git_fixture import GitFixture


class Sha256EvidenceTest(GitFixture):
    def test_commit_blob_and_missing_ids_follow_repository_object_format(self):
        # Initialize a fresh history rather than changing the existing fixture format.
        sha256 = self.repo / "sha256"
        sha256.mkdir()
        self.repo = sha256
        self.git("init", "-q", "--template=", "--object-format=sha256")
        self.assertEqual(self.git("rev-parse", "--show-object-format"), "sha256")
        policy = json.dumps({"protected_paths": ["guards"]})
        base = self.commit({
            ".agentproof.json": policy,
            "guards/old.txt": "review bytes",
            "test_example.py": "def test_sample():\n    assert True\n",
        })
        head = self.commit({
            "guards/old.txt": None,
            "guards/new.txt": "review bytes",
            "test_example.py": "def test_sample():\n    pass\n",
        })
        expected_blob = self.git("rev-parse", base + ":guards/old.txt")
        self.assertRegex(expected_blob, r"^[0-9a-f]{64}$")
        self.assertEqual(expected_blob, self.git("rev-parse", head + ":guards/new.txt"))
        result = self.scan(base, head)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["base"], report["head"]), (base, head))
        self.assertTrue(all(len(oid) == 64 for oid in (base, head)))
        self.assertEqual(report["incomplete"], [])
        self.assertEqual(report["compared_files"], 1)
        rows = {(row["rule"], row["path"]): row for row in report["findings"]}
        old = rows.pop(("AP-P001", "guards/old.txt"))
        new = rows.pop(("AP-P001", "guards/new.txt"))
        assertion = rows.pop(("AP-T001", "test_example.py"))
        self.assertFalse(rows)
        self.assertEqual((old["change_type"], old["old_oid"], old["new_oid"]),
                         ("deleted", expected_blob, "0" * 64))
        self.assertEqual((new["change_type"], new["old_oid"], new["new_oid"]),
                         ("added", "0" * 64, expected_blob))
        self.assertEqual((assertion["before"], assertion["after"]), (1, 0))
