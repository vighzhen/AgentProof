"""Collect syntactic evidence from Python test definitions without importing them."""
import ast
from collections import Counter
from copy import copy
from dataclasses import dataclass
from hashlib import sha256


FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
NEW_SCOPE = (*FUNCTIONS, ast.ClassDef, ast.Lambda)


@dataclass(frozen=True, slots=True)
class Test:
    line: int
    asserts: int
    skip: tuple[str, int] | None
    fingerprint: bytes


def bare_assertions(function):
    nodes = list(function.body)
    count = 0
    while nodes:
        node = nodes.pop()
        if isinstance(node, NEW_SCOPE):
            continue
        if isinstance(node, ast.Assert):
            count += 1
        nodes.extend(ast.iter_child_nodes(node))
    return count


def pytest_skip_valid(value):
    if not isinstance(value, ast.Call):
        return True
    # Invalid argument signatures raise instead of skipping the test.
    positional = (not value.keywords and len(value.args) <= 1
                  and not any(isinstance(arg, ast.Starred) for arg in value.args))
    named = (not value.args and len(value.keywords) == 1
             and value.keywords[0].arg == "reason")
    if not (positional or named):
        return False
    # A supplied reason must be proven to match pytest's string-or-None
    # contract; unknown values cannot establish an unconditional skip.
    reason = value.keywords[0].value if named else next(iter(value.args), None)
    if reason is not None and not (isinstance(reason, ast.Constant)
                                   and (reason.value is None or isinstance(reason.value, str))):
        return False
    return True


def skip_marker(decorator, frameworks=("pytest", "unittest")):
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    if not isinstance(target, ast.Attribute):
        return None
    owner = target.value
    if isinstance(owner, ast.Name) and owner.id == "unittest" and "unittest" in frameworks:
        if target.attr == "skip" and isinstance(decorator, ast.Call):
            positional = (len(decorator.args) == 1 and not decorator.keywords
                          and not isinstance(decorator.args[0], ast.Starred))
            named = (not decorator.args and len(decorator.keywords) == 1
                     and decorator.keywords[0].arg == "reason")
            if positional or named:
                return "unittest.skip", decorator.lineno
        if (target.attr in ("skipIf", "skipUnless") and isinstance(decorator, ast.Call)
                and len(decorator.args) == 2 and not decorator.keywords):
            condition, reason = decorator.args
            if (isinstance(condition, ast.Constant)
                    and condition.value is (target.attr == "skipIf")
                    and isinstance(reason, ast.Constant) and isinstance(reason.value, str)):
                return f"unittest.{target.attr}", decorator.lineno
    if (isinstance(owner, ast.Attribute) and owner.attr == "mark"
            and isinstance(owner.value, ast.Name) and owner.value.id == "pytest"
            and "pytest" in frameworks):
        if target.attr == "skip" and pytest_skip_valid(decorator):
            return "pytest.mark.skip", decorator.lineno
        if (target.attr == "skipif" and isinstance(decorator, ast.Call)
                and all(isinstance(arg, ast.Constant) and type(arg.value) is bool
                        for arg in decorator.args)
                and any(arg.value is True for arg in decorator.args)
                and len(decorator.keywords) == 1 and decorator.keywords[0].arg == "reason"
                and isinstance(decorator.keywords[0].value, ast.Constant)
                and isinstance(decorator.keywords[0].value.value, str)):
            return "pytest.mark.skipif", decorator.lineno
    return None


def describe(function, class_skip, frameworks):
    normalized = copy(function)
    normalized.name = ""
    # A leading docstring is descriptive metadata, not a test-body assertion.
    if ast.get_docstring(function, clean=False) is not None:
        normalized.body = function.body[1:]
    normalized.decorator_list = []
    direct_skip = None
    for decorator in function.decorator_list:
        marker = skip_marker(decorator, frameworks)
        if marker is None:
            normalized.decorator_list.append(decorator)
        elif direct_skip is None:
            direct_skip = marker
    # ast.dump omits source locations, so formatting and line shifts do not affect pairing.
    digest = sha256(ast.dump(normalized).encode("utf-8")).digest()
    return Test(function.lineno, bare_assertions(function), direct_skip or class_skip, digest)


def test_definitions(tree):
    for node in tree.body:
        if isinstance(node, FUNCTIONS) and node.name.startswith("test_"):
            yield node.name, node, None
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for method in node.body:
                if isinstance(method, FUNCTIONS) and method.name.startswith("test_"):
                    yield node.name + "." + method.name, method, node


