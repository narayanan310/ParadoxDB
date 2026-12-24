import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { api } from './api'
import type { Acquisition, Algorithm, Benchmarks, Decision, Event, Expression, Item, Metrics, Plan, Replay, Replica, Scenario, Snapshot, Status } from './api'
import './styles.css'

const pages = [
  ['◈','Decision Lab'], ['⇄','Replica Simulator'], ['◇','Schema Evolution'],
  ['⌘','Evidence & Replay'], ['▤','Benchmarks'],
] as const
type Page = typeof pages[number][1]
const labels: Record<Status,string> = {
  CERTIFIED_TRUE:'Certified true', CERTIFIED_FALSE:'Certified false', AMBIGUOUS:'Ambiguous',
  INCONSISTENT:'Inconsistent', UNSUPPORTED:'Unsupported', UNKNOWN:'Unknown',
}
const algorithms: Algorithm[] = ['exact','exact_partial','greedy','symbolic','blind']
const descriptions: Record<Page,string> = {
  'Decision Lab':'Test which inventory decisions hold across every valid interpretation.',
  'Replica Simulator':'Queue operations offline, reconnect replicas and capture a causal snapshot.',
  'Schema Evolution':'Inspect how a legacy inventory decrement maps to modern category counts.',
  'Evidence & Replay':'Compare acquisition strategies and trace decisions back to their inputs.',
  'Benchmarks':'Compare measured cost, coverage and latency on seeded synthetic workloads.',
}

