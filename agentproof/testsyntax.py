"""Collect syntactic evidence from Python test definitions without importing them."""
import ast
from collections import Counter
from copy import copy
from dataclasses import dataclass, replace
from hashlib import sha256


FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
NEW_SCOPE = (*FUNCTIONS, ast.ClassDef, ast.Lambda)


@dataclass(frozen=True, slots=True)
class Test:
    line: int
    asserts: int
    skip: tuple[str, int] | None
    fingerprint: bytes
    body_key: bytes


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
                and not decorator.args and len(decorator.keywords) == 2):
            named_args = {kw.arg: kw.value for kw in decorator.keywords}
            condition = named_args.get("condition")
            reason = named_args.get("reason")
            if (isinstance(condition, ast.Constant) and condition.value is True
                    and isinstance(reason, ast.Constant) and isinstance(reason.value, str)):
                return "pytest.mark.skipif", decorator.lineno
        if (target.attr == "skipif" and isinstance(decorator, ast.Call)
                and all(isinstance(arg, ast.Constant) and type(arg.value) is bool
                        for arg in decorator.args)
                and any(arg.value is True for arg in decorator.args)
                and len(decorator.keywords) == 1 and decorator.keywords[0].arg == "reason"
                and isinstance(decorator.keywords[0].value, ast.Constant)
                and isinstance(decorator.keywords[0].value.value, str)):
            return "pytest.mark.skipif", decorator.lineno
    return None


def describe(function, class_skip, frameworks, *, pytest_collected=True):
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
        elif direct_skip is None and (pytest_collected or not marker[0].startswith("pytest.")):
            direct_skip = marker
    # ast.dump omits source locations, so formatting and line shifts do not affect pairing.
    digest = sha256(ast.dump(normalized).encode("utf-8")).digest()
    # A second, weaker key is only a review hint, never a replacement for pairing.
    if normalized.decorator_list:
        normalized.decorator_list = []
        body_key = sha256(ast.dump(normalized).encode("utf-8")).digest()
    else:
        body_key = digest
    return Test(function.lineno, bare_assertions(function), direct_skip or class_skip,
                digest, body_key)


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


def assigned_pytestmark(node):
    if not (isinstance(node, ast.Assign) and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "pytestmark"):
        return None
    values = node.value.elts if isinstance(node.value, ast.List) else [node.value]
    first_skip = None
    for value in values:
        mark = skip_marker(value, ("pytest",))
        if mark is not None:
            first_skip = first_skip or mark
            continue
        # Ignore a recognized xfail beside a skip, without evaluating
        # arbitrary expressions in a marker list.
        expression = value
        if isinstance(value, ast.Call):
            if len(value.args) > 1 or any(
                    not isinstance(arg, ast.Constant) or type(arg.value) not in (bool, str, type(None))
                    for arg in value.args):
                return None
            allowed = {"reason": str, "run": bool, "strict": bool, "raises": type(None)}
            names = [kw.arg for kw in value.keywords]
            if len(set(names)) != len(names) or any(
                    kw.arg not in allowed or not isinstance(kw.value, ast.Constant)
                    or type(kw.value.value) is not allowed[kw.arg] for kw in value.keywords):
                return None
            expression = value.func
        if not (isinstance(expression, ast.Attribute)
                and isinstance(expression.value, ast.Attribute)
                and isinstance(expression.value.value, ast.Name)
                and (expression.value.value.id, expression.value.attr, expression.attr)
                == ("pytest", "mark", "xfail")):
            return None
    return first_skip


def class_local_skip_marker(owner, bindings, frameworks):
    if "pytest" not in frameworks or bindings["pytest"] or bindings["pytestmark"] != 1:
        return None
    return next((mark for node in owner.body if (mark := assigned_pytestmark(node))), None)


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
        return assigned_pytestmark(node)
    return None


def has_literal_falsy_test_assignment(scope, bindings):
    """Recognize one direct assignment without another local binding."""
    return bindings["__test__"] == 1 and any(
        isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
        and isinstance(stmt.targets[0], ast.Name) and stmt.targets[0].id == "__test__"
        and isinstance(stmt.value, ast.Constant) and not stmt.value.value
        for stmt in scope.body
    )


def has_literal_disabled_collection(owner, bindings, referenced_names):
    """Recognize only plain classes with an unchanged local falsy flag."""
    return (not (owner.bases or owner.keywords or owner.decorator_list
                 or owner.name in referenced_names)
            and has_literal_falsy_test_assignment(owner, bindings))



def has_explicit_constructor(owner, bindings, referenced_names, reflective_access):
    """Default pytest collection omits plain classes with custom constructors."""
    if (reflective_access or owner.bases or owner.keywords or owner.decorator_list
            or owner.name in referenced_names):
        return False
    # Limit the observation to unconditional, unambiguous ordinary methods.
    # Decorators or explicit rebinding can restore the default constructor.
    return any(
        isinstance(node, ast.FunctionDef) and node.name in ("__init__", "__new__")
        and not node.decorator_list and bindings[node.name] == 1
        for node in owner.body
    )

