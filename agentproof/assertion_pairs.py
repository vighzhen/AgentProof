"""Compare two narrowly defined identity checks without evaluating either operand."""
import ast
from collections import Counter
from copy import copy
from dataclasses import dataclass

from .testsyntax import test_definitions


@dataclass(frozen=True)
class IdentityCheck:
    parameter: str
    kind: str
    line: int
    function_header: str
    class_header: str | None


def header(node):
    """Compare the signature, annotations and definition kind independently of line shifts."""
    definition = copy(node)
    definition.body = []
    return ast.dump(definition)


def identity_check(function, owner):
    if function.decorator_list or (owner is not None and owner.decorator_list):
        return None
    if function.args.vararg or function.args.kwarg:
        return None
    body = function.body
    if len(body) == 2 and ast.get_docstring(function, clean=False) is not None:
        body = body[1:]
    if len(body) != 1:
        return None
    assertion = body[0]
    if not isinstance(assertion, ast.Assert) or assertion.msg is not None:
        return None
    expression = assertion.test
    if not isinstance(expression, ast.Compare) or len(expression.ops) != 1:
        return None
    left, right = expression.left, expression.comparators[0]
    if isinstance(left, ast.Constant) and isinstance(right, ast.Name):
        left, right = right, left
    if not isinstance(left, ast.Name) or not isinstance(right, ast.Constant):
        return None
    args = function.args
    if not any(arg.arg == left.id for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)):
        return None

    operator = expression.ops[0]
    if isinstance(operator, ast.Is) and right.value is True:
        kind = "is_true"
    elif isinstance(operator, ast.Is) and right.value is False:
        kind = "is_false"
    elif isinstance(operator, ast.IsNot) and right.value is None:
        kind = "is_not_none"
    elif isinstance(operator, ast.IsNot) and right.value is True:
        kind = "is_not_true"
    elif isinstance(operator, ast.IsNot) and right.value is False:
        kind = "is_not_false"
    else:
        return None
    return IdentityCheck(left.id, kind, assertion.lineno, header(function),
                         header(owner) if owner is not None else None)


def bindings_in(scope):
    """Count bindings within a module or class, leaving nested definition bodies alone."""
    counts = Counter()
    pending = list(scope.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            counts[node.name] += 1
            continue
        if isinstance(node, ast.Lambda):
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


def checks_in(tree):
    module_bindings = bindings_in(tree)
    if "*" in module_bindings:
        return {}
    checks = {}
    class_bindings = {}
    for name, function, owner in test_definitions(tree):
        bindings = module_bindings
        if owner is not None:
            if module_bindings[owner.name] != 1:
                continue
            if owner not in class_bindings:
                class_bindings[owner] = bindings_in(owner)
            bindings = class_bindings[owner]
        if bindings[function.name] != 1 or "*" in bindings:
            continue
        check = identity_check(function, owner)
        if check is not None:
            checks[name] = check
    return checks


def compare_assertions(path, old_ast, new_ast):
    before, after = checks_in(old_ast), checks_in(new_ast)
    findings = []
    for name in sorted(before.keys() & after.keys()):
        old, new = before[name], after[name]
        wider_checks = {
            "is_true": ("is_not_none", "is_not_false"),
            "is_false": ("is_not_none", "is_not_true"),
        }
        if new.kind not in wider_checks.get(old.kind, ()):
            continue
        if (old.parameter != new.parameter or old.function_header != new.function_header
                or old.class_header != new.class_header):
            continue
        findings.append({
            "rule": "AP-T004", "level": "advisory", "path": path, "test": name,
            "base_line": old.line, "head_line": new.line,
            "old_check": old.kind, "new_check": new.kind,
        })
    return findings
