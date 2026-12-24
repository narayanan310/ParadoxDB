"""Validation and compilation of bounded additive document contracts."""

from .logic import (MAX_INTERNAL_DEPTH, MAX_INTERNAL_NODES, Invalid, Model,
                    _check_depth, bind, kind)


def integer(value, label, minimum=None):
    if type(value) is not int or (minimum is not None and value < minimum):
        raise Invalid(f"{label} must be an integer" + (f" >= {minimum}" if minimum is not None else ""))
    return value


def exact_keys(record, required, optional=()):
    if not isinstance(record, dict):
        raise Invalid("Expected a JSON object")
    missing, extra = set(required) - record.keys(), record.keys() - set(required) - set(optional)
    if missing or extra:
        raise Invalid(f"Missing fields {sorted(missing)}; unsupported fields {sorted(extra)}")


def field_name(value, label):
    if not isinstance(value, str) or not value or "." in value or value.startswith("$") or "\x00" in value:
        raise Invalid(f"Invalid {label}: {value!r}")
    return value


def domain(values):
    if not isinstance(values, list) or not values or len(values) > 128:
        raise Invalid("A finite domain needs 1 to 128 integer values")
    if any(type(value) is not int for value in values) or len(values) != len(set(values)):
        raise Invalid("Finite domain values must be unique integers")
    return values


def validate_contract(contract):
    exact_keys(contract, ("contract_id", "domain", "version", "initial", "derived", "invariants", "rules"),
               ("require_operation_schema",))
    if type(contract.get("require_operation_schema", False)) is not bool:
        raise Invalid("require_operation_schema must be a Boolean")
    for key in ("contract_id", "domain"):
        if not isinstance(contract[key], str) or not contract[key]:
            raise Invalid(f"Invalid {key}")
    integer(contract["version"], "Contract version", 1)
    for key, expected in {"initial": dict, "derived": dict, "invariants": list, "rules": list}.items():
        if not isinstance(contract[key], expected):
            raise Invalid(f"Invalid contract {key}")
    if not contract["initial"] or not contract["rules"]:
        raise Invalid("Contract requires base fields and operation rules")
    names = {}
    for key, value in contract["initial"].items():
        field_name(key, "base field name")
        integer(value, key)
        names[key] = int
    for key, expression in contract["derived"].items():
        field_name(key, "derived field name")
        _check_depth(expression)
        if key in names or kind(expression, names) is not int:
            raise Invalid(f"Invalid derived field: {key}")
    state = names | dict.fromkeys(contract["derived"], int)
    for expression in contract["invariants"]:
        _check_depth(expression)
        if kind(expression, state) is not bool:
            raise Invalid("Invariants must be Boolean")
    seen = set()
    for rule in contract["rules"]:
        exact_keys(rule, ("schema_version", "operation", "payload", "variables", "deltas"),
                   ("constraints", "mapping"))
        integer(rule["schema_version"], "Schema version", 1)
        if not isinstance(rule["operation"], str) or not rule["operation"]:
            raise Invalid("Invalid operation name")
        ident = (rule["schema_version"], rule["operation"])
        if ident in seen:
            raise Invalid(f"Duplicate operation rule: {ident}")
        seen.add(ident)
        for key in ("payload", "variables", "deltas"):
            if not isinstance(rule[key], dict):
                raise Invalid(f"Invalid operation rule {key}")
        if not rule["deltas"].keys() <= names.keys() or rule["payload"].keys() & rule["variables"].keys():
            raise Invalid("Invalid delta fields or overlapping local variable names")
        if "mapping" in rule and not isinstance(rule["mapping"], str):
            raise Invalid("Operation mapping must be a string")
        for key, spec in rule["payload"].items():
            field_name(key, "payload field name")
            exact_keys(spec, (), ("min", "max", "values"))
            for bound in ("min", "max"):
                if bound in spec:
                    integer(spec[bound], bound)
            if "values" in spec:
                domain(spec["values"])
            if "min" in spec and "max" in spec and spec["min"] > spec["max"]:
                raise Invalid("Payload bounds are reversed")
        for key, values in rule["variables"].items():
            field_name(key, "local variable name")
            domain(values)
        local = dict.fromkeys(rule["payload"] | rule["variables"], int)
        for expr in rule["deltas"].values():
            _check_depth(expr)
            if kind(expr, local) is not int:
                raise Invalid("Deltas must produce integers")
        if not isinstance(rule.get("constraints", []), list):
            raise Invalid("Operation constraints must be a list")
        for expr in rule.get("constraints", []):
            _check_depth(expr)
            if kind(expr, local) is not bool:
                raise Invalid("Operation constraints must be Boolean")
    return contract


def event_rule(contract, event):
    for rule in contract["rules"]:
        if (rule["schema_version"], rule["operation"]) == (event["schema_version"], event["operation"]):
            return rule
    raise Invalid(f"Unsupported operation {event['operation']} at v{event['schema_version']}")


def validate_payload(rule, payload):
    exact_keys(payload, rule["payload"])
    for key, spec in rule["payload"].items():
        value = integer(payload[key], key, spec.get("min"))
        if ("max" in spec and value > spec["max"]) or ("values" in spec and value not in spec["values"]):
            raise Invalid(f"Out-of-domain payload value: {key}")


def balanced_sum(parts):
    if len(parts) == 1:
        return parts[0]
    middle = len(parts) // 2
    return ["+", balanced_sum(parts[:middle]), balanced_sum(parts[middle:])]


def compile_model(contract, events, entities, observations=()):
    domains, constraints, state, aliases = {}, [], {}, {}
    parts = {entity: {name: [initial] for name, initial in contract["initial"].items()}
             for entity in entities}
    seen_events = set()
    for event in events:
        entity_id = event["entity_id"]
        if entity_id not in parts:
            raise Invalid(f"Event {event['event_id']} references entity outside snapshot scope: {entity_id}")
        if event["event_id"] in seen_events:
            raise Invalid(f"Duplicate event in model compilation: {event['event_id']}")
        seen_events.add(event["event_id"])
        rule = event_rule(contract, event)
        validate_payload(rule, event["payload"])
        local = event["payload"].copy()
        for variable, values in rule["variables"].items():
            name = f"{event['event_id']}.{variable}"
            domains[name] = values
            aliases[name] = name
            local[variable] = name
        constraints.extend(bind(expr, local) for expr in rule.get("constraints", []))
        for field, expr in rule["deltas"].items():
            parts[entity_id][field].append(bind(expr, local))
    for entity, fields in parts.items():
        values = {field: balanced_sum(items) for field, items in fields.items()}
        values.update({key: bind(expr, values) for key, expr in contract["derived"].items()})
        constraints.extend(bind(expr, values) for expr in contract["invariants"])
        for key, expr in values.items():
            qualified = f"{entity}.{key}"
            if qualified in aliases:
                raise Invalid(f"Field {qualified} collides with an event variable name")
            state[qualified] = expr
        if len(entities) == 1:
            overlap = aliases.keys() & values.keys()
            if overlap:
                raise Invalid(f"Unqualified field collides with an event variable: {sorted(overlap)}")
            aliases.update(values)
    for expression in [*constraints, *state.values()]:
        _check_depth(expression, MAX_INTERNAL_DEPTH, MAX_INTERNAL_NODES)
    model = Model(domains, constraints, state, aliases)
    for expression, value in observations:
        model.constraints.append(["==", model.expression(expression, int), value])
    return model
