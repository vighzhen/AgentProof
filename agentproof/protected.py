"""Report Git metadata changes under paths selected by a trusted baseline or caller."""
import json
from pathlib import PureWindowsPath

from .gitio import ScanError, read_root_file


POLICY_FILE = ".agentproof.json"


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate policy field")
        result[key] = value
    return result


def validated(paths, source):
    for index, path in enumerate(paths, start=1):
        if isinstance(path, str):
            path = path.removesuffix("/")
            if (path.strip() and not PureWindowsPath(path).drive
                    and not any(c in path for c in "\\\0*?")
                    and all(part not in ("", ".", "..") for part in path.split("/"))):
                yield path
                continue
        raise ScanError(f"{source} entry {index} requires a literal repository-relative path")


def protected_paths(repo, base, extra_paths=()):
    paths = set(validated(extra_paths, "--protect"))
    source = "base " + POLICY_FILE
    try:
        raw = read_root_file(repo, base, POLICY_FILE)
    except ScanError as exc:
        raise ScanError(f"{source}: {exc}") from exc
    if raw is not None:
        try:
            config = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_keys)
        except (ValueError, RecursionError) as exc:
            raise ScanError(f"{source}: invalid UTF-8 JSON or duplicate field") from exc
        if (not isinstance(config, dict) or config.keys() != {"protected_paths"}
                or not isinstance(config["protected_paths"], list)):
            raise ScanError(f"{source}: expected an object with one protected_paths array")
        paths.update(validated(config["protected_paths"], source))
        paths.add(POLICY_FILE)
    return frozenset(paths)


def protected_finding(change, paths):
    if not paths:
        return None
    ancestor = change.path
    while ancestor not in paths:
        ancestor = ancestor.rpartition("/")[0]
        if not ancestor:
            return None
    if change.old_mode == "000000":
        kind = "added"
    elif change.new_mode == "000000":
        kind = "deleted"
    elif change.old_mode[:3] != change.new_mode[:3]:
        kind = "type_changed"
    elif change.old_oid == change.new_oid:
        kind = "mode_changed"
    else:
        kind = "modified"
    return {
        "rule": "AP-P001", "level": "advisory", "path": change.path, "change_type": kind,
        "old_oid": change.old_oid, "new_oid": change.new_oid,
        "old_mode": change.old_mode, "new_mode": change.new_mode,
    }