def module_disables_pytest_collection(tree, bindings):
    if not has_literal_falsy_test_assignment(tree, bindings):
        return False
    # Visible reflection or mutation makes the literal ambiguous. This is
    # syntactic evidence only; it does not resolve external runtime mutations.
    reflective = {"globals", "locals", "vars", "exec", "eval", "__dict__", "modules"}
    return not any(
        (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
         and node.id in reflective)
        or (isinstance(node, ast.Attribute)
            and (node.attr in reflective
                 or (node.attr == "__test__" and isinstance(node.ctx, (ast.Store, ast.Del)))))
        or (isinstance(node, ast.alias) and node.name in reflective)
        or (isinstance(node, ast.Global) and "__test__" in node.names)
        for node in ast.walk(tree)
    )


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

    # A later rebinding does not undo a previous module attribute write.
    imported_modules = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                if alias.name == "unittest":
                    imported_modules.setdefault(alias.asname or alias.name, stmt.lineno)
    unittest_modules = {name: line for name, line in imported_modules.items()
                        if module_bindings[name] == 1}

    # All aliases refer to the same module. Preserve bases already captured
    # before a visible write, but do not infer identity after reassignment.
    case_names = ("TestCase", "IsolatedAsyncioTestCase")
    changed_at = {}
    for target in ast.walk(tree):
        if (isinstance(target, ast.Attribute) and target.attr in case_names
                and isinstance(target.ctx, (ast.Store, ast.Del))
                and isinstance(target.value, ast.Name)
                and target.value.id in imported_modules
                and imported_modules[target.value.id] <= target.lineno):
            changed_at[target.attr] = min(target.lineno, changed_at.get(target.attr, target.lineno))

    def unchanged(name, line):
        return name in case_names and (name not in changed_at or line < changed_at[name])

    unittest_bases = {
        alias.asname or alias.name: node.lineno
        for node in tree.body if isinstance(node, ast.ImportFrom)
        and node.module == "unittest" and node.level == 0
        for alias in node.names if unchanged(alias.name, node.lineno)
        and module_bindings[alias.asname or alias.name] == 1
    }

    def direct_case(expr, line):
        return (isinstance(expr, ast.Attribute)
                and unchanged(expr.attr, line)
                and isinstance(expr.value, ast.Name)
                and unittest_modules.get(expr.value.id, line) < line)

    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and module_bindings[node.targets[0].id] == 1
                and direct_case(node.value, node.lineno)):
            unittest_bases[node.targets[0].id] = node.lineno

    # An explicit module opt-out only removes pytest evidence; unittest
    # loaders do not honor this flag. Preserve fingerprints across the toggle.
    pytest_collected = not module_disables_pytest_collection(tree, module_bindings)
    module_mark = module_skip_marker(tree, module_bindings) if pytest_collected else None
    referenced_names = {node.id for node in ast.walk(tree)
                        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
    reflective = {"globals", "locals", "vars", "exec", "eval", "__dict__", "modules",
                  "setattr", "delattr"}
    reflective_access = bool(reflective & referenced_names) or any(
        (isinstance(node, ast.Attribute) and node.attr in reflective)
        or (isinstance(node, ast.alias) and node.name in reflective)
        for node in ast.walk(tree)
    )
    disabled = set()
    class_marks = {None: module_mark}
    class_bindings = {None: ()}
    for owner in tree.body:
        if not isinstance(owner, ast.ClassDef) or not owner.name.startswith("Test"):
            continue
        frameworks = visible_frameworks(owner.lineno)
        # unittest's class decorators only set attributes on the class.
        # pytest does not honor those attributes on ordinary test classes.
        if not any(
            direct_case(base, owner.lineno)
            or (isinstance(base, ast.Name) and unittest_bases.get(base.id, owner.lineno) < owner.lineno)
            for base in owner.bases
        ):
            frameworks.discard("unittest")
        if not pytest_collected:
            frameworks.discard("pytest")
        marks = (skip_marker(decorator, frameworks) for decorator in owner.decorator_list)
        decorated = next((mark for mark in marks if mark), None)
        class_bindings[owner] = bindings_in(owner)
        local = class_local_skip_marker(owner, class_bindings[owner], frameworks)
        class_marks[owner] = decorated or local or module_mark
        if (has_literal_disabled_collection(owner, class_bindings[owner], referenced_names)
                or (module_bindings[owner.name] == 1 and has_explicit_constructor(
                    owner, class_bindings[owner], referenced_names, reflective_access))):
            disabled.add(owner)
        methods = {node.name for node in owner.body if isinstance(node, FUNCTIONS)}
        ambiguous.update(
            f"{owner.name}.{name}" for name, count in class_bindings[owner].items()
            if name.startswith("test_") and (count > 1 or name not in methods)
        )
    for name, function, owner in test_definitions(tree):
        # Retain signatures of ambiguous definitions to suppress speculative move matching.
        frameworks = visible_frameworks(function.lineno, class_bindings[owner])
        test = describe(function, class_marks[owner], frameworks, pytest_collected=pytest_collected)
        # This is a skip-evidence correction only. Retain the implementation
        # for syntactic matching; class-wide ambiguity can mask unrelated moves.
        if owner in disabled:
            test = replace(test, skip=None)
        entries.setdefault(name, []).append(test)
    return entries, ambiguous