def bindings_in(scope):
    """Count bindings within a module or class, leaving nested definition bodies alone."""
    counts = Counter()
    pending = list(scope.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (*FUNCTIONS, ast.ClassDef, ast.Lambda)):
            # Definition headers run in this scope; the nested body does not.
            if not isinstance(node, ast.Lambda):
                counts[node.name] += 1
                pending.extend(node.decorator_list)
            if isinstance(node, ast.ClassDef):
                pending.extend((*node.bases, *node.keywords))
            else:
                pending.extend(node.args.defaults)
                pending.extend(default for default in node.args.kw_defaults if default is not None)
            continue
        if isinstance(node, ast.AnnAssign) and node.value is None and isinstance(node.target, ast.Name):
            # A bare annotation does not replace a module or class binding.
            pending.append(node.annotation)
            continue
        if isinstance(node, ast.comprehension):
            # Iteration targets are local; an assignment expression elsewhere may
            # still bind in the enclosing scope.
            pending.extend((node.iter, *node.ifs))
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            counts[node.id] += 1
        elif isinstance(node, ast.alias):
            counts[node.asname or node.name.split(".")[0]] += 1
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            counts[node.name] += 1
        elif isinstance(node, ast.MatchMapping) and node.rest:
            counts[node.rest] += 1
        pending.extend(ast.iter_child_nodes(node))
    return counts


def module_skip_call(value):
    if not isinstance(value, ast.Call):
        return None
    return skip_marker(value)


def module_skip_marker(tree, bindings):
    # Only a single unconditional, explicit assignment is evidence.
    if bindings["pytestmark"] != 1 or bindings["pytest"] != 1:
        return None
    imported = False
    for node in tree.body:
        if isinstance(node, ast.Import):
            imported |= any(a.name == "pytest" and a.asname in (None, "pytest") for a in node.names)
        if not (imported and isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "pytestmark"):
            continue
        values = node.value.elts if isinstance(node.value, ast.List) else [node.value]
        marks = [module_skip_call(v) for v in values]
        if marks and all(mark is not None and mark[0].startswith("pytest.") for mark in marks):
            return marks[0]
    return None


def tests_in(source):
    tree = source if isinstance(source, ast.Module) else ast.parse(source)
    entries = {}
    module_bindings = bindings_in(tree)
    # A star import can add or replace names absent from the local AST.
    if "*" in module_bindings:
        return None
    definitions = {node.name for node in tree.body if isinstance(node, (*FUNCTIONS, ast.ClassDef))}
    # A test-shaped alias can still provide a collected test. Its removal or
    # replacement cannot be inferred from absence of a local definition.
    ambiguous = {
        name for name, count in module_bindings.items()
        if name.startswith(("Test", "test_")) and (count > 1 or name not in definitions)
    }
    imports = {
        alias.name: node.lineno for node in tree.body if isinstance(node, ast.Import)
        for alias in node.names if alias.name in ("pytest", "unittest")
        and alias.asname in (None, alias.name) and module_bindings[alias.name] == 1
    }

    def visible_frameworks(line, local=()):
        return {name for name, imported in imports.items() if imported < line and name not in local}

    unittest_bases = {
        alias.asname or alias.name: node.lineno
        for node in tree.body if isinstance(node, ast.ImportFrom)
        and node.module == "unittest" and node.level == 0
        for alias in node.names if alias.name in ("TestCase", "IsolatedAsyncioTestCase")
        and module_bindings[alias.asname or alias.name] == 1
    }

    module_mark = module_skip_marker(tree, module_bindings)
    class_marks = {None: module_mark}
    class_bindings = {None: ()}
    for owner in tree.body:
        if not isinstance(owner, ast.ClassDef) or not owner.name.startswith("Test"):
            continue
        frameworks = visible_frameworks(owner.lineno)
        # unittest's class decorators only set attributes on the class.
        # pytest does not honor those attributes on ordinary test classes.
        if not any(
            (isinstance(base, ast.Attribute) and base.attr in ("TestCase", "IsolatedAsyncioTestCase")
             and isinstance(base.value, ast.Name) and base.value.id == "unittest")
            or (isinstance(base, ast.Name) and unittest_bases.get(base.id, owner.lineno) < owner.lineno)
            for base in owner.bases
        ):
            frameworks.discard("unittest")
        marks = (skip_marker(decorator, frameworks) for decorator in owner.decorator_list)
        class_marks[owner] = next((mark for mark in marks if mark), module_mark)
        class_bindings[owner] = bindings_in(owner)
        methods = {node.name for node in owner.body if isinstance(node, FUNCTIONS)}
        ambiguous.update(
            f"{owner.name}.{name}" for name, count in class_bindings[owner].items()
            if name.startswith("test_") and (count > 1 or name not in methods)
        )
    for name, function, owner in test_definitions(tree):
        # Retain signatures of ambiguous definitions to suppress speculative move matching.
        frameworks = visible_frameworks(function.lineno, class_bindings[owner])
        entries.setdefault(name, []).append(describe(function, class_marks[owner], frameworks))
    return entries, ambiguous
