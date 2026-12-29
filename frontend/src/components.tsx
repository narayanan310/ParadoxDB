import { useMemo } from 'react'
import type { Bounds, Item, Operator, Status } from './api'
import { classifyThreshold, gaugeGeometry, layoutEvidenceDag } from './logic'

export const STATUS_LABELS: Record<Status, string> = {
  CERTIFIED_TRUE: 'Certified true',
  CERTIFIED_FALSE: 'Certified false',
  AMBIGUOUS: 'Ambiguous',
  INCONSISTENT: 'Inconsistent',
  UNSUPPORTED: 'Unsupported',
  UNKNOWN: 'Unknown',
}

export function Badge({status}: {status: Status}) {
  return <span className={`badge ${status.toLowerCase()}`}><i/>{STATUS_LABELS[status]}</span>
}

export function BoundaryGauge({
  label, min, max, bounds, op, threshold,
}: {
  label: string; min: number; max: number; bounds?: Bounds; op: Operator; threshold: number
}) {
  const width = 540
  const hasBounds = bounds?.status === 'BOUNDED' && bounds.min_val !== null && bounds.max_val !== null
  const lo = hasBounds ? bounds.min_val! : min
  const hi = hasBounds ? bounds.max_val! : max
  const geom = gaugeGeometry(min, max, lo, hi, threshold, width, 34)
  const preview = hasBounds ? classifyThreshold(lo, hi, op, threshold) : null
  const color = preview === 'CERTIFIED_TRUE' ? '#2d7a4f'
    : preview === 'CERTIFIED_FALSE' ? '#a63a31' : '#c27d0e'
  return <div className="gauge-wrap" aria-label={`Decision boundary gauge for ${label}`}>
    <div className="gauge-head">
      <span>{label} interval: {hasBounds ? <strong>[{lo}, {hi}]</strong> : <em>{bounds?.status ?? 'Loading…'}</em>}</span>
      {preview && <Badge status={preview}/>}
    </div>
    <svg viewBox={`0 0 ${width} 86`} className="gauge-svg" role="img" aria-label={`${label} uncertainty range`}>
      <rect x={geom.trackX} y={32} width={geom.trackW} height={14} rx={7} fill="#e6ece4"/>
      {hasBounds && <rect x={geom.intervalX} y={28} width={geom.intervalW} height={22} rx={7} fill={color} opacity={0.86}/>}
      <line x1={geom.needleX} x2={geom.needleX} y1={14} y2={62} stroke="#182522" strokeWidth={2.5} strokeDasharray="4 2"/>
      <circle cx={geom.needleX} cy={14} r={4.5} fill="#182522"/>
      <text x={geom.trackX} y={76} fontSize={11} fill="#5d6b63">{geom.domainLo}</text>
      <text x={geom.trackX + geom.trackW} y={76} fontSize={11} fill="#5d6b63" textAnchor="end">{geom.domainHi}</text>
      <text x={geom.needleX} y={76} fontSize={11} fontWeight={700} fill="#182522" textAnchor="middle">t={threshold}</text>
    </svg>
  </div>
}

export function EvidenceDag({
  items, selectedIds, nextStep, acquiredIds, quarantinedIds,
}: {
  items: Item[]; selectedIds: Set<string>; nextStep?: string | null;
  acquiredIds: Set<string>; quarantinedIds: Set<string>
}) {
  const layout = useMemo(() => layoutEvidenceDag(items), [items])
  if (!items.length) return <p className="muted">No evidence items registered for this snapshot yet.</p>
  return <div className="dag-wrap">
    <svg viewBox={`0 0 ${layout.width} ${layout.height}`} className="dag-svg" role="img" aria-label="Evidence prerequisite DAG">
      <defs>
        <marker id="dag-arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
          <path d="M0,0 L8,4 L0,8 Z" fill="#6b7f72"/>
        </marker>
      </defs>
      {layout.edges.map(edge => <line
        key={`${edge.from}->${edge.to}`}
        x1={edge.x1} y1={edge.y1} x2={edge.x2 - 2} y2={edge.y2}
        stroke={selectedIds.has(edge.to) ? '#234f3a' : '#9ab0a1'}
        strokeWidth={selectedIds.has(edge.to) ? 2.2 : 1.4}
        markerEnd="url(#dag-arrow)"
      />)}
      {layout.nodes.map(({item, x, y, w, h, isSharedPrereq}) => {
        const isNext = nextStep === item.evidence_id
        const isAcq = acquiredIds.has(item.evidence_id)
        const isQ = quarantinedIds.has(item.evidence_id)
        const isSel = selectedIds.has(item.evidence_id)
        const fill = isQ ? '#fae8e0' : isAcq ? '#e2f1e5' : isNext ? '#fff1cf' : isSel ? '#edf5ec' : '#ffffff'
        const stroke = isQ ? '#a63a31' : isNext ? '#c27d0e' : isAcq ? '#2d7a4f' : isSel ? '#234f3a' : '#c9d5c8'
        return <g key={item.evidence_id} transform={`translate(${x},${y})`}>
          <rect width={w} height={h} rx={9} fill={fill} stroke={stroke} strokeWidth={isNext || isSel ? 2.2 : 1.2}/>
          <text x={10} y={22} fontSize={11.5} fontWeight={700} fill="#1f302a">
            {item.evidence_id.slice(0, 22)}
          </text>
          <text x={10} y={40} fontSize={10.5} fill="#526258">
            cost {item.cost}{isSharedPrereq ? ' · shared' : ''}{!item.available ? ' · offline' : isQ ? ' · quarantine' : isAcq ? ' · acquired' : isNext ? ' · next' : ''}
          </text>
        </g>
      })}
    </svg>
  </div>
}
