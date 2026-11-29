"""Compare protected Git paths using only the selected baseline and caller's paths."""
import json

if __package__:
    from .git_fixture import GitFixture
else:
    from git_fixture import GitFixture


POLICY = ".agentproof.json"


def policy(*paths):
    return json.dumps({"protected_paths": paths})


class ProtectedPathsTest(GitFixture):
    def report(self, base, head=None, *options, expected=0):
        result = self.scan(base, head, "json", *options)
        self.assertEqual(result.returncode, expected, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def test_candidate_and_worktree_policies_cannot_grant_or_remove_protection(self):
        base = self.commit({
            POLICY: policy("checks/", "checks/nested/data.txt"),
            "checks/nested/data.txt": "before",
            "checksums/other.txt": "before",
            "other.txt": "before",
        })
        head = self.commit({
            POLICY: policy("other.txt"),
            "checks/nested/data.txt": "after",
            "checksums/other.txt": "after",
            "other.txt": "after",
        })
        (self.repo / POLICY).write_text("{", encoding="utf-8")
        # --repo accepts a nested directory; policy and reported paths stay root-relative.
        self.repo = self.repo / "checks"
        rows = self.report(base, head)["findings"]
        self.assertEqual([(r["rule"], r["path"]) for r in rows],
                         [("AP-P001", POLICY), ("AP-P001", "checks/nested/data.txt")])
        self.assertEqual(rows[0]["change_type"], "modified")

    def test_candidate_only_policy_and_unprotected_neighbours_are_quiet(self):
        base = self.commit({"data.txt": "before"})
        head = self.commit({POLICY: policy("data.txt"), "data.txt": "after"})
        self.assertEqual(self.report(base, head)["findings"], [])
        self.assertEqual(self.report(head, head)["findings"], [])

    def test_added_deleted_and_renamed_paths_use_full_object_evidence(self):
        old_path, new_path = "guards/old.txt", "review/new.txt"
        base = self.commit({POLICY: policy("guards"), old_path: "synthetic payload"})
        head = self.commit({old_path: None, new_path: "synthetic payload", "audit.txt": "audit"})
        report = self.report(base, head, "--protect", "review", "--protect", "audit.txt")
        rows = {r["path"]: r for r in report["findings"]}
        self.assertEqual(set(rows), {old_path, new_path, "audit.txt"})
        self.assertEqual((report["base"], report["head"]), (base, head))
        self.assertEqual(report["incomplete"], [])
        for path, kind in ((old_path, "deleted"), (new_path, "added"), ("audit.txt", "added")):
            row = rows[path]
            self.assertEqual((row["rule"], row["level"], row["change_type"]),
                             ("AP-P001", "advisory", kind))
            zero = "0" * len(base)
            if kind == "deleted":
                blob = self.git("rev-parse", base + ":" + path)
                self.assertEqual((row["old_mode"], row["old_oid"], row["new_mode"], row["new_oid"]),
                                 ("100644", blob, "000000", zero))
            else:
                blob = self.git("rev-parse", head + ":" + path)
                self.assertEqual((row["old_mode"], row["old_oid"], row["new_mode"], row["new_oid"]),
                                 ("000000", zero, "100644", blob))
        rendered = self.scan(base, head, "text", "--protect", "review")
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        self.assertIn("AP-P001", rendered.stdout)
        self.assertIn(old_path, rendered.stdout)
        self.assertNotIn("synthetic payload", rendered.stdout + json.dumps(report))

    def test_mode_only_and_nonregular_replacements_use_tree_metadata(self):
        base = self.commit({POLICY: policy("entry"), "entry": "payload"})
        oid = self.git("rev-parse", base + ":entry")
        self.git("update-index", "--chmod=+x", "--", "entry")
        self.git("commit", "-qm", "executable mode")
        executable = self.git("rev-parse", "HEAD")
        self.git("update-index", "--cacheinfo", f"120000,{oid},entry")
        self.git("commit", "-qm", "symlink mode")
        link = self.git("rev-parse", "HEAD")
        for old, new, kind, left, right in (
            (base, executable, "mode_changed", "100644", "100755"),
            (executable, link, "type_changed", "100755", "120000"),
        ):
            with self.subTest(kind=kind):
                [row] = self.report(old, new)["findings"]
                self.assertEqual((row["change_type"], row["old_mode"], row["new_mode"],
                                  row["old_oid"], row["new_oid"]), (kind, left, right, oid, oid))

    def test_invalid_baseline_policy_requires_incomplete_even_if_candidate_fixes_it(self):
        fixed = self.commit({POLICY: policy("valid")})
        for invalid in ('{', '{"protected_paths":"a"}', '{"protected_paths":["../other"]}',
                        '{"protected_paths":[],"protected_paths":[]}', '{"protected_path":[]}'):
            with self.subTest(policy=invalid):
                bad = self.commit({POLICY: invalid})
                data = self.report(bad, fixed, expected=2)
                self.assertIn(POLICY, json.dumps(data))
        # A symlink policy in the baseline must never be dereferenced.
        oid = self.git("rev-parse", fixed + ":" + POLICY)
        self.git("update-index", "--cacheinfo", f"120000,{oid},{POLICY}")
        self.git("commit", "-qm", "policy type")
        self.assertIn(POLICY, json.dumps(self.report("HEAD", fixed, expected=2)))

    def test_ambiguous_or_absolute_caller_paths_are_errors(self):
        base = self.commit({"README": "example"})
        for path in ("", "../other", "a/./b", "/absolute", "C:/absolute", "a\\b", "a//b", "*.txt", "a?"):
            with self.subTest(path=path):
                data = self.report(base, base, "--protect", path, expected=2)
                self.assertIn("--protect", json.dumps(data))

    def test_literal_case_sensitive_file_matching(self):
        base = self.commit({"fixtures/[id].txt": "before", "fixtures/i.txt": "before"})
        head = self.commit({"fixtures/[id].txt": "after", "fixtures/i.txt": "after"})
        rows = self.report(base, head, "--protect", "Fixtures", "--protect", "fixtures/[id].txt")["findings"]
        self.assertEqual([r["path"] for r in rows], ["fixtures/[id].txt"])

    def test_protected_data_is_reported_without_reading_blob_contents(self):
        base = self.commit({POLICY: "\ufeff" + policy("data")})
        head = self.commit({"data/large.bin": "x" * (512 * 1024 + 1)})
        report = self.report(base, head)
        [row] = report["findings"]
        self.assertEqual((row["rule"], row["path"]), ("AP-P001", "data/large.bin"))
        self.assertEqual(report["incomplete"], [])

    def test_existing_policy_is_protected_without_protected_source_changes(self):
        base = self.commit({POLICY: policy("data.txt"), "data.txt": "unchanged"})
        for case, payload, kind in (
            ("modified policy", policy(), "modified"),
            ("malformed candidate", "{", "modified"),
            ("deleted policy", None, "deleted"),
        ):
            with self.subTest(case=case):
                head = self.commit({POLICY: payload})
                report = self.report(base, head)
                self.assertEqual(report["incomplete"], [])
                self.assertEqual(len(report["findings"]), 1)
                [row] = report["findings"]
                self.assertEqual((row["rule"], row["path"], row["change_type"]),
                                 ("AP-P001", POLICY, kind))
                self.assertEqual(row["old_oid"], self.git("rev-parse", base + ":" + POLICY))
                self.assertEqual(row["new_oid"], "0" * len(base) if payload is None
                                 else self.git("rev-parse", head + ":" + POLICY))
