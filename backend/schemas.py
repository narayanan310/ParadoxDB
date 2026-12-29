"""Strict Pydantic v2 request schemas and JSON nesting checks for the HTTP API."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator

from .logic import Invalid, MAX_EXPRESSION_DEPTH
from .optimization import DEFAULT_MAX_ITEMS, DEFAULT_PAIR_LIMIT, DEFAULT_WORLD_LIMIT


def check_json_depth(value, max_depth=MAX_EXPRESSION_DEPTH):
    stack = [(value, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > max_depth:
            raise Invalid(f"JSON nesting exceeds limit ({max_depth})")
        if isinstance(node, dict):
            for child in node.values():
                stack.append((child, depth + 1))
        elif isinstance(node, list):
            for child in node:
                stack.append((child, depth + 1))


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PayloadFieldSpec(Input):
    min: int | None = None
    max: int | None = None
    values: list[int] | None = Field(default=None, min_length=1, max_length=128)


class ContractRuleInput(Input):
    schema_version: int = Field(ge=1)
    operation: str = Field(min_length=1, max_length=128)
    payload: dict[str, PayloadFieldSpec] = Field(max_length=128)
    variables: dict[str, list[int]] = Field(max_length=128)
    deltas: dict[str, JsonValue] = Field(max_length=128)
    constraints: list[JsonValue] | None = Field(default=None, max_length=256)
    mapping: str | None = Field(default=None, max_length=2000)


class ContractInput(Input):
    contract_id: str = Field(min_length=1, max_length=160)
    domain: str = Field(min_length=1, max_length=128)
    version: int = Field(ge=1)
    initial: dict[str, int] = Field(min_length=1, max_length=128)
    derived: dict[str, JsonValue] = Field(max_length=128)
    invariants: list[JsonValue] = Field(max_length=256)
    rules: list[ContractRuleInput] = Field(min_length=1, max_length=256)


class SchemaInput(Input):
    schema_id: str = Field(min_length=1, max_length=160)
    domain: str = Field(min_length=1, max_length=128)
    version: int = Field(ge=1)
    definition: dict[str, JsonValue]
    semantic_contract_id: str = Field(min_length=1, max_length=160)
    operations: dict[str, dict[str, JsonValue]] | None = None


class Replica(Input):
    replica_id: str
    scenario: str
    schema_version: int = Field(ge=1)
    online: bool = True


class Event(Input):
    event_id: str
    entity_id: str
    replica_id: str
    local_sequence: int = Field(ge=1)
    schema_version: int = Field(ge=1)
    operation: str
    payload: dict[str, int]
    parent_event_ids: list[str] = Field(default_factory=list)
    scenario: str
    contract_id: str


class Append(Input):
    entity_id: str
    operation: str
    payload: dict[str, int]
    contract_id: str
    parents: list[str] = Field(default_factory=list)


class Snapshot(Input):
    scenario: str
    contract_id: str
    entity_scope: list[str] = Field(min_length=1)
    event_ids: list[str]
    manifest_complete: bool


class Decision(Input):
    snapshot_id: str
    decision_id: str
    expression: JsonValue
    decision_version: int = Field(default=1, ge=1)
    timeout_ms: int = Field(default=2000, ge=1, le=30000)
    revision_id: str | None = None


class Replay(Input):
    snapshot_id: str
    previous_revision: str
    full: bool = False
    mode: Literal["refinement", "original", "counterfactual", "new_snapshot"] = "refinement"
    target_snapshot_id: str | None = None


class Plan(Input):
    snapshot_id: str
    expressions: list[JsonValue] = Field(min_length=1, max_length=64)
    algorithm: Literal[
        "exact", "exact_partial", "greedy", "symbolic", "symbolic_partial",
        "blind", "ces_adaptive", "ces_adaptive_exact", "ec2",
    ] = "exact"
    budget: int | None = Field(default=None, ge=0)
    timeout_ms: int = Field(default=2000, ge=1, le=30000)
    weights: list[Annotated[int, Field(gt=0)]] | None = Field(default=None, max_length=64)
    world_limit: int = Field(default=DEFAULT_WORLD_LIMIT, ge=1, le=65536)
    pair_limit: int = Field(default=DEFAULT_PAIR_LIMIT, ge=1, le=1000000)
    max_items: int = Field(default=DEFAULT_MAX_ITEMS, ge=1, le=64)
    revision_id: str | None = None


class AdaptiveStepRequest(Input):
    snapshot_id: str
    expressions: list[JsonValue] = Field(min_length=1, max_length=64)
    algorithm: Literal["ces_adaptive_exact", "ces_adaptive", "ec2", "symbolic_partial"] = "ces_adaptive_exact"
    budget: int | None = Field(default=None, ge=0)
    timeout_ms: int = Field(default=2000, ge=1, le=30000)
    weights: list[Annotated[int, Field(gt=0)]] | None = Field(default=None, max_length=64)
    world_limit: int = Field(default=DEFAULT_WORLD_LIMIT, ge=1, le=65536)
    pair_limit: int = Field(default=DEFAULT_PAIR_LIMIT, ge=1, le=1000000)
    max_items: int = Field(default=DEFAULT_MAX_ITEMS, ge=1, le=64)
    acquire: bool = False
    revision_id: str | None = None


class BoundsRequest(Input):
    snapshot_id: str
    expression: JsonValue
    timeout_ms: int = Field(default=2000, ge=1, le=30000)
    revision_id: str | None = None


class EvidenceMetadata(Input):
    evidence_id: str
    source: str
    label: str
    cost: int = Field(ge=0)
    estimated_bytes: int = Field(ge=0)
    dependencies: list[str]
    observation: JsonValue
    domain: list[int]
    available: bool = True
    associated_events: list[str]


class EvidenceRegistration(Input):
    snapshot_id: str
    items: list[EvidenceMetadata] = Field(min_length=1, max_length=512)


class Acquire(Input):
    snapshot_id: str
    selected: list[str] = Field(max_length=512)
    revision_id: str | None = None
    timeout_ms: int = Field(default=2000, ge=1, le=30000)


class Scenario(Input):
    domain: Literal["warehouse", "fintech"] = "warehouse"
    availability: bool = True
    category: Literal[0, 1, 2] = 1
    fault: Literal[
        "partial", "stale", "corrupt", "invalid_domain", "malformed",
        "conflict", "forged_payload", "unavailable",
    ] | None = None
    expanded: bool = False

    @field_validator("category", mode="before")
    @classmethod
    def _reject_bool_category(cls, value):
        if type(value) is not int:
            raise ValueError("category must be an integer (0, 1, or 2), not bool")
        return value
