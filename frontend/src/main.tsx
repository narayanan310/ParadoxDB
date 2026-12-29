import { useEffect, useMemo, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { api } from './api'
import type {
  Acquisition, AdaptiveStep, Algorithm, Benchmarks, Bounds, Decision, DomainMetadata,
  Event, Expression, Item, Metrics, Operator, Plan, QuarantineRecord, Replay, Replica,
  Scenario, Snapshot,
} from './api'
import { Badge, BoundaryGauge, EvidenceDag, STATUS_LABELS as labels } from './components'
import { benchmarkCoverage, decisionIdFor, formatExpression } from './logic'
import './styles.css'

const pages = [
  ['◈', 'Decision Lab'],
  ['⇄', 'Replica Simulator'],
  ['◇', 'Schema Evolution'],
  ['⌘', 'Evidence & Replay'],
  ['▤', 'Benchmarks'],
] as const
type Page = typeof pages[number][1]
const algorithms: Algorithm[] = [
  'ces_adaptive_exact', 'ces_adaptive', 'exact', 'exact_partial', 'symbolic',
  'symbolic_partial', 'greedy', 'ec2', 'blind',
]
const algoLabels: Record<Algorithm, string> = {
  ces_adaptive_exact: 'CES-Adaptive-Exact',
  ces_adaptive: 'CES-Adaptive (greedy)',
  exact: 'CES-Exact',
  exact_partial: 'CES-Exact (partial)',
  symbolic: 'CES-Symbolic (Z3)',
  symbolic_partial: 'CES-Symbolic-Partial (Z3)',
  greedy: 'CES-Greedy',
  ec2: 'Adaptive EC2 (uniform)',
  blind: 'Dependency-blind',
}
const operators: Operator[] = ['>=', '<=', '>', '<', '==']
const descriptions: Record<Page, string> = {
  'Decision Lab': 'Inspect exact uncertainty intervals and certify decisions across evolving schemas.',
  'Replica Simulator': 'Queue legacy operations offline, reconnect replicas and capture a causal snapshot.',
  'Schema Evolution': 'Inspect how legacy V1 payloads map to versioned semantic contracts.',
  'Evidence & Replay': 'Step adaptive planners, inspect prerequisite DAGs, quarantine logs and provenance.',
  'Benchmarks': 'Compare cost, coverage, soundness and latency on seeded synthetic suites.',
}

function App() {
  const [page, setPage] = useState<Page>('Decision Lab')
  const [domains, setDomains] = useState<DomainMetadata[]>([])
  const [activeDomain, setActiveDomain] = useState<'warehouse' | 'fintech'>('warehouse')
  const [scenario, setScenario] = useState<Scenario>()
  const [snapshot, setSnapshot] = useState<Snapshot>()
  const [catalog, setCatalog] = useState<Item[]>([])
  const [decisions, setDecisions] = useState<Decision[]>([])
  const [plans, setPlans] = useState<Plan[]>([])
  const [algorithm, setAlgorithm] = useState<Algorithm>('ces_adaptive_exact')
  const [budget, setBudget] = useState<string>('')
  const [weightsText, setWeightsText] = useState<string>('')
  const [health, setHealth] = useState<{engine: string; storage: string; hmac_enabled?: boolean}>()
  const [metrics, setMetrics] = useState<Metrics>()
  const [replicas, setReplicas] = useState<Replica[]>([])
  const [events, setEvents] = useState<Event[]>([])
  const [queue, setQueue] = useState<Event[]>([])
  const [bench, setBench] = useState<Benchmarks>()
  const [acquisition, setAcquisition] = useState<Acquisition>()
  const [adaptiveStep, setAdaptiveStep] = useState<AdaptiveStep>()
  const [quarantine, setQuarantine] = useState<QuarantineRecord[]>([])
  const [acquiredIds, setAcquiredIds] = useState<string[]>([])
  const [replay, setReplay] = useState<Replay>()
  const [trace, setTrace] = useState<{history: Decision[]; dependencies: {token: string}[]}>()
  const [metricField, setMetricField] = useState<string>('sellable')
  const [op, setOp] = useState<Operator>('>=')
  const [threshold, setThreshold] = useState<number>(7)
  const [bounds, setBounds] = useState<Bounds>()
  const [activeDecisionId, setActiveDecisionId] = useState<string>('')
  const [legacyAmount, setLegacyAmount] = useState<number>(2)
  const [fault, setFault] = useState<string>('none')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [started, setStarted] = useState(false)
  const [symbolicModel, setSymbolicModel] = useState<unknown>()
  // Catalog registration form state
  const [catId, setCatId] = useState('custom-obs')
  const [catLabel, setCatLabel] = useState('Custom observation')
  const [catCost, setCatCost] = useState(2)
  const [catDeps, setCatDeps] = useState('')
  const [catObs, setCatObs] = useState('0')
  const [catDomain, setCatDomain] = useState('[0, 1]')

  const meta = scenario?.metadata ?? domains.find(d => d.domain === activeDomain)
  const activeMetric = meta?.metrics.find(m => m.field === metricField) ?? meta?.metrics[0]
  const world = decisions.find(d => d.decision_id === activeDecisionId) ?? decisions[0]
  const plan = plans.find(p => p.algorithm === algorithm)
  const ambiguous = decisions.filter(d => d.status === 'AMBIGUOUS').length
  const certified = decisions.filter(d => d.status.startsWith('CERTIFIED')).length
  const quarantinedIds = useMemo(() => {
    const out = new Set<string>()
    for (const q of quarantine) {
      if (q.payload && typeof q.payload === 'object' && 'evidence_id' in q.payload && typeof q.payload.evidence_id === 'string') {
        out.add(q.payload.evidence_id)
      }
    }
    return out
  }, [quarantine])

  async function doWork(action: () => Promise<void>) {
    setBusy(true); setError('')
    try { await action() } catch (err) { setError(err instanceof Error ? err.message : String(err)) }
    finally { setBusy(false) }
  }

  function parsedBudget(): number | null {
    if (!budget.trim()) return null
    const val = Number(budget)
    if (!Number.isInteger(val) || val < 0) throw new Error('Budget must be a nonnegative integer')
    return val
  }

  function parsedWeights(count: number): number[] | null {
    if (!weightsText.trim()) return null
    const parts = weightsText.split(',').map(s => Number(s.trim()))
    if (parts.length !== count || parts.some(v => !Number.isInteger(v) || v <= 0)) {
      throw new Error(`Weights must be ${count} comma-separated positive integers`)
    }
    return parts
  }

  async function fetchBounds(snapId: string, field: string) {
    try {
      const res = await api<Bounds>('/decisions/bounds', {snapshot_id: snapId, expression: field})
      setBounds(res)
    } catch {
      setBounds(undefined)
    }
  }

  async function certifyMany(context: Snapshot, expressions: Expression[]) {
    return await Promise.all(expressions.map(expr => api<Decision>('/decisions/certify', {
      snapshot_id: context.snapshot_id,
      decision_id: decisionIdFor(context.scenario, expr),
      expression: expr,
    })))
  }

  async function planFor(context: Snapshot, records: Decision[], choices: Algorithm[]) {
    const b = parsedBudget()
    const w = parsedWeights(records.length)
    return await Promise.all(choices.map(method => api<Plan>('/evidence/plan', {
      snapshot_id: context.snapshot_id,
      expressions: records.map(r => r.expression),
      algorithm: method,
      budget: b,
      weights: w,
    })))
  }

  async function refresh(context: Snapshot) {
    const query = `?scenario=${context.scenario}`
    const [activity, nodes, ledger, cat, q] = await Promise.all([
      api<Metrics>(`/metrics${query}&snapshot_id=${context.snapshot_id}`),
      api<Replica[]>(`/replicas${query}`),
      api<Event[]>(`/events${query}`),
      api<Item[]>(`/evidence/catalog?snapshot_id=${context.snapshot_id}`),
      api<QuarantineRecord[]>(`/evidence/quarantine?snapshot_id=${context.snapshot_id}`),
    ])
    setMetrics(activity); setReplicas(nodes); setEvents(ledger); setCatalog(cat); setQuarantine(q)
  }

  async function seed(mode = fault, targetDomain = activeDomain) {
    const instance = await api<Scenario>('/simulator/scenarios', {
      domain: targetDomain,
      category: 1,
      availability: mode !== 'offline',
      fault: ['none', 'offline'].includes(mode) ? null : mode,
    })
    setActiveDomain(targetDomain)
    setScenario(instance); setSnapshot(instance.snapshot); setCatalog(instance.catalog)
    setAlgorithm('ces_adaptive_exact'); setTrace(undefined); setQueue([]); setReplay(undefined)
    setAcquisition(undefined); setAdaptiveStep(undefined); setQuarantine([]); setAcquiredIds([])
    setPlans([]); setSymbolicModel(undefined); setBudget(''); setWeightsText('')
    const firstMetric = instance.metadata.metrics[0]
    setMetricField(firstMetric.field); setOp(firstMetric.default_op); setThreshold(firstMetric.default_threshold)
    setLegacyAmount(instance.metadata.legacy_op.default)
    const results = await certifyMany(instance.snapshot, instance.metadata.default_decisions)
    setDecisions(results)
    const focus = results.find(r => r.status === 'AMBIGUOUS') ?? results[0]
    setActiveDecisionId(focus?.decision_id ?? '')
    setPlans(await planFor(instance.snapshot, results, ['ces_adaptive_exact']))
    await Promise.all([refresh(instance.snapshot), fetchBounds(instance.snapshot.snapshot_id, firstMetric.field)])
    setNotice(`Loaded ${instance.metadata.title} scenario.`)
  }

  useEffect(() => {
    if (started) return
    setStarted(true)
    void doWork(async () => {
      const [state, doms] = await Promise.all([
        api<{engine: string; storage: string; hmac_enabled?: boolean}>('/health'),
        api<DomainMetadata[]>('/domains'),
      ])
      setHealth(state); setDomains(doms)
      await seed('none', 'warehouse')
    })
  }, [started])

  async function addDecision(event: React.FormEvent) {
    event.preventDefault()
    if (!snapshot) return
    await doWork(async () => {
      const expr: Expression = [op, metricField, threshold]
      const [record] = await certifyMany(snapshot, [expr])
      const next = decisions.filter(d => d.decision_id !== record.decision_id).concat(record)
      setDecisions(next); setActiveDecisionId(record.decision_id)
      setPlans(await planFor(snapshot, next, [algorithm]))
      await fetchBounds(snapshot.snapshot_id, metricField)
    })
  }

  async function acquire() {
    if (!snapshot || !plan?.selected.length) return
    await doWork(async () => {
      const report = await api<Acquisition>('/evidence/acquire', {
        snapshot_id: snapshot.snapshot_id, selected: plan.selected, revision_id: plan.evidence_revision,
      })
      setAcquisition(report); setSymbolicModel(undefined)
      setAcquiredIds(curr => Array.from(new Set([...curr, ...report.accepted])))
      const result = await api<Replay>('/replay', {
        snapshot_id: snapshot.snapshot_id, previous_revision: report.previous_revision,
      })
      setReplay(result)
      const updated = decisions.map(old => result.reevaluated.find(row => row.decision_id === old.decision_id)?.result || old)
      setDecisions(updated)
      setPlans(await planFor(snapshot, updated, [algorithm]))
      await Promise.all([refresh(snapshot), fetchBounds(snapshot.snapshot_id, metricField)])
      setNotice(report.accepted.length ? `Acquired ${report.accepted.length} evidence records (${report.status}).` : `Acquisition ${report.status}: no new records accepted.`)
    })
  }

  async function stepAdaptive() {
    if (!snapshot || !decisions.length) return
    await doWork(async () => {
      const adaptiveAlgo = (['ces_adaptive_exact', 'ces_adaptive', 'ec2', 'symbolic_partial'] as Algorithm[]).includes(algorithm)
        ? algorithm : 'ces_adaptive_exact'
      if (adaptiveAlgo !== algorithm) {
        setNotice(`Stepping with ${algoLabels[adaptiveAlgo]} (selected planner ${algoLabels[algorithm]} is nonadaptive).`)
      }
      const step = await api<AdaptiveStep>('/evidence/session/step', {
        snapshot_id: snapshot.snapshot_id,
        expressions: decisions.map(d => d.expression),
        algorithm: adaptiveAlgo,
        revision_id: plan?.evidence_revision,
        budget: parsedBudget(),
        weights: parsedWeights(decisions.length),
        acquire: true,
      })
      setAdaptiveStep(step)
      if (step.acquisition) {
        setAcquisition(step.acquisition)
        setAcquiredIds(curr => Array.from(new Set([...curr, ...step.acquisition!.accepted])))
        const result = await api<Replay>('/replay', {
          snapshot_id: snapshot.snapshot_id, previous_revision: step.acquisition.previous_revision,
        })
        setReplay(result)
        const updated = decisions.map(old => result.reevaluated.find(row => row.decision_id === old.decision_id)?.result || old)
        setDecisions(updated)
        setPlans(await planFor(snapshot, updated, [algorithm]))
        await Promise.all([refresh(snapshot), fetchBounds(snapshot.snapshot_id, metricField)])
        setNotice(`Adaptive step (${adaptiveAlgo}): ${step.next_evidence ?? 'done'} · ${step.acquisition.status}.`)
      } else {
        setNotice(step.rationale.reason)
      }
    })
  }

  async function toggleReplica(replica: Replica) {
    if (!snapshot) return
    await doWork(async () => {
      await api(`/replicas/${replica.replica_id}/${replica.online ? 'disconnect' : 'reconnect?reverse=true'}`, {})
      if (!replica.online) setQueue(curr => curr.filter(ev => !ev.event_id.startsWith(replica.replica_id + ':')))
      await refresh(snapshot)
      setPlans(await planFor(snapshot, decisions, [algorithm]))
    })
  }

  async function queueLegacyOp(event: React.FormEvent) {
    event.preventDefault()
    if (!snapshot || !scenario) return
    await doWork(async () => {
      const spec = scenario.metadata.legacy_op
      const record = await api<Event>(`/replicas/${scenario.replicas.legacy}/operations`, {
        entity_id: scenario.entity,
        operation: spec.operation,
        payload: {[spec.field]: legacyAmount},
        contract_id: scenario.contract_id,
        parents: snapshot.frontier,
      })
      if (record.ingestion_status === 'OFFLINE') setQueue(curr => [...curr, record])
      await refresh(snapshot)
      setNotice(record.ingestion_status === 'OFFLINE' ? 'Legacy operation queued offline.' : 'Legacy operation delivered.')
    })
  }

  async function capture() {
    if (!snapshot || !scenario) return
    await doWork(async () => {
      const next = await api<Snapshot>('/snapshots', {
        scenario: scenario.scenario,
        contract_id: scenario.contract_id,
        entity_scope: [scenario.entity],
        event_ids: events.map(ev => ev.event_id),
        manifest_complete: !queue.length && events.every(ev => ev.ingestion_status === 'READY'),
      })
      setSnapshot(next); setAcquisition(undefined); setAdaptiveStep(undefined); setAcquiredIds([])
      setReplay(undefined); setSymbolicModel(undefined); setQuarantine([])
      const results = await certifyMany(next, decisions.length ? decisions.map(d => d.expression) : scenario.metadata.default_decisions)
      setDecisions(results)
      setPlans(await planFor(next, results, [algorithm]))
      await Promise.all([refresh(next), fetchBounds(next.snapshot_id, metricField)])
      setNotice(next.complete ? 'Captured a complete event manifest. Register evidence items in Evidence & Replay.' : 'Captured an incomplete manifest.')
      setPage('Evidence & Replay')
    })
  }

  async function registerCatalogItem(event: React.FormEvent) {
    event.preventDefault()
    if (!snapshot || !scenario) return
    await doWork(async () => {
      const deps = catDeps.split(',').map(s => s.trim()).filter(Boolean)
      const source = scenario.replicas.scanner ?? scenario.replicas.gateway ?? scenario.replicas.modern ?? replicas[0]?.replica_id
      const obs = JSON.parse(catObs)
      const dom = JSON.parse(catDomain)
      const updated = await api<Item[]>('/evidence/catalog', {
        snapshot_id: snapshot.snapshot_id,
        items: [{
          evidence_id: catId.trim(),
          source,
          label: catLabel.trim() || catId.trim(),
          cost: catCost,
          estimated_bytes: 200,
          dependencies: deps,
          observation: obs,
          domain: dom,
          available: true,
          associated_events: snapshot.event_ids.slice(0, 1),
        }],
      })
      setCatalog(updated)
      setPlans(await planFor(snapshot, decisions, [algorithm]))
      setNotice(`Registered catalog item "${catId.trim()}".`)
    })
  }

  function go(next: Page) {
    setPage(next); setNotice('')
    if (next === 'Benchmarks' && !bench) void doWork(async () => setBench(await api<Benchmarks>('/benchmarks')))
  }

  async function choose(method: Algorithm) {
    if (!snapshot) return
    setAlgorithm(method)
    await doWork(async () => {
      const rows = await planFor(snapshot, decisions, [method])
      setPlans(curr => curr.filter(p => p.algorithm !== method).concat(rows))
    })
  }

  const overview = <div className="stats">
    <div><span>Replicas online</span><strong>{metrics ? `${metrics.replicas_online} / ${metrics.replicas_total}` : '—'}</strong></div>
    <div><span>Certified decisions</span><strong>{certified}</strong></div>
    <div><span>Ambiguous decisions</span><strong>{ambiguous}</strong></div>
    <div><span>Quarantined / bytes</span><strong>{quarantine.length}<small> · {metrics?.actual_bytes ?? 0} B</small></strong></div>
  </div>

  const evidencePanel = <section className="panel evidence">
    <div className="panel-head">
      <div><h2>Evidence optimizer &amp; prerequisite DAG</h2><p>Plan joint covers or step adaptive policies with live uncertainty rationale.</p></div>
      <div className="planner-controls">
        <select aria-label="Optimization algorithm" value={algorithm} onChange={e => void choose(e.target.value as Algorithm)}>
          {algorithms.map(method => <option key={method} value={method}>{algoLabels[method]}</option>)}
        </select>
        <input className="mini-input" aria-label="Budget cap" placeholder="Budget" value={budget} onChange={e => setBudget(e.target.value)}/>
        <input className="mini-input" aria-label="Decision weights" placeholder="Weights e.g. 1,2" value={weightsText} onChange={e => setWeightsText(e.target.value)}/>
      </div>
    </div>
    {plan && <div className="plan-summary">
      <strong>
        {plan.status === 'VERIFIED' ? (plan.selected.length ? 'Verified plan' : 'Decision vector resolved') : plan.status}
        {plan.optimal ? ' · Optimal' : ''}
        {plan.guaranteed_coverage !== undefined ? ` · ${(plan.guaranteed_coverage * 100).toFixed(0)}% guaranteed` : ''}
      </strong>
      <span>{plan.cost} cost · {plan.selected.length} items{plan.world_limit ? ` · cap ${plan.world_limit}` : ''}</span>
    </div>}
    {plan?.reason && <p className="muted">{plan.reason}</p>}
    <EvidenceDag
      items={catalog}
      selectedIds={new Set(plan?.selected ?? [])}
      nextStep={adaptiveStep?.next_evidence ?? plan?.next_step}
      acquiredIds={new Set(acquiredIds)}
      quarantinedIds={quarantinedIds}
    />
    {adaptiveStep && <div className="rationale-card">
      <strong>Adaptive step rationale ({adaptiveStep.algorithm})</strong>
      <p>{adaptiveStep.rationale.reason}</p>
      <small>
        {adaptiveStep.rationale.marginal_pairs_cut !== undefined && `Pairs cut: ${adaptiveStep.rationale.marginal_pairs_cut} / ${adaptiveStep.rationale.remaining_disagreement_pairs} · `}
        {adaptiveStep.rationale.expected_edges_cut !== undefined && `Expected edges cut: ${adaptiveStep.rationale.expected_edges_cut} · `}
        {adaptiveStep.rationale.closure_cost !== undefined && `Closure cost: ${adaptiveStep.rationale.closure_cost}`}
      </small>
    </div>}
    <div className="action-row">
      <button className="primary" disabled={busy || !plan?.selected.length} onClick={() => void acquire()}>Acquire &amp; recertify ↗</button>
      <button className="secondary" disabled={busy || !decisions.length} onClick={() => void stepAdaptive()}>Step adaptive planner →</button>
    </div>
    {acquisition && <div className="acquisition">
      <strong>{acquisition.status}</strong> · {acquisition.modeled_cost} modeled cost · {acquisition.actual_bytes} bytes · {acquisition.simulated_ms.toFixed(1)} ms
      {acquisition.failures.map(item => <p key={item.evidence_id}>{item.evidence_id} · <code>{item.reason}</code></p>)}
    </div>}
  </section>

  return <div className="shell">
    <aside className="sidebar">
      <div className="brand"><span className="brand-mark">◈</span><div>ParadoxDB<small>Semantic reconciliation</small></div></div>
      <nav aria-label="Workspace">{pages.map(([icon, title]) => <button key={title} className={page === title ? 'active' : ''}
        onClick={() => go(title)} aria-current={page === title ? 'page' : undefined}><span>{icon}</span>{title}</button>)}</nav>
      <div className="sidebar-foot"><span className="indicator"/><div>Local coordinator<small>{health ? `${health.storage} · ${health.engine === 'z3' ? 'Z3' : 'Finite'}${health.hmac_enabled ? ' · HMAC' : ''}` : 'Connecting'}</small></div></div>
    </aside>
    <main>
      <header className="header">
        <div>
          <div className="eyebrow">PARADOXDB / {activeDomain.toUpperCase()}</div>
          <h1>{page}</h1>
          <p>{descriptions[page]}</p>
        </div>
        <div className="header-actions">
          <label className="sr" htmlFor="domain">Domain</label>
          <select id="domain" value={activeDomain} onChange={e => void doWork(() => seed(fault, e.target.value as 'warehouse' | 'fintech'))}>
            <option value="warehouse">Warehouse Inventory</option>
            <option value="fintech">Fintech Settlement Ledger</option>
          </select>
          <label className="sr" htmlFor="fault">Scenario mode</label>
          <select id="fault" value={fault} onChange={e => setFault(e.target.value)}>
            <option value="none">Baseline scenario</option>
            <option value="offline">Source offline</option>
            <option value="unavailable">Item unavailable (404)</option>
            <option value="partial">Interrupted transfer</option>
            <option value="stale">Stale receipt</option>
            <option value="corrupt">Corrupted digest</option>
            <option value="invalid_domain">Invalid domain</option>
            <option value="malformed">Malformed payload</option>
            <option value="conflict">Conflicting receipt (in-domain)</option>
            <option value="forged_payload">Forged payload (bad HMAC)</option>
          </select>
          <button disabled={busy} onClick={() => void doWork(() => seed(fault, activeDomain))}>Reset demo</button>
        </div>
      </header>
      {error && <div role="alert" className="alert">{error}</div>}
      {notice && <div role="status" className="notice">{notice}</div>}
      {!snapshot && !error && <p className="muted">Loading scenario…</p>}

      {page === 'Decision Lab' && snapshot && <>
        {overview}
        <div className="split">
          <section className="panel">
            <div className="panel-head"><div><h2>Decision builder</h2><p>{meta?.description}</p></div></div>
            <form className="builder-form" onSubmit={addDecision}>
              <select aria-label="Metric field" value={metricField} onChange={e => {
                const nextField = e.target.value
                setMetricField(nextField)
                const m = meta?.metrics.find(x => x.field === nextField)
                if (m) { setOp(m.default_op); setThreshold(m.default_threshold) }
                void fetchBounds(snapshot.snapshot_id, nextField)
              }}>
                {(meta?.metrics ?? []).map(m => <option key={m.field} value={m.field}>{m.label}</option>)}
              </select>
              <select aria-label="Operator" value={op} onChange={e => setOp(e.target.value as Operator)}>
                {operators.map(o => <option key={o} value={o}>{o}</option>)}
              </select>
              <input aria-label="Threshold value" type="number" value={threshold} onChange={e => setThreshold(Number(e.target.value))} required/>
              <button className="primary" disabled={busy}>Certify</button>
            </form>
            {activeMetric && <div className="slider-row">
              <input aria-label="Threshold slider" type="range"
                min={activeMetric.min} max={activeMetric.max} value={threshold}
                onChange={e => setThreshold(Number(e.target.value))}/>
              <small>Range {activeMetric.min}–{activeMetric.max}</small>
            </div>}
            <BoundaryGauge
              label={activeMetric?.label ?? metricField}
              min={activeMetric?.min ?? 0}
              max={activeMetric?.max ?? 100}
              bounds={bounds}
              op={op}
              threshold={threshold}
            />
            <div className="decisions">{decisions.map(record => <button
              key={record.decision_id}
              className={world?.decision_id === record.decision_id ? 'selected' : ''}
              onClick={() => {
                setActiveDecisionId(record.decision_id)
                setMetricField(record.expression[1])
                setOp(record.expression[0])
                setThreshold(record.expression[2])
                void fetchBounds(snapshot.snapshot_id, record.expression[1])
              }}>
              <span>{formatExpression(record.expression)}</span>
              <Badge status={record.status}/>
            </button>)}</div>
            <div className="footnote">Snapshot <code>{snapshot.snapshot_id.slice(0, 12)}</code> · {snapshot.complete ? 'Complete manifest' : 'Incomplete manifest'}</div>
          </section>

          <section className="panel">
            <div className="panel-head"><div><h2>Possible worlds</h2><p>{world ? `Evidence revision ${world.evidence_revision.slice(0, 10)}` : 'Select a decision.'}</p></div></div>
            {world && Object.keys(world.counterexamples).length > 0 ? <>
              <div className="worlds">
                {Object.entries(world.counterexamples).map(([outcome, witness]) => {
                  const qualifiedKey = Object.keys(witness.state).find(k => k.endsWith(`.${world.expression[1]}`)) ?? Object.keys(witness.state)[0]
                  const mainVal = qualifiedKey ? witness.state[qualifiedKey] : '—'
                  const summary = Object.entries(witness.state)
                    .filter(([k]) => k !== qualifiedKey)
                    .slice(0, 3)
                    .map(([k, v]) => `${k.split('.').slice(1).join('.')}: ${v}`)
                    .join(' · ')
                  return <article key={outcome} className={outcome === 'true' ? 'world allow' : 'world deny'}>
                    <span>{outcome === 'true' ? 'CONDITION TRUE' : 'CONDITION FALSE'}</span>
                    <strong>{mainVal}</strong>
                    <small>{world.expression[1]}</small>
                    <div>{summary || 'No auxiliary fields'}</div>
                  </article>
                })}
              </div>
              <div className="footnote">Two solver witnesses · {world.differing_variables.length} differing variable{world.differing_variables.length === 1 ? '' : 's'}</div>
            </> : <div className="empty">{world?.reason || (world?.status.startsWith('CERTIFIED') ? 'Every valid interpretation yields the same result.' : 'No conflicting witnesses for this result.')}</div>}
            <details className="constraint-box" onToggle={ev => {
              if (ev.currentTarget.open && !symbolicModel) void doWork(async () => setSymbolicModel(await api(`/snapshots/${snapshot.snapshot_id}/model`)))
            }}><summary>Symbolic constraints</summary>{symbolicModel ? <pre>{JSON.stringify(symbolicModel, null, 2)}</pre> : <p>Loading model…</p>}</details>
          </section>
        </div>
        {evidencePanel}
      </>}

      {page === 'Replica Simulator' && snapshot && <>
        {overview}
        <div className="split">
          <section className="panel"><h2>Replica connections</h2>
            {replicas.map(node => <div className="evidence-row" key={node.replica_id}>
              <span className={`node ${node.online ? 'picked' : ''}`}>●</span>
              <div><strong>{node.replica_id.split('-').at(-1)}</strong><small>Schema V{node.schema_version} · {node.online ? 'Online' : 'Offline'}</small></div>
              <button disabled={busy} onClick={() => void toggleReplica(node)}>{node.online ? 'Disconnect' : 'Reconnect'}</button>
            </div>)}
            <form className="inline-form" onSubmit={queueLegacyOp}>
              <label htmlFor="legacyAmt">{scenario?.metadata.legacy_op.label}</label>
              <input id="legacyAmt" type="number" min={scenario?.metadata.legacy_op.min ?? 1}
                max={scenario?.metadata.legacy_op.max ?? 10000} value={legacyAmount}
                onChange={e => setLegacyAmount(Number(e.target.value))} required/>
              <button disabled={busy}>Emit legacy update</button>
            </form>
          </section>
          <section className="panel"><h2>Operation ledger</h2>
            {[...events, ...queue].map(ev => <div key={ev.event_id} className="event">
              <strong>V{ev.schema_version} {ev.operation}</strong>
              <code>{JSON.stringify(ev.payload)}</code>
              <small>{ev.event_id} · {ev.ingestion_status}</small>
              {ev.parent_event_ids.length > 0 && <small>Parents · {ev.parent_event_ids.join(', ')}</small>}
            </div>)}
            <button className="primary" disabled={busy} onClick={() => void capture()}>Capture snapshot ↗</button>
          </section>
        </div>
      </>}

      {page === 'Schema Evolution' && (activeDomain === 'warehouse' ? <>
        <div className="split">
          <section className="panel"><h2>V1 · Legacy Warehouse Document</h2><pre>{JSON.stringify({total: 10}, null, 2)}</pre><p>Remove events carry a unit count without category.</p></section>
          <section className="panel"><h2>V2 · Modern Warehouse Document</h2><pre>{JSON.stringify({sellable: 8, damaged: 2}, null, 2)}</pre><p>Remove events explicitly specify sellable (0) vs damaged (1).</p></section>
        </div>
        <section className="panel"><h2>Warehouse Semantic Contract</h2>
          <div className="mapping"><div><strong>V1 remove 2</strong><small>Category domain {'{0, 1}'}</small></div><span>→</span>
            <div><strong>0 · 6 sellable / 2 damaged</strong><strong>1 · 8 sellable / 0 damaged</strong></div></div>
          <pre>{'total = sellable + damaged\nsellable >= 0\ndamaged >= 0'}</pre>
        </section>
      </> : <>
        <div className="split">
          <section className="panel"><h2>V1 · Legacy Settlement Event</h2><pre>{JSON.stringify({gross: 400}, null, 2)}</pre><p>Records lumped gross amount without merchant fee/tax tier split.</p></section>
          <section className="panel"><h2>V2 · Modern Settlement Event</h2><pre>{JSON.stringify({merchant_net: 340, platform_fee: 40, tax_withheld: 20, settled: 1}, null, 2)}</pre><p>Explicitly separates net payout, platform fee, tax withheld, and settlement status.</p></section>
        </div>
        <section className="panel"><h2>Fintech Settlement Contract (<code>fintech/settlement@1</code>)</h2>
          <div className="mapping"><div><strong>V1 settle 400</strong><small>Tier domain {'{0, 1, 2}'}</small></div><span>→</span>
            <div><strong>0 (std) · 340 net / 40 fee / 20 tax</strong><strong>1 (ent) · 380 net / 20 fee / 0 tax</strong><strong>2 (intl) · 300 net / 60 fee / 40 tax</strong></div></div>
          <pre>{'gross_settled = merchant_net + platform_fee + tax_withheld  (conserved = 1850)\nreserve_coverage = reserve_balance - tax_withheld'}</pre>
        </section>
      </>)}

      {page === 'Evidence & Replay' && snapshot && <>
        {evidencePanel}
        <div className="split">
          <section className="panel">
            <div className="panel-head"><h2>Algorithm comparison</h2>
              <button disabled={busy} onClick={() => void doWork(async () => setPlans(await planFor(snapshot, decisions, algorithms)))}>Run all</button>
            </div>
            <div className="table-wrap"><table><thead><tr><th>Method</th><th>Status</th><th>Cost</th><th>Optimal</th><th>Term</th></tr></thead>
              <tbody>{plans.map(row => <tr key={row.algorithm}>
                <td>{row.algorithm}</td>
                <td title={row.reason || undefined}>{row.status}</td>
                <td>{row.cost}</td>
                <td>{row.optimal ? 'Yes' : 'No'}</td>
                <td>{row.termination_reason ?? '—'}</td>
              </tr>)}</tbody></table></div>
          </section>
          <section className="panel"><h2>Quarantine inspector</h2>
            {quarantine.length === 0 ? <p className="muted">No quarantined payloads for this snapshot.</p>
              : quarantine.map((q, idx) => <div className="event quarantine-item" key={idx}>
                <span className="badge inconsistent"><i/>{q.reason}</span>
                <code>{JSON.stringify(q.payload)}</code>
              </div>)}
            <h3>Selective replay</h3>
            {replay ? <><p>{replay.reevaluated.length} of {replay.examined} decisions reevaluated.</p>
              {replay.reevaluated.map(row => <div className="event" key={row.decision_id}>
                <strong>{formatExpression(row.result.expression)}</strong> · {labels[row.previous]} → {labels[row.current]}
                <small>{row.decision_id}</small>
              </div>)}</> : <p className="muted">Acquire evidence or step the adaptive planner to inspect replay.</p>}
            <h3>Decision provenance</h3>
            <div className="button-list">{decisions.map(record => <button key={record.decision_id} disabled={busy}
              onClick={() => void doWork(async () => setTrace(await api(`/provenance/${record.decision_id}`)))}>
              {formatExpression(record.expression)}</button>)}</div>
            {trace && <div className="event">{trace.history.map((row, idx) => <small key={idx}>
              {row.snapshot_id.slice(0, 8)} · {row.evidence_revision.slice(0, 8)} · {labels[row.status]}</small>)}
              {[...new Set(trace.dependencies.map(link => link.token))].map(token => <code key={token}>{token}</code>)}</div>}
          </section>
        </div>
        <section className="panel">
          <h2>Register catalog item (for current snapshot)</h2>
          <form className="catalog-form" onSubmit={registerCatalogItem}>
            <input placeholder="evidence_id" value={catId} onChange={e => setCatId(e.target.value)} required/>
            <input placeholder="label" value={catLabel} onChange={e => setCatLabel(e.target.value)} required/>
            <input type="number" min={0} placeholder="cost" value={catCost} onChange={e => setCatCost(Number(e.target.value))} required/>
            <input placeholder="deps (comma-sep)" value={catDeps} onChange={e => setCatDeps(e.target.value)}/>
            <input placeholder='obs JSON (e.g. "0")' value={catObs} onChange={e => setCatObs(e.target.value)} required/>
            <input placeholder="domain JSON ([0,1])" value={catDomain} onChange={e => setCatDomain(e.target.value)} required/>
            <button className="primary" disabled={busy}>Register item</button>
          </form>
        </section>
      </>}

      {page === 'Benchmarks' && <section className="panel">
        <h2>Seeded evaluation {bench?.suite ? `· ${bench.suite}` : ''}</h2>
        {bench?.runs ? <>
          <p>{bench.runs} workload instances · {bench.engine} engine{bench.budget_violations !== undefined ? ` · ${bench.budget_violations} budget violations` : ''}</p>
          <div className="benchmark-bars" aria-label="Acquisition cost by method">
            <h3>Mean modeled cost</h3>
            {bench.methods.filter(row => !['default', 'structural', 'defer'].includes(row.name)).map(row =>
              <div className="benchmark-bar" key={row.name}><span>{row.name}</span>
                <meter min={0} max={Math.max(1, ...bench.methods.map(m => m.mean_cost))} value={row.mean_cost}/>
                <strong>{row.mean_cost.toFixed(2)}</strong></div>)}
          </div>
          <div className="table-wrap"><table>
            <thead><tr><th>Method</th><th>Coverage</th><th>Mean cost</th><th>95% CI</th><th>Mean bytes</th><th>Median ms</th><th>P95 ms</th><th>Incorrect</th></tr></thead>
            <tbody>{bench.methods.map(row => <tr key={row.name}>
              <td>{row.name}</td>
              <td>{(benchmarkCoverage(row) * 100).toFixed(1)}%</td>
              <td>{row.mean_cost.toFixed(2)}</td>
              <td>{row.stratified_cost_ci95 ? `[${row.stratified_cost_ci95[0].toFixed(2)}, ${row.stratified_cost_ci95[1].toFixed(2)}]` : '—'}</td>
              <td>{row.mean_bytes.toFixed(0)}</td>
              <td>{row.p50_ms.toFixed(2)}</td>
              <td>{row.p95_ms.toFixed(2)}</td>
              <td>{row.incorrect}</td>
            </tr>)}</tbody>
          </table></div>
          {bench.matched_vs_ec2_holm && Object.keys(bench.matched_vs_ec2_holm).length > 0 && <>
            <h3>Matched-coverage comparisons vs EC2 (Holm–Bonferroni)</h3>
            <div className="table-wrap"><table>
              <thead><tr><th>Method</th><th>n (dropped)</th><th>Mean diff</th><th>Stratified 95% CI</th><th>W/T/L</th><th>Holm p</th></tr></thead>
              <tbody>{Object.entries(bench.matched_vs_ec2_holm).map(([name, c]) => <tr key={name}>
                <td>{name}</td>
                <td>{c.runs} ({c.dropped_unmatched ?? 0})</td>
                <td>{c.mean_cost_diff >= 0 ? '+' : ''}{c.mean_cost_diff.toFixed(2)}</td>
                <td>[{c.stratified_diff_ci95[0].toFixed(2)}, {c.stratified_diff_ci95[1].toFixed(2)}]</td>
                <td>{c.wins}/{c.ties}/{c.losses}</td>
                <td>{c.holm_p !== undefined ? c.holm_p.toFixed(4) : c.raw_p.toFixed(4)}</td>
              </tr>)}</tbody>
            </table></div>
          </>}
          {bench.prior_ablation && bench.prior_ablation.length > 0 && <>
            <h3>Asymmetric Safe-VoI ablation (prior=0.85)</h3>
            <div className="table-wrap"><table>
              <thead><tr><th>True P</th><th>Regime</th><th>EC2 cost</th><th>Safe-VoI cost</th><th>DP oracle</th><th>Incorrect</th></tr></thead>
              <tbody>{bench.prior_ablation.map(row => <tr key={row.regime}>
                <td>{row.true_prob.toFixed(2)}</td>
                <td>{row.regime}</td>
                <td>{row.ec2_mean_cost.toFixed(2)}</td>
                <td>{row.safe_voi_mean_cost.toFixed(2)}</td>
                <td>{row.dp_oracle_expected_cost !== undefined ? row.dp_oracle_expected_cost.toFixed(2) : '—'}</td>
                <td>{row.safe_voi_incorrect}</td>
              </tr>)}</tbody>
            </table></div>
          </>}
        </> : <p>{busy ? 'Loading benchmark results…' : 'No measurement file is available.'}</p>}
      </section>}
    </main>
  </div>
}
createRoot(document.getElementById('root')!).render(<App/>)
