export type Status = 'CERTIFIED_TRUE' | 'CERTIFIED_FALSE' | 'AMBIGUOUS' | 'UNKNOWN' | 'INCONSISTENT' | 'UNSUPPORTED'
export type Algorithm = 'exact' | 'exact_partial' | 'greedy' | 'symbolic' | 'blind'
export type Expression = [string, string, number]
export type Snapshot = {snapshot_id:string; scenario:string; event_ids:string[]; frontier:string[]; complete:boolean}
export type Replica = {replica_id:string; schema_version:number; online:boolean}
export type Event = {event_id:string; schema_version:number; ingestion_status:string; operation:string; payload:Record<string,number>; parent_event_ids:string[]}
export type Item = {evidence_id:string; label:string; cost:number; dependencies:string[]; available:boolean}
export type Scenario = {scenario:string; snapshot:Snapshot; replicas:Record<string,string>; events:Event[]; catalog:Item[]; contract_id:string; entity:string}
export type World = {state:Record<string,number>; variables:Record<string,number>}
export type Decision = {
  decision_id:string; status:Status; counterexamples:Record<string,World>; evidence_revision:string;
  solver_ms:number; engine:string; expression:Expression; snapshot_id:string; differing_variables:string[];
  events:string[]; evidence:string[]; reason:string|null;
}
export type Plan = {
  algorithm:Algorithm; status:string; selected:string[]; cost:number; verified:boolean; optimal:boolean;
  reason:string|null; evidence_revision:string; elapsed_ms?:number;
}
export type Replay = {reevaluated:{decision_id:string; previous:Status; current:Status; result:Decision}[]; examined:number}
export type Acquisition = {previous_revision:string; accepted:string[]; actual_bytes:number; simulated_ms:number; modeled_cost:number; status:string; failures:{evidence_id:string;reason:string}[]}
export type Metrics = {replicas_online:number; replicas_total:number; pending:number; events:number; actual_bytes:number; modeled_cost:number}
export type Benchmarks = {runs:number; engine:string; methods:{name:string; mean_cost:number; coverage:number; p50_ms:number; p95_ms:number; mean_bytes:number; incorrect:number}[]}

export async function api<T>(path:string, body?:unknown):Promise<T> {
  const response=await fetch(path, body===undefined ? {} : {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body),
  })
  const text=await response.text()
  let data:unknown=null
  if(text) {
    try { data=JSON.parse(text) } catch {
      if(!response.ok) throw new Error(text.slice(0,200) || `Request failed (${response.status})`)
      throw new Error(`Invalid JSON response (${response.status})`)
    }
  }
  if(!response.ok) {
    const message=data && typeof data==='object' && 'message' in data && typeof data.message==='string'
      ? data.message : `Request failed (${response.status})`
    throw new Error(message)
  }
  return data as T
}
