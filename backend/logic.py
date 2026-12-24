"""Small typed expression language shared by evaluation and SMT compilation."""

from dataclasses import dataclass
from itertools import product
from math import prod
from time import monotonic, perf_counter_ns


class Invalid(ValueError):
    """A malformed or unsupported input."""


class Limit(RuntimeError):
    """A reasoning resource limit."""


OPS = {
    "+": (int, 2, int), "-": (int, 2, int), "*": (int, 2, int),
    "floor_div": (int, 2, int), "ceil_div": (int, 2, int),
    ">=": (int, 2, bool), ">": (int, 2, bool),
    "<=": (int, 2, bool), "<": (int, 2, bool),
    "and": (bool, 2, bool), "or": (bool, 2, bool), "not": (bool, 1, bool),
}


def kind(expr, names):
    if type(expr) in (bool, int):
        return type(expr)
    if isinstance(expr, str):
        if expr not in names:
            raise Invalid(f"Unknown variable: {expr}")
        return names[expr]
    if not isinstance(expr, list) or not expr or not isinstance(expr[0], str):
        raise Invalid("Expected a literal, variable, or expression array")
    op, *args = expr
    types = [kind(arg, names) for arg in args]
    if op == "if" and len(types) == 3 and types[0] is bool and types[1] is types[2]:
        return types[1]
    if op in ("==", "!=") and len(types) == 2 and types[0] is types[1]:
        return bool
    if op in OPS:
        operand, count, result = OPS[op]
        if types == [operand] * count:
            if op in ("floor_div", "ceil_div") and (type(args[1]) is not int or args[1] <= 0):
                raise Invalid("Division requires a positive integer literal divisor")
            if op == "*" and all(type(arg) is not int for arg in args):
                raise Invalid("Multiplication requires an integer literal operand")
            return result
    raise Invalid(f"Invalid operator or operand types: {op}")


def refs(expr):
    if isinstance(expr, str):
        return {expr}
    if isinstance(expr, list):
        return set().union(*(refs(arg) for arg in expr[1:]))
    return set()


def bind(expr, mapping):
    if isinstance(expr, str):
        return mapping.get(expr, expr)
    if isinstance(expr, list):
        return [expr[0], *(bind(arg, mapping) for arg in expr[1:])]
    return expr


def evaluate(expr, env, z3=None, context=None):
    if isinstance(expr, str):
        return env[expr]
    if not isinstance(expr, list):
        if z3:
            return z3.BoolVal(expr, ctx=context) if type(expr) is bool else z3.IntVal(expr, ctx=context)
        return expr
    op, *args = expr
    values = [evaluate(arg, env, z3, context) for arg in args]
    a, *rest = values
    if op == "not":
        return z3.Not(a) if z3 else not a
    if op == "if":
        return z3.If(*values) if z3 else values[1] if a else values[2]
    b = rest[0]
    if op == "and":
        return z3.And(a, b) if z3 else a and b
    if op == "or":
        return z3.Or(a, b) if z3 else a or b
    if op == "floor_div":
        return a / b if z3 and z3.is_expr(a) else a // b
    if op == "ceil_div":
        return -((-a) / b) if z3 and z3.is_expr(a) else -((-a) // b)
    return {
        "+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b,
        "==": lambda: a == b, "!=": lambda: a != b,
        ">=": lambda: a >= b, ">": lambda: a > b,
        "<=": lambda: a <= b, "<": lambda: a < b,
    }[op]()


@dataclass
class Model:
    domains: dict
    constraints: list
    state: dict
    aliases: dict

    def expression(self, expr, expected=bool):
        names = self.aliases | self.state
        expanded = bind(expr, names)
        if kind(expanded, dict.fromkeys(self.domains, int)) is not expected:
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

    def conflicting_pair(self, model, decisions, observations, deadline=None):
        if not self.z3:
            raise Limit("Symbolic optimization requires Z3")
        z3 = self.z3
        context = z3.Context()
        solver = z3.Solver(ctx=context)
        left, right = [self.terms(model, prefix, context) for prefix in ("a", "b")]
        for terms in (left, right):
            self.constrain(solver, model, terms)

        def differs(expr):
            a = evaluate(expr, left, z3, context)
            b = evaluate(expr, right, z3, context)
            return a != b

        solver.add(z3.Or(*(differs(expr) for expr in decisions)))
        solver.add(*(z3.Not(differs(expr)) for expr in observations))
        if not self.checked(solver, deadline):
            return None
        result = solver.model()
        return self.assignment(result, left), self.assignment(result, right)
