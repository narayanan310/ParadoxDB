"""Small typed expression language shared by evaluation and SMT compilation."""

from dataclasses import dataclass
from itertools import product
from math import prod
from time import monotonic, perf_counter_ns


class Invalid(ValueError):
    """A malformed or unsupported input."""


class Limit(RuntimeError):
    """A reasoning resource limit."""


MAX_EXPRESSION_DEPTH = 64
MAX_INTERNAL_DEPTH = 256
MAX_INPUT_NODES = 2048

OPS = {
    "+": (int, 2, int), "-": (int, 2, int), "*": (int, 2, int),
    "floor_div": (int, 2, int), "ceil_div": (int, 2, int),
    ">=": (int, 2, bool), ">": (int, 2, bool),
    "<=": (int, 2, bool), "<": (int, 2, bool),
    "and": (bool, 2, bool), "or": (bool, 2, bool), "not": (bool, 1, bool),
}


def _check_depth(expr, max_depth=MAX_EXPRESSION_DEPTH, max_nodes=MAX_INPUT_NODES):
    stack = [(expr, 0)]
    nodes = 0
    while stack:
        current, depth = stack.pop()
        nodes += 1
        if max_nodes is not None and nodes > max_nodes:
            raise Invalid(f"Expression size exceeds limit ({max_nodes} nodes)")
        if depth > max_depth:
            raise Invalid(f"Expression nesting exceeds limit ({max_depth})")
        if isinstance(current, list):
            for arg in current[1:]:
                stack.append((arg, depth + 1))


def kind(expr, names, max_depth=MAX_INTERNAL_DEPTH):
    """Iterative type checker supporting deep compiled ASTs without Python recursion limits."""
    _check_depth(expr, max_depth=max_depth, max_nodes=None)
    work = [(expr, False)]
    results = []
    while work:
        node, expanded = work.pop()
        if not expanded:
            if type(node) in (bool, int):
                results.append(type(node))
                continue
            if isinstance(node, str):
                if node not in names:
                    raise Invalid(f"Unknown variable: {node}")
                results.append(names[node])
                continue
            if not isinstance(node, list) or not node or not isinstance(node[0], str):
                raise Invalid("Expected a literal, variable, or expression array")
            work.append((node, True))
            for arg in reversed(node[1:]):
                work.append((arg, False))
        else:
            op, *args = node
            arity = len(args)
            types = results[len(results) - arity:] if arity else []
            if arity:
                del results[len(results) - arity:]
            if op == "if" and len(types) == 3 and types[0] is bool and types[1] is types[2]:
                results.append(types[1])
            elif op in ("==", "!=") and len(types) == 2 and types[0] is types[1]:
                results.append(bool)
            elif op in OPS:
                operand, count, result = OPS[op]
                if types == [operand] * count:
                    if op in ("floor_div", "ceil_div") and (type(args[1]) is not int or args[1] <= 0):
                        raise Invalid("Division requires a positive integer literal divisor")
                    if op == "*" and all(type(arg) is not int for arg in args):
                        raise Invalid("Multiplication requires an integer literal operand")
                    results.append(result)
                else:
                    raise Invalid(f"Invalid operator or operand types: {op}")
            else:
                raise Invalid(f"Invalid operator or operand types: {op}")
    return results[0]


def refs(expr):
    stack = [expr]
    found = set()
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            found.add(current)
        elif isinstance(current, list):
            stack.extend(current[1:])
    return found


def bind(expr, mapping, max_depth=MAX_INTERNAL_DEPTH):
    """Iterative symbol substitution bounded by max_depth."""
    _check_depth(expr, max_depth=max_depth, max_nodes=None)
    work = [(expr, False, 0)]
    results = []
    while work:
        node, expanded, depth = work.pop()
        if depth > max_depth:
            raise Invalid(f"Expression nesting exceeds limit ({max_depth})")
        if not expanded:
            if isinstance(node, str):
                results.append(mapping.get(node, node))
            elif isinstance(node, list):
                work.append((node, True, depth))
                for arg in reversed(node[1:]):
                    work.append((arg, False, depth + 1))
            else:
                results.append(node)
        else:
            arity = len(node) - 1
            items = results[len(results) - arity:] if arity else []
            if arity:
                del results[len(results) - arity:]
            results.append([node[0], *items])
    return results[0]


