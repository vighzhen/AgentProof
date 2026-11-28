"""Compare the explicit [report] fail_under setting in a root .coveragerc."""
import configparser
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re


OPTION = re.compile(r"([^:=]+)[:=]")
SECTION = re.compile(r"\[([^\[\]]+)\]\s*(?:[#;].*)?")
NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


class InvalidConfig(ValueError):
    def __init__(self, reason, line=None):
        super().__init__(reason)
        self.line = line


@dataclass(frozen=True)
class Threshold:
    literal: str
    value: Decimal
    line: int


def option_lines(text, parser):
    # ConfigParser validates the INI and exposes values, but not their source lines.
    locations = {}
    section = None
    option_indent = None
    for number, raw in enumerate(text.split("\n"), 1):
        stripped = raw.strip()
        if not stripped or stripped.startswith(("#", ";")):
            continue
        indent = len(raw) - len(raw.lstrip())
        option = OPTION.match(stripped)
        is_target = (section in ("report", "DEFAULT") and option is not None
                     and parser.optionxform(option[1].rstrip()) == "fail_under")
        if option_indent is not None and indent > option_indent:
            if is_target:
                raise InvalidConfig("threshold assignment inside a continuation", number)
            continue
        header = parser.SECTCRE.match(stripped)
        if header:
            section = header["header"]
            form = SECTION.fullmatch(stripped)
            if form is None or form[1] != section:
                raise InvalidConfig("ambiguous INI section header", number)
            if section.strip() == "report" and section != "report":
                raise InvalidConfig("ambiguous report section name", number)
            option_indent = None
        else:
            option_indent = indent
            if is_target:
                locations[section] = number
    for target_section in ("report", "DEFAULT"):
        if parser.has_option(target_section, "fail_under") != (target_section in locations):
            raise InvalidConfig("could not locate parsed threshold", locations.get(target_section))
    return locations


def threshold(source):
    if source is None:
        return None
    try:
        text = source.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError as exc:
        prefix = exc.object[:exc.start].replace(b"\r\n", b"\n")
        line = 1 + prefix.count(b"\n") + prefix.count(b"\r")
        raise InvalidConfig("expected UTF-8 INI", line) from exc
    if "\0" in text:
        raise InvalidConfig("invalid NUL in INI", text.count("\n", 0, text.index("\0")) + 1)

    # Treat [DEFAULT] as an ordinary section so its keys cannot silently become report keys.
    parser = configparser.RawConfigParser(default_section="\0")
    try:
        parser.read_string(text)
    except configparser.Error as exc:
        line = getattr(exc, "lineno", None)
        if line is None and getattr(exc, "errors", None):
            line = exc.errors[0][0]
        raise InvalidConfig("invalid or duplicate INI entry", line) from exc

    lines = option_lines(text, parser)
    if "report" not in lines:
        if "DEFAULT" in lines and parser.has_section("report"):
            raise InvalidConfig("inherited threshold is not an explicit report value", lines["DEFAULT"])
        return None
    line = lines["report"]
    literal = parser.get("report", "fail_under")
    if "\n" in literal or not NUMBER.fullmatch(literal):
        raise InvalidConfig("expected a single literal numeric threshold", line)
    try:
        value = Decimal(literal)
    except InvalidOperation as exc:
        raise InvalidConfig("invalid decimal threshold", line) from exc
    if not 0 <= value <= 100:
        raise InvalidConfig("threshold outside 0 to 100", line)
    return Threshold(literal, value, line)


def compare_coverage(path: str, old: bytes | None, new: bytes | None) -> tuple[list[dict], list[dict]]:
    snapshots = []
    incomplete = []
    for side, source in (("base", old), ("head", new)):
        try:
            snapshots.append(threshold(source))
        except InvalidConfig as exc:
            issue = {"path": path, "side": side, "reason": str(exc)}
            if exc.line is not None:
                issue["line"] = exc.line
            incomplete.append(issue)
    if incomplete:
        return [], incomplete
    before, after = snapshots
    if before is None or (after is not None and after.value >= before.value):
        return [], []
    return [{
        "rule": "AP-P002", "level": "advisory", "path": path, "key": "report.fail_under",
        "change_type": "removed" if after is None else "lowered",
        "before": before.literal, "after": after.literal if after else None,
        "base_line": before.line, "head_line": after.line if after else None,
    }], []