function Badge({status}:{status:Status}) {
  return <span className={`badge ${status.toLowerCase()}`}><i/>{labels[status]}</span>
}
function App() {
  const [page,setPage] = useState<Page>('Decision Lab')
  const [scenario,setScenario] = useState<Scenario>()
  const [snapshot,setSnapshot] = useState<Snapshot>()
  const [decisions,setDecisions] = useState<Decision[]>([])
  const [plans,setPlans] = useState<Plan[]>([])
  const [algorithm,setAlgorithm] = useState<Algorithm>('exact')
  const [health,setHealth] = useState<{engine:string;storage:string}>()
  const [metrics,setMetrics] = useState<Metrics>()
  const [replicas,setReplicas] = useState<Replica[]>([])
  const [events,setEvents] = useState<Event[]>([])
  const [queue,setQueue] = useState<Event[]>([])
  const [catalog,setCatalog] = useState<Item[]>([])
  const [bench,setBench] = useState<Benchmarks>()
  const [acquisition,setAcquisition] = useState<Acquisition>()
  const [acquiredIds,setAcquiredIds] = useState<string[]>([])
  const [replay,setReplay] = useState<Replay>()
  const [trace,setTrace] = useState<{history:Decision[];dependencies:{token:string}[]}>()
  const [quantity,setQuantity] = useState(7)
  const [units,setUnits] = useState(1)
  const [fault,setFault] = useState('none')
  const [activeQuantity,setActiveQuantity] = useState(7)
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const [notice,setNotice] = useState('')
  const [started,setStarted] = useState(false)
  const [symbolicModel,setSymbolicModel] = useState<unknown>()
  const world = decisions.find(decision => decision.expression[2] === activeQuantity)
  const plan = plans.find(item=>item.algorithm===algorithm)
  const ambiguous = decisions.filter(decision=>decision.status==='AMBIGUOUS').length
  const certified = decisions.filter(decision=>decision.status.startsWith('CERTIFIED')).length

  async function doWork(action:()=>Promise<void>) {
    setBusy(true); setError('')
    try { await action() } catch(err) { setError(err instanceof Error ? err.message : String(err)) }
    finally { setBusy(false) }
  }

  function expression(amount:number):Expression {
    return ['>=','sellable',amount]
  }

  async function certify(context:Snapshot, amounts:number[]) {
    const results=await Promise.all(amounts.map(amount=>api<Decision>('/decisions/certify',{
      snapshot_id:context.snapshot_id, decision_id:`${context.scenario}-order-${amount}`,
      expression:expression(amount),
    })))
    return results
  }

  async function planFor(context:Snapshot, records:Decision[], choices:Algorithm[]) {
    return await Promise.all(choices.map(method=>api<Plan>('/evidence/plan',{
      snapshot_id:context.snapshot_id, expressions:records.map(record=>record.expression),algorithm:method,
    })))
  }

  async function refresh(context:Snapshot) {
    const query=`?scenario=${context.scenario}`
    const [activity, nodes, ledger, evidence] = await Promise.all([
      api<Metrics>(`/metrics${query}&snapshot_id=${context.snapshot_id}`),
      api<Replica[]>(`/replicas${query}`), api<Event[]>(`/events${query}`),
      api<Item[]>(`/evidence/catalog?snapshot_id=${context.snapshot_id}`),
    ])
    const delivered = new Set(ledger.map(event=>event.event_id))
    setQueue(current=>current.filter(event=>!delivered.has(event.event_id)))
    setMetrics(activity);setReplicas(nodes);setEvents(ledger);setCatalog(evidence)
  }

  async function seed(mode='none') {
    const instance=await api<Scenario>('/simulator/scenarios',{
      availability:mode!=='offline', fault:['none','offline'].includes(mode)?null:mode,
    })
    setScenario(instance);setSnapshot(instance.snapshot);setAlgorithm('exact');setTrace(undefined)
    setQueue([]);setCatalog([]);setReplay(undefined);setAcquisition(undefined);setAcquiredIds([]);setPlans([]);setDecisions([]);setSymbolicModel(undefined)
    setQuantity(7);setActiveQuantity(7)
    const results=await certify(instance.snapshot,[5,7,9])
    setDecisions(results)
    setPlans(await planFor(instance.snapshot,results,['exact']))
    await refresh(instance.snapshot)
    setNotice('')
  }

  useEffect(()=>{
    if(started)return
    setStarted(true)
    void doWork(async()=>{
      const state=await api<{engine:string;storage:string}>('/health');setHealth(state)
      await seed()
    })
  },[started])

  async function addDecision(event:React.FormEvent) {
    event.preventDefault()
    if(!snapshot)return
    await doWork(async()=>{
      const [record]=await certify(snapshot,[quantity])
      const results=decisions.filter(decision=>decision.decision_id!==record.decision_id).concat(record)
        .sort((a,b)=>a.expression[2]-b.expression[2])
      setDecisions(results);setActiveQuantity(quantity);setPlans(await planFor(snapshot,results,[algorithm]))
    })
  }

  async function acquire() {
    if(!snapshot||!plan?.selected.length)return
    await doWork(async()=>{
      const report=await api<Acquisition>('/evidence/acquire',{
        snapshot_id:snapshot.snapshot_id, selected:plan.selected, revision_id:plan.evidence_revision,
      })
      setAcquisition(report);setSymbolicModel(undefined)
      setAcquiredIds(current=>Array.from(new Set([...current,...report.accepted])))
      const result=await api<Replay>('/replay',{
        snapshot_id:snapshot.snapshot_id, previous_revision:report.previous_revision,
      })
      setReplay(result)
      const results=decisions.map(old=>result.reevaluated.find(row=>row.decision_id===old.decision_id)?.result||old)
      setDecisions(results)
      setPlans(await planFor(snapshot,results,[algorithm]))
      await refresh(snapshot)
      setNotice(report.accepted.length ? `Acquired ${report.accepted.length} evidence records.` : 'No new evidence was accepted.')
    })
  }

  async function toggleReplica(replica:Replica) {
    if(!snapshot)return
    await doWork(async()=>{
      await api(`/replicas/${replica.replica_id}/${replica.online?'disconnect':'reconnect?reverse=true'}`,{})
      await refresh(snapshot)
      setPlans(await planFor(snapshot,decisions,[algorithm]))
    })
  }

  async function queueRemoval(event:React.FormEvent) {
    event.preventDefault()
    if(!snapshot||!scenario)return
    await doWork(async()=>{
      const record=await api<Event>(`/replicas/${scenario.replicas.legacy}/operations`,{
        entity_id:scenario.entity, operation:'remove', payload:{units}, contract_id:scenario.contract_id,
        parents:snapshot.frontier,
      })
      if(record.ingestion_status==='OFFLINE')setQueue(current=>[...current,record])
      await refresh(snapshot)
      setNotice(record.ingestion_status==='OFFLINE'?'Legacy operation queued on the offline replica.':'Legacy operation delivered.')
    })
  }

  async function capture() {
    if(!snapshot||!scenario)return
    await doWork(async()=>{
      const next=await api<Snapshot>('/snapshots',{
        scenario:scenario.scenario, contract_id:scenario.contract_id, entity_scope:[scenario.entity],
        event_ids:events.map(event=>event.event_id),
        manifest_complete:!queue.length && events.every(event=>event.ingestion_status==='READY'),
      })
      setSnapshot(next);setAcquisition(undefined);setAcquiredIds([]);setReplay(undefined);setTrace(undefined);setSymbolicModel(undefined)
      const amounts=decisions.length?decisions.map(item=>item.expression[2]):[5,7,9]
      const results=await certify(next,amounts);setDecisions(results)
      setPlans(await planFor(next,results,[algorithm]))
      await refresh(next)
      setNotice(next.complete?'Captured a complete event manifest.':'Captured an incomplete event manifest.')
      setPage('Decision Lab')
    })
  }

  function go(next:Page) {
    setPage(next);setNotice('')
    if(next==='Benchmarks'&&!bench)void doWork(async()=>setBench(await api<Benchmarks>('/benchmarks')))
  }

  async function choose(method:Algorithm) {
    if(!snapshot)return
    setAlgorithm(method)
    if(plans.some(item=>item.algorithm===method))return
    await doWork(async()=>{
      const rows=await planFor(snapshot,decisions,[method]);setPlans(current=>[...current,...rows])
    })
  }

  const overview = <div className="stats">
    <div><span>Replicas online</span><strong>{metrics ? `${metrics.replicas_online} / ${metrics.replicas_total}` : '—'}</strong></div>
    <div><span>Certified decisions</span><strong>{certified}</strong></div>
    <div><span>Ambiguous decisions</span><strong>{ambiguous}</strong></div>
    <div><span>Evidence transferred</span><strong>{metrics?.actual_bytes ?? 0}<small> bytes</small></strong></div>
  </div>

  const evidence = <section className="panel evidence">
    <div className="panel-head"><div><h2>Evidence optimizer</h2><p>Acquire the observations that distinguish decision outcomes.</p></div>
      <select aria-label="Optimization algorithm" disabled={busy} value={algorithm} onChange={event=>void choose(event.target.value as Algorithm)}>
        {algorithms.map(method=><option key={method} value={method}>{method==='blind'?'Dependency-blind':method==='exact_partial'?'CES-Exact (partial)':`CES-${method[0].toUpperCase()}${method.slice(1)}`}</option>)}
      </select></div>
    {plan&&<div className="plan-summary">
      <strong>{plan.status==='VERIFIED'?(plan.selected.length?'Verified acquisition plan':'Decision vector resolved'):plan.status}</strong>
      <span>{plan.cost} cost units · {plan.selected.length} records</span>
    </div>}
    {plan?.reason&&<p className="muted">{plan.reason}</p>}
    {catalog.map(item=><div className="evidence-row" key={item.evidence_id}>
      <span className={`node ${plan?.selected.includes(item.evidence_id)?'picked':''}`}>◇</span>
      <div><strong>{item.label}</strong><small>{item.dependencies.length?`Requires ${item.dependencies.join(', ')}`:'Independent observation'}</small></div>
      <span>{item.cost} units</span>
      <span className={`tag ${plan?.selected.includes(item.evidence_id)?'picked':''}`}>{plan?.selected.includes(item.evidence_id)?'Selected':acquiredIds.includes(item.evidence_id)?'Acquired':item.available?'—':'Unavailable'}</span>
    </div>)}
    <button className="primary" disabled={busy||!plan?.selected.length} onClick={()=>void acquire()}>Acquire &amp; recertify <span>↗</span></button>
    {acquisition&&<div className="acquisition"><strong>{acquisition.status}</strong> · {acquisition.actual_bytes} bytes · {acquisition.simulated_ms.toFixed(1)} ms simulated
      {acquisition.failures.map(item=><p key={item.evidence_id}>{item.evidence_id} · {item.reason}</p>)}</div>}
  </section>

  return <div className="shell">
    <aside className="sidebar">
      <div className="brand"><span className="brand-mark">◈</span><div>ParadoxDB<small>Semantic reconciliation</small></div></div>
      <nav aria-label="Workspace">{pages.map(([icon,title])=><button key={title} className={page===title?'active':''}
        onClick={()=>go(title)} aria-current={page===title?'page':undefined}><span>{icon}</span>{title}</button>)}</nav>
      <div className="sidebar-foot"><span className="indicator"/><div>Local coordinator<small>{health?`${health.storage} · ${health.engine==='z3'?'Z3':'Finite engine'}`:'Connecting'}</small></div></div>
    </aside>
    <main>
      <header className="header"><div><div className="eyebrow">PARADOXDB / WAREHOUSE</div><h1>{page}</h1><p>{descriptions[page]}</p></div>
        <div className="header-actions"><label className="sr" htmlFor="fault">Scenario mode</label><select id="fault" value={fault} onChange={e=>setFault(e.target.value)}>
          <option value="none">Baseline scenario</option><option value="offline">Scanner offline</option><option value="partial">Interrupted transfer</option>
          <option value="stale">Stale receipt</option><option value="corrupt">Corrupted digest</option>
          <option value="invalid_domain">Invalid domain</option><option value="malformed">Malformed payload</option>
          <option value="conflict">Conflicting receipt (in-domain)</option>
        </select><button disabled={busy} onClick={()=>void doWork(()=>seed(fault))}>Reset demo</button></div>
      </header>
      {error&&<div role="alert" className="alert">{error}</div>}
      {notice&&<div role="status" className="notice">{notice}</div>}
      {!snapshot&&!error&&<p className="muted">Loading the warehouse scenario…</p>}
      {page==='Decision Lab'&&snapshot&&<>
        {overview}
        <div className="split">
          <section className="panel"><div className="panel-head"><div><h2>Order eligibility</h2><p>Sellable inventory compared with an order quantity.</p></div></div>
            <form className="inline-form" onSubmit={addDecision}><label htmlFor="quantity">Order units</label>
              <input id="quantity" type="number" min="1" max="1000000" value={quantity} onChange={e=>setQuantity(Number(e.target.value))} required/>
              <button className="primary" disabled={busy}>Certify decision</button>
            </form>
            <div className="decisions">{decisions.map(record=><button key={record.decision_id} className={activeQuantity===record.expression[2]?'selected':''}
              onClick={()=>setActiveQuantity(record.expression[2])}><span>{record.expression[2]} units</span><Badge status={record.status}/></button>)}</div>
            <div className="footnote">Snapshot <code>{snapshot.snapshot_id.slice(0,12)}</code> · {snapshot.complete?'Complete manifest':'Incomplete manifest'}</div>
          </section>
          <section className="panel"><div className="panel-head"><div><h2>Possible worlds</h2><p>{world?`Evidence revision ${world.evidence_revision.slice(0,10)}`:'Select an order decision.'}</p></div></div>
            {world&&Object.keys(world.counterexamples).length>0?<><div className="worlds">
              {Object.entries(world.counterexamples).map(([outcome,witness])=><article key={outcome} className={outcome==='true'?'world allow':'world deny'}>
                <span>{outcome==='true'?'ORDER ELIGIBLE':'ORDER INELIGIBLE'}</span>
                <strong>{witness.state['warehouse-a.sellable']}</strong><small>sellable units</small>
                <div>{witness.state['warehouse-a.damaged']} damaged · {witness.state['warehouse-a.total']} total</div>
              </article>)}</div><div className="footnote">Two solver witnesses · {world.differing_variables.length} differing variable{world.differing_variables.length===1?'':'s'}</div></>:
              <div className="empty">{world?.reason||(world?.status.startsWith('CERTIFIED')?'Every valid interpretation yields the same result.':'No conflicting witnesses for this result.')}</div>}
            <details className="constraint-box" onToggle={event=>{
              if(event.currentTarget.open&&!symbolicModel)void doWork(async()=>setSymbolicModel(await api(`/snapshots/${snapshot.snapshot_id}/model`)))
            }}><summary>Symbolic constraints</summary>{symbolicModel ? <pre>{JSON.stringify(symbolicModel,null,2)}</pre> : <p>Loading model…</p>}</details>
          </section>
        </div>{evidence}
      </>}
      {page==='Replica Simulator'&&snapshot&&<>{overview}<div className="split">
        <section className="panel"><h2>Replica connections</h2>{replicas.map(node=><div className="evidence-row" key={node.replica_id}>
          <span className={`node ${node.online?'picked':''}`}>●</span><div><strong>{node.replica_id.split('-').at(-1)}</strong><small>Schema V{node.schema_version} · {node.online?'Online':'Offline'}</small></div>
          <button disabled={busy} onClick={()=>void toggleReplica(node)}>{node.online?'Disconnect':'Reconnect'}</button></div>)}
          <form className="inline-form" onSubmit={queueRemoval}><label htmlFor="units">Remove units</label>
            <input id="units" type="number" min="1" max="100" value={units} onChange={e=>setUnits(Number(e.target.value))} required/>
            <button disabled={busy}>Emit legacy update</button></form>
        </section>
        <section className="panel"><h2>Operation ledger</h2>
          {[...events,...queue].map(event=><div key={event.event_id} className="event"><strong>V{event.schema_version} {event.operation}</strong><code>{JSON.stringify(event.payload)}</code>
            <small>{event.event_id} · {event.ingestion_status}</small>{event.parent_event_ids.length>0&&<small>Parents · {event.parent_event_ids.join(', ')}</small>}</div>)}
          <button className="primary" disabled={busy} onClick={()=>void capture()}>Capture snapshot ↗</button>
        </section></div></>}
      {page==='Schema Evolution'&&<><div className="split">
        <section className="panel"><h2>V1 · Legacy document</h2><pre>{JSON.stringify({total:10},null,2)}</pre><p>Remove records carry a unit count. The category is unknown.</p></section>
        <section className="panel"><h2>V2 · Modern document</h2><pre>{JSON.stringify({sellable:8,damaged:2},null,2)}</pre><p>Remove records carry a unit count and an explicit category.</p></section>
      </div><section className="panel"><h2>Warehouse semantic contract</h2><div className="mapping">
        <div><strong>V1 remove 2</strong><small>Category domain {'{0, 1}'}</small></div><span aria-hidden="true">→</span>
        <div><strong>0 · 6 sellable / 2 damaged</strong><strong>1 · 8 sellable / 0 damaged</strong></div></div>
        <pre>{'total = sellable + damaged\nsellable ≥ 0\ndamaged ≥ 0'}</pre>
        <p>The fixture assigns an entire removal to one category.</p></section></>}
      {page==='Evidence & Replay'&&snapshot&&<>{evidence}<div className="split">
        <section className="panel"><div className="panel-head"><h2>Algorithm comparison</h2>
          <button disabled={busy} onClick={()=>void doWork(async()=>setPlans(await planFor(snapshot,decisions,algorithms)))}>Run comparison</button></div>
          <div className="table-wrap"><table><thead><tr><th>Method</th><th>Status</th><th>Cost</th></tr></thead><tbody>
            {plans.map(row=><tr key={row.algorithm}><td>{row.algorithm}</td><td title={row.reason||undefined}>{row.status}</td><td>{row.cost}</td></tr>)}
          </tbody></table></div>
        </section>
        <section className="panel"><h2>Selective replay</h2>{replay?<><p>{replay.reevaluated.length} of {replay.examined} decisions reevaluated.</p>
          {replay.reevaluated.map(row=><div className="event" key={row.decision_id}><strong>{row.result.expression[2]} units</strong> · {labels[row.previous]} → {labels[row.current]}<small>{row.decision_id}</small></div>)}</>:<p>Acquire evidence to see the revision history.</p>}
          <h3>Decision provenance</h3><div className="button-list">{decisions.map(record=><button key={record.decision_id} disabled={busy}
            onClick={()=>void doWork(async()=>setTrace(await api(`/provenance/${record.decision_id}`)))}>{record.expression[2]} units</button>)}</div>
          {trace&&<div className="event">{trace.history.map((row,index)=><small key={index}>{row.snapshot_id.slice(0,8)} · {row.evidence_revision.slice(0,8)} · {labels[row.status]}</small>)}
            {[...new Set(trace.dependencies.map(link=>link.token))].map(token=><code key={token}>{token}</code>)}</div>}
        </section></div></>}
      {page==='Benchmarks'&&<section className="panel"><h2>Seeded evaluation</h2>
        {bench?.runs?<><p>{bench.runs} workload instances · {bench.engine} certification engine</p>
          <div className="benchmark-bars" aria-label="Acquisition cost by method">
            <h3>Mean modeled cost</h3>{bench.methods.filter(row=>['eager','blind','ec2','greedy','independent','exact','exact_partial','symbolic','ces_adaptive','ces_adaptive_exact'].includes(row.name))
              .map(row=><div className="benchmark-bar" key={row.name}><span>{row.name}</span>
                <meter min={0} max={Math.max(1,...bench.methods.map(method=>method.mean_cost))} value={row.mean_cost}
                  aria-label={`${row.name} mean modeled cost`}/><strong>{row.mean_cost.toFixed(2)}</strong></div>)}
          </div>
          <div className="table-wrap"><table><thead><tr><th>Method</th><th>Coverage</th><th>Mean cost</th><th>Mean bytes</th><th>Median ms</th><th>P95 ms</th><th>Incorrect</th></tr></thead>
          <tbody>{bench.methods.map(row=><tr key={row.name}><td>{row.name}</td><td>{(row.coverage*100).toFixed(1)}%</td>
            <td>{row.mean_cost.toFixed(2)}</td><td>{row.mean_bytes.toFixed(0)}</td><td>{row.p50_ms.toFixed(2)}</td>
            <td>{row.p95_ms.toFixed(2)}</td><td>{row.incorrect}</td></tr>)}</tbody></table></div></>:
          <p>{busy?'Loading benchmark results…':'No measurement file is available.'}</p>}
      </section>}
    </main>
  </div>
}
createRoot(document.getElementById('root')!).render(<App/>)
