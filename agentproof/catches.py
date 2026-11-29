"""Advisory evidence of newly silent, broad except handlers in paired functions."""
import ast
from collections import Counter, defaultdict


FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
NAMED_CATCHES = {"Exception", "BaseException"}
# These common built-ins have a narrower catch range on every supported Python version.
NARROW_CATCHES = {"AssertionError", "AttributeError", "FileNotFoundError", "ImportError",
                  "IndexError", "KeyError", "LookupError", "OSError", "RuntimeError",
                  "TimeoutError", "TypeError", "ValueError"}
TRACKED_NAMES = NAMED_CATCHES | NARROW_CATCHES
DIRECT_STATEMENTS = (ast.Expr, ast.Return, ast.Assign, ast.AnnAssign, ast.AugAssign)


def unique_definitions(body):
    definitions = [node for node in body if isinstance(node, (*FUNCTIONS, ast.ClassDef))]
    counts = Counter(node.name for node in definitions)
    return [node for node in definitions if counts[node.name] == 1]


def scopes(tree):
    result = {}
    for definition in unique_definitions(tree.body):
        if isinstance(definition, FUNCTIONS):
            result[definition.name] = definition
        else:
            for method in unique_definitions(definition.body):
                if isinstance(method, FUNCTIONS):
                    result[definition.name + "." + method.name] = method
    return result


def bound_catch_names(tree):
    # A binding anywhere in the file is enough to make this spelling uncertain.
    bound = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, ast.alias):
            if node.name == "*":
                return TRACKED_NAMES
            bound.add(node.asname or node.name.split(".")[0])
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, (*FUNCTIONS, ast.ClassDef, ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
            bound.add(node.name)
        elif isinstance(node, ast.MatchMapping):
            bound.add(node.rest)
    return TRACKED_NAMES & bound


def returns_none(action):
    return isinstance(action, ast.Return) and (action.value is None or
            (isinstance(action.value, ast.Constant) and action.value.value is None))


def fallback(handler):
    if len(handler.body) != 1:
        return None
    action = handler.body[0]
    if isinstance(action, ast.Pass):
        return "pass"
    if returns_none(action):
        return "return_none"
    return None


def possibly_broad(target, shadowed):
    if isinstance(target, ast.Tuple):
        return any(possibly_broad(part, shadowed) for part in target.elts)
    # An unknown alias or expression could already catch Exception.
    return (not isinstance(target, ast.Name) or target.id not in NARROW_CATCHES
            or target.id in shadowed)


def already_silent(handler):
    # A pre-existing literal fallback already consumes the exception without a call.
    padding = handler.body
    last = padding[-1]
    if isinstance(last, ast.Return) and (last.value is None or isinstance(last.value, ast.Constant)):
        padding = padding[:-1]
    return all(isinstance(stmt, ast.Pass) or
               (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant))
               for stmt in padding)


def silence_count(blocks, shadowed):
    return sum(possibly_broad(handler.type, shadowed) and already_silent(handler)
               for block in blocks for handler in block.handlers)


def silent_handler(block, shadowed):
    if not block.handlers or any(possibly_broad(h.type, shadowed) for h in block.handlers[:-1]):
        return None
    handler = block.handlers[-1]
    if handler.type is None:
        name = "bare"
    elif isinstance(handler.type, ast.Name) and handler.type.id in NAMED_CATCHES - shadowed:
        name = handler.type.id
    elif isinstance(handler.type, ast.Tuple):
        names = [part.id for part in handler.type.elts if isinstance(part, ast.Name)]
        if len(names) != len(handler.type.elts) or set(names) - (TRACKED_NAMES - shadowed):
            return None
        name = next((broad for broad in ("BaseException", "Exception") if broad in names), None)
        if name is None:
            return None
    else:
        return None
    action = fallback(handler)
    return (handler.lineno, name, action) if action else None


def grouped_tries(function):
    groups = defaultdict(list)
    for statement in function.body:
        if isinstance(statement, ast.Try):
            key = tuple(ast.dump(node) for node in statement.body)
            groups[key].append(statement)
    return groups


def wrapped_statement(old, new, new_groups):
    # Require exactly one direct replacement and unchanged siblings in the same order.
    if len(old.body) != len(new.body):
        return None
    old_shapes = [ast.dump(node) for node in old.body]
    new_shapes = [ast.dump(node) for node in new.body]
    changes = [i for i, shape in enumerate(old_shapes) if shape != new_shapes[i]]
    if len(changes) != 1:
        return None
    i = changes[0]
    original, wrapper = old.body[i], new.body[i]
    if not isinstance(original, DIRECT_STATEMENTS) or not isinstance(wrapper, ast.Try):
        return None
    shape = old_shapes[i]
    if (len(wrapper.body) != 1 or ast.dump(wrapper.body[0]) != shape
            or old_shapes.count(shape) != 1 or len(new_groups[(shape,)]) != 1
            or wrapper.finalbody or wrapper.orelse or len(wrapper.handlers) != 1):
        return None
    return original, wrapper


def new_handlers(old, new, shadowed):
    after = grouped_tries(new)
    if not after:
        return
    before = grouped_tries(old)
    # A disappearing silent handler could explain a new one elsewhere in the scope.
    for key, blocks in before.items():
        if silence_count(blocks, shadowed) > silence_count(after.get(key, []), shadowed):
            return
    for key in before.keys() & after.keys():
        if len(before[key]) == len(after[key]) == 1:
            prior, candidate = before[key][0], after[key][0]
            if (not prior.finalbody and not candidate.finalbody and not prior.orelse
                    and not candidate.orelse and not silence_count([prior], shadowed)):
                yield prior, candidate
    wrapper = wrapped_statement(old, new, after)
    if wrapper:
        yield wrapper


def compare_catches(path, old_ast, new_ast):
    before, after = scopes(old_ast), scopes(new_ast)
    shadowed = bound_catch_names(old_ast) | bound_catch_names(new_ast)
    findings = []
    for scope in before.keys() & after.keys():
        old, new = before[scope], after[scope]
        if type(old) is not type(new) or ast.dump(old.args) != ast.dump(new.args):
            continue
        for prior, candidate in new_handlers(old, new, shadowed):
            mark = silent_handler(candidate, shadowed)
            if mark is None:
                continue
            head_line, name, fallback = mark
            findings.append({"rule": "AP-C001", "level": "advisory", "path": path,
                             "scope": scope, "base_line": prior.lineno, "head_line": head_line,
                             "catch": name, "fallback": fallback})
    return sorted(findings, key=lambda item: item["head_line"])
