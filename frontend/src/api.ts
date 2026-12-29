export type Status = 'CERTIFIED_TRUE' | 'CERTIFIED_FALSE' | 'AMBIGUOUS' | 'UNKNOWN' | 'INCONSISTENT' | 'UNSUPPORTED'
export type Algorithm =
  | 'ces_adaptive_exact'
  | 'ces_adaptive'
  | 'exact'
  | 'exact_partial'
  | 'symbolic'
  | 'symbolic_partial'
  | 'greedy'
  | 'ec2'
  | 'blind'
export type Operator = '>=' | '<=' | '>' | '<' | '=='
export type Expression = [Operator, string, number]
export type MetricSpec = {
  field: string
  label: string
  min: number
  max: number
  default_op: Operator
  default_threshold: number
}
export type DomainMetadata = {
  domain: 'warehouse' | 'fintech'
  title: string
  contract_id: string
  description: string
  primary_metric: string
  entity_prefix: string
  metrics: MetricSpec[]
  default_decisions: Expression[]
  legacy_op: {operation: string; field: string; label: string; default: number; min: number; max: number}
}
export type Snapshot = {snapshot_id: string; scenario: string; event_ids: string[]; frontier: string[]; complete: boolean}
export type Replica = {replica_id: string; schema_version: number; online: boolean}
export type Event = {
  event_id: string
  schema_version: number
  ingestion_status: string
  operation: string
  payload: Record<string, number>
  parent_event_ids: string[]
}
export type Item = {
  evidence_id: string
  label: string
  cost: number
  dependencies: string[]
  available: boolean
  source?: string
  observation?: unknown
  domain?: number[]
}
export type Scenario = {
  domain: 'warehouse' | 'fintech'
  scenario: string
  snapshot: Snapshot
  replicas: Record<string, string>
  events: Event[]
  catalog: Item[]
  contract_id: string
  entity: string
  metadata: DomainMetadata
}
export type World = {state: Record<string, number>; variables: Record<string, number>}
export type Decision = {
  decision_id: string
  status: Status
  counterexamples: Record<string, World>
  evidence_revision: string
  solver_ms: number
  engine: string
  expression: Expression
  snapshot_id: string
  differing_variables: string[]
  events: string[]
  evidence: string[]
  reason: string | null
}
export type Bounds = {
  status: 'BOUNDED' | 'INCONSISTENT' | 'UNKNOWN'
  min_val: number | null
  max_val: number | null
  ambiguous: boolean | null
  reason: string | null
  engine: string
  solver_ms: number
  evidence_revision: string
}
export type Plan = {
  algorithm: Algorithm
  status: string
  selected: string[]
  planned_subset?: string[]
  next_step?: string | null
  cost: number
  verified: boolean
  optimal: boolean
  termination_reason?: string
  guaranteed_certified?: number[]
  guaranteed_coverage?: number
  decision_utility?: number
  total_utility?: number
  world_limit?: number
  reason: string | null
  evidence_revision: string
  elapsed_ms?: number
  rationale?: AdaptiveRationale
}
export type AdaptiveRationale = {
  reason: string
  marginal_pairs_cut?: number
  expected_edges_cut?: number
  remaining_disagreement_pairs?: number
  remaining_edges?: number
  expected_remaining_uncertainty?: number
  expected_remaining_edges?: number
  closure_cost?: number
  ready_candidates_considered?: number
}
export type AdaptiveStep = {
  algorithm: string
  status: string
  done: boolean
  next_evidence: string | null
  bundle: string[]
  evidence_revision: string
  rationale: AdaptiveRationale
  plan?: Plan
  acquisition?: Acquisition
}
export type QuarantineRecord = {
  snapshot_id: string
  payload: unknown
  reason: string
}
export type Replay = {
  reevaluated: {decision_id: string; previous: Status; current: Status; result: Decision}[]
  examined: number
}
export type Acquisition = {
  previous_revision: string
  evidence_revision: string
  accepted: string[]
  actual_bytes: number
  simulated_ms: number
  modeled_cost: number
  status: string
  failures: {evidence_id: string; reason: string}[]
}
export type Metrics = {
  replicas_online: number
  replicas_total: number
  pending: number
  events: number
  actual_bytes: number
  modeled_cost: number
}
export type BenchmarkRow = {
  name: string
  mean_cost: number
  stratified_cost_ci95?: [number, number]
  coverage?: number
  per_decision_coverage?: number
  p50_ms: number
  p95_ms: number
  mean_bytes: number
  incorrect: number
  replay_disagreements?: number
}
export type MatchedComparison = {
  runs: number
  dropped_unmatched?: number
  mean_cost_diff: number
  stratified_diff_ci95: [number, number]
  wins: number
  ties: number
  losses: number
  raw_p: number
  holm_p?: number
}
export type PriorAblationRow = {
  true_prob: number
  regime: string
  runs: number
  ec2_mean_cost: number
  safe_voi_mean_cost: number
  dp_oracle_expected_cost?: number
  safe_voi_incorrect: number
}
export type Benchmarks = {
  runs: number
  engine: string
  suite?: string
  budget_violations?: number
  methods: BenchmarkRow[]
  matched_vs_ec2_holm?: Record<string, MatchedComparison>
  prior_ablation?: PriorAblationRow[]
}

export async function api<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(path, body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
  })
  const text = await response.text()
  let data: unknown = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      if (!response.ok) throw new Error(text.slice(0, 200) || `Request failed (${response.status})`)
      throw new Error(`Invalid JSON response (${response.status})`)
    }
  }
  if (!response.ok) {
    const message = data && typeof data === 'object' && 'message' in data && typeof data.message === 'string'
      ? data.message : `Request failed (${response.status})`
    throw new Error(message)
  }
  return data as T
}