def evaluate(expr, env, z3=None, context=None):
    """Iterative evaluator for Python and Z3 expressions."""
    work = [(expr, False)]
    results = []
    while work:
        node, expanded = work.pop()
        if not expanded:
            if isinstance(node, str):
                results.append(env[node])
            elif not isinstance(node, list):
                if z3:
                    results.append(z3.BoolVal(node, ctx=context) if type(node) is bool else z3.IntVal(node, ctx=context))
                else:
                    results.append(node)
            else:
                work.append((node, True))
                for arg in reversed(node[1:]):
                    work.append((arg, False))
        else:
            op = node[0]
            arity = len(node) - 1
            values = results[len(results) - arity:]
            del results[len(results) - arity:]
            a = values[0]
            if op == "not":
                results.append(z3.Not(a) if z3 else not a)
            elif op == "if":
                results.append(z3.If(*values) if z3 else (values[1] if a else values[2]))
            else:
                b = values[1]
                if op == "and":
                    results.append(z3.And(a, b) if z3 else (a and b))
                elif op == "or":
                    results.append(z3.Or(a, b) if z3 else (a or b))
                elif op == "floor_div":
                    results.append(a / b if z3 and z3.is_expr(a) else a // b)
                elif op == "ceil_div":
                    results.append(-((-a) / b) if z3 and z3.is_expr(a) else -((-a) // b))
                elif op == "+":
                    results.append(a + b)
                elif op == "-":
                    results.append(a - b)
                elif op == "*":
                    results.append(a * b)
                elif op == "==":
                    results.append(a == b)
                elif op == "!=":
                    results.append(a != b)
                elif op == ">=":
                    results.append(a >= b)
                elif op == ">":
                    results.append(a > b)
                elif op == "<=":
                    results.append(a <= b)
                elif op == "<":
                    results.append(a < b)
                else:
                    raise Invalid(f"Invalid operator: {op}")
    return results[0]


@dataclass
class Model:
    domains: dict
    constraints: list
    state: dict
    aliases: dict

    def expression(self, expr, expected=bool):
        # Bound raw user-input depth and size separately from expanded compiled ASTs.
        _check_depth(expr, max_depth=MAX_EXPRESSION_DEPTH, max_nodes=MAX_INPUT_NODES)
        overlap = self.aliases.keys() & self.state.keys()
        if overlap:
            raise Invalid(f"Model name collision between variables and entity fields: {sorted(overlap)}")
        names = self.aliases | self.state
        expanded = bind(expr, names, max_depth=MAX_INTERNAL_DEPTH)
        if kind(expanded, dict.fromkeys(self.domains, int), max_depth=MAX_INTERNAL_DEPTH) is not expected:
            raise Invalid(f"Expression must return {expected.__name__}")
        return expanded

    def worlds(self, limit=4096, timeout_ms=None):
        if prod(map(len, self.domains.values())) > limit:
            raise Limit(f"Finite assignment limit ({limit}) exceeded")
        deadline = monotonic() + timeout_ms / 1000 if timeout_ms is not None else None
        for values in product(*self.domains.values()):
            if deadline is not None and monotonic() >= deadline:
                raise Limit("Finite solver timeout")
            world = dict(zip(self.domains, values))
            if all(evaluate(expr, world) for expr in self.constraints):
                yield world

    def witness(self, world):
        return {"variables": world, "state": {
            name: evaluate(expr, world) for name, expr in self.state.items()
        }}


def get_z3():
    try:
        import z3
    except ImportError:
        return None
    return z3


class Solver:
    def __init__(self, mode="auto", timeout_ms=2000, finite_limit=4096):
        self.z3 = None if mode == "finite" else get_z3()
        if mode == "z3" and self.z3 is None:
            raise RuntimeError("Install z3-solver or explicitly use the finite engine")
        self.name = "z3" if self.z3 else "finite"
        self.timeout = timeout_ms
        self.finite_limit = finite_limit
        self.calls = 0

    def terms(self, model, prefix, context):
        return {name: self.z3.Int(prefix + str(i), ctx=context)
                for i, name in enumerate(model.domains)}

    def constrain(self, solver, model, terms):
        z3 = self.z3
        for name, domain in model.domains.items():
            solver.add(z3.Or(*(terms[name] == value for value in domain)))
        solver.add(*(evaluate(expr, terms, z3, solver.ctx) for expr in model.constraints))

    def checked(self, solver, deadline=None):
        remaining = self.timeout if deadline is None else int((deadline - monotonic()) * 1000)
        if remaining <= 0:
            raise Limit("Solver timeout")
        solver.set(timeout=remaining)
        self.calls += 1
        result = solver.check()
        if result == self.z3.unknown:
            raise Limit(solver.reason_unknown())
        return result == self.z3.sat

    def assignment(self, assignment, terms):
        return {name: assignment.eval(term, model_completion=True).as_long()
                for name, term in terms.items()}

    def certify(self, model, expression):
        started = perf_counter_ns()
        original_calls = self.calls
        witnesses = {}
        reason = None
        try:
            if self.z3:
                deadline = monotonic() + self.timeout / 1000
                z3 = self.z3
                context = z3.Context()
                solver = z3.Solver(ctx=context)
                terms = self.terms(model, "w", context)
                self.constrain(solver, model, terms)
                if self.checked(solver, deadline):
                    decision = evaluate(expression, terms, z3, context)
                    for value in (True, False):
                        solver.push()
                        solver.add(decision == value)
                        if self.checked(solver, deadline):
                            witnesses[value] = self.assignment(solver.model(), terms)
                        solver.pop()
            else:
                self.calls += 1
                for world in model.worlds(self.finite_limit, self.timeout):
                    witnesses.setdefault(evaluate(expression, world), world)
                    if len(witnesses) == 2:
                        break
            status = {
                frozenset(): "INCONSISTENT", frozenset({True}): "CERTIFIED_TRUE",
                frozenset({False}): "CERTIFIED_FALSE", frozenset({True, False}): "AMBIGUOUS",
            }[frozenset(witnesses)]
        except Limit as error:
            status, reason = "UNKNOWN", str(error)
        examples = {str(value).lower(): model.witness(world)
                    for value, world in witnesses.items()} if status == "AMBIGUOUS" else {}
        return {
            "status": status, "reason": reason, "counterexamples": examples,
            "differing_variables": [
                key for key in model.domains if witnesses[True][key] != witnesses[False][key]
            ] if examples else [],
            "engine": self.name, "solver_calls": self.calls - original_calls,
            "solver_ms": (perf_counter_ns() - started) / 1e6,
        }

    def certify_many(self, model, expressions):
        """Certify multiple expressions using one shared Z3 context and solver."""
        started = perf_counter_ns()
        original_calls = self.calls
        outputs = []
        if self.z3:
            deadline = monotonic() + self.timeout / 1000
            z3 = self.z3
            context = z3.Context()
            solver = z3.Solver(ctx=context)
            terms = self.terms(model, "w", context)
            self.constrain(solver, model, terms)
            try:
                base_sat = self.checked(solver, deadline)
            except Limit as error:
                ms = (perf_counter_ns() - started) / 1e6
                return [
                    {"status": "UNKNOWN", "reason": str(error), "counterexamples": {},
                     "differing_variables": [], "engine": self.name,
                     "solver_calls": self.calls - original_calls, "solver_ms": ms}
                    for _ in expressions
                ]
            for expr in expressions:
                witnesses = {}
                reason = None
                try:
                    if base_sat:
                        decision = evaluate(expr, terms, z3, context)
                        for value in (True, False):
                            solver.push()
                            solver.add(decision == value)
                            if self.checked(solver, deadline):
                                witnesses[value] = self.assignment(solver.model(), terms)
                            solver.pop()
                    status = {
                        frozenset(): "INCONSISTENT", frozenset({True}): "CERTIFIED_TRUE",
                        frozenset({False}): "CERTIFIED_FALSE", frozenset({True, False}): "AMBIGUOUS",
                    }[frozenset(witnesses)]
                except Limit as error:
                    status, reason = "UNKNOWN", str(error)
                examples = {str(value).lower(): model.witness(world)
                            for value, world in witnesses.items()} if status == "AMBIGUOUS" else {}
                outputs.append({
                    "status": status, "reason": reason, "counterexamples": examples,
                    "differing_variables": [
                        key for key in model.domains if witnesses[True][key] != witnesses[False][key]
                    ] if examples else [],
                    "engine": self.name, "solver_calls": self.calls - original_calls,
                    "solver_ms": (perf_counter_ns() - started) / 1e6,
                })
            return outputs
        return [self.certify(model, expr) for expr in expressions]

    def expression_bounds(self, model, expression):
        """Return exact inclusive [min_val, max_val] for an integer expression under model."""
        started = perf_counter_ns()
        original_calls = self.calls
        reason = None
        min_val = None
        max_val = None
        try:
            if self.z3:
                deadline = monotonic() + self.timeout / 1000
                z3 = self.z3
                context = z3.Context()
                terms = self.terms(model, "b", context)
                val_expr = evaluate(expression, terms, z3, context)

                def _remaining_ms():
                    rem = int((deadline - monotonic()) * 1000)
                    if rem <= 0:
                        raise Limit("Solver timeout")
                    return rem

                def _optimize(maximize):
                    opt = z3.Optimize(ctx=context)
                    self.constrain(opt, model, terms)
                    goal = opt.maximize(val_expr) if maximize else opt.minimize(val_expr)
                    opt.set(timeout=_remaining_ms())
                    self.calls += 1
                    res = opt.check()
                    if res == z3.unsat:
                        return None, False
                    if res != z3.sat:
                        raise Limit(opt.reason_unknown())
                    lo, hi = opt.lower(goal), opt.upper(goal)
                    if z3.is_int_value(lo) and z3.is_int_value(hi) and lo.as_long() == hi.as_long():
                        return lo.as_long(), True
                    raise Limit("Optimization did not prove an exact integer bound")

                min_val, sat_min = _optimize(False)
                if not sat_min:
                    status = "INCONSISTENT"
                else:
                    max_val, _ = _optimize(True)
                    status = "BOUNDED"
            else:
                self.calls += 1
                for world in model.worlds(self.finite_limit, self.timeout):
                    current = evaluate(expression, world)
                    if min_val is None or current < min_val:
                        min_val = current
                    if max_val is None or current > max_val:
                        max_val = current
                status = "INCONSISTENT" if min_val is None else "BOUNDED"
        except Limit as error:
            status, reason = "UNKNOWN", str(error)
            min_val, max_val = None, None
        return {
            "status": status,
            "min_val": min_val,
            "max_val": max_val,
            "ambiguous": (min_val != max_val) if status == "BOUNDED" else None,
            "reason": reason,
            "engine": self.name,
            "solver_calls": self.calls - original_calls,
            "solver_ms": (perf_counter_ns() - started) / 1e6,
        }
