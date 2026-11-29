"""Read committed trees and ordinary blobs using only local Git plumbing."""

from dataclasses import dataclass
import os
import re
import subprocess


class ScanError(Exception):
    """The comparison could not be completed."""


MAX_BLOB = 512 * 1024
OID = rb"(?:[0-9a-f]{40}|[0-9a-f]{64})"
RAW_CHANGE = re.compile(rb":([0-7]{6}) ([0-7]{6}) (" + OID + rb") (" + OID + rb") [ADMT]")


@dataclass(frozen=True)
class Change:
    path: str
    old_mode: str
    new_mode: str
    old_oid: str
    new_oid: str

    @property
    def nonregular_sides(self):
        # A missing endpoint is valid for additions and deletions.
        modes = ("000000", "100644", "100755")
        return tuple(side for side, mode in (("base", self.old_mode), ("head", self.new_mode))
                     if mode not in modes)


def _git(repo, *args):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0",
               GIT_TERMINAL_PROMPT="0")
    try:
        result = subprocess.run(
            ["git", "--no-pager", "--no-replace-objects", "--literal-pathspecs",
             "-C", repo, *args],
            env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=12,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ScanError("Git unavailable or timed out") from exc
    if result.returncode:
        raise ScanError(f"Git {args[0]} failed (exit {result.returncode})")
    return result.stdout


def resolve(repo, ref):
    oid = _git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").strip()
    if not re.fullmatch(OID, oid):
        raise ScanError("Git did not resolve exactly one commit")
    return oid.decode("ascii")


def changes(repo, base, head):
    raw = _git(repo, "diff-tree", "-r", "--no-commit-id", "--raw", "-z", "--no-abbrev",
               "--no-renames", "--no-ext-diff", "--no-textconv", "--no-relative",
               "--ignore-submodules=none", base, head, "--")
    fields = raw.split(b"\0")
    if fields.pop() or len(fields) % 2:
        raise ScanError("incomplete Git change list")
    for index in range(0, len(fields), 2):
        header = RAW_CHANGE.fullmatch(fields[index])
        path = fields[index + 1]
        if not header or not path:
            raise ScanError("invalid Git change record")
        old_mode, new_mode, old_oid, new_oid = (v.decode("ascii") for v in header.groups())
        # Git stores raw path bytes. Keep unusual names representable in JSON even on Windows.
        yield Change(path.decode("utf-8", "surrogateescape"), old_mode, new_mode, old_oid, new_oid)


def read_blob(repo, oid):
    size = int(_git(repo, "cat-file", "-s", oid))
    if size > MAX_BLOB:
        raise ScanError("file exceeds size limit")
    return _git(repo, "cat-file", "blob", oid)


def read_root_file(repo, revision, path):
    """Read one literal root entry, returning None only when it is absent."""
    entry = _git(repo, "ls-tree", "--full-tree", "-z", revision, "--", path)
    if not entry:
        return None
    header, _, name = entry.partition(b"\t")
    match = re.fullmatch(rb"(?:100644|100755) blob (" + OID + rb")", header)
    if not match or name != path.encode("utf-8") + b"\0":
        raise ScanError("expected a regular file in the commit root")
    return read_blob(repo, match[1].decode("ascii"))
