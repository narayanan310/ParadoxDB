import type { BenchmarkRow, Expression, Item, Operator } from './api'

const OP_SYMBOLS: Record<Operator, string> = {
  '>=': '≥',
  '<=': '≤',
  '>': '>',
  '<': '<',
  '==': '=',
}

export function formatExpression(expr: Expression): string {
  const [op, field, threshold] = expr
  const short = field.includes('.') ? field.split('.').slice(1).join('.') : field
  return `${short} ${OP_SYMBOLS[op] ?? op} ${threshold}`
}

export function decisionIdFor(scenario: string, expr: Expression): string {
  const opTag = {
    '>=': 'ge',
    '<=': 'le',
    '>': 'gt',
    '<': 'lt',
    '==': 'eq',
  }[expr[0]] ?? 'op'
  const fieldTag = expr[1].replace(/[^A-Za-z0-9_-]/g, '-')
  return `${scenario}-${fieldTag}-${opTag}-${expr[2]}`.slice(0, 150)
}

export function classifyThreshold(
  minVal: number,
  maxVal: number,
  op: Operator,
  threshold: number,
): 'CERTIFIED_TRUE' | 'CERTIFIED_FALSE' | 'AMBIGUOUS' {
  switch (op) {
    case '>=':
      if (minVal >= threshold) return 'CERTIFIED_TRUE'
      if (maxVal < threshold) return 'CERTIFIED_FALSE'
      return 'AMBIGUOUS'
    case '<=':
      if (maxVal <= threshold) return 'CERTIFIED_TRUE'
      if (minVal > threshold) return 'CERTIFIED_FALSE'
      return 'AMBIGUOUS'
    case '>':
      if (minVal > threshold) return 'CERTIFIED_TRUE'
      if (maxVal <= threshold) return 'CERTIFIED_FALSE'
      return 'AMBIGUOUS'
    case '<':
      if (maxVal < threshold) return 'CERTIFIED_TRUE'
      if (minVal >= threshold) return 'CERTIFIED_FALSE'
      return 'AMBIGUOUS'
    case '==':
      if (minVal === threshold && maxVal === threshold) return 'CERTIFIED_TRUE'
      if (threshold < minVal || threshold > maxVal) return 'CERTIFIED_FALSE'
      return 'AMBIGUOUS'
  }
}

export function gaugeGeometry(
  domainMin: number,
  domainMax: number,
  minVal: number,
  maxVal: number,
  threshold: number,
  width = 520,
  pad = 28,
) {
  const lo = Math.min(domainMin, minVal, threshold)
  const hi = Math.max(domainMax, maxVal, threshold, lo + 1)
  const span = hi - lo
  const inner = Math.max(40, width - pad * 2)
  const toX = (v: number) => pad + ((v - lo) / span) * inner
  const intervalStart = toX(minVal)
  const intervalEnd = toX(maxVal)
  const intervalW = Math.max(8, intervalEnd - intervalStart)
  const maxIntervalX = pad + inner - intervalW
  return {
    domainLo: lo,
    domainHi: hi,
    trackX: pad,
    trackW: inner,
    intervalX: Math.min(intervalStart, maxIntervalX),
    intervalW,
    needleX: toX(threshold),
  }
}

export type DagNode = {
  item: Item
  x: number
  y: number
  layer: number
  w: number
  h: number
  isSharedPrereq: boolean
}

export type DagEdge = {from: string; to: string; x1: number; y1: number; x2: number; y2: number}

export function layoutEvidenceDag(
  items: Item[],
  nodeW = 166,
  nodeH = 56,
  xGap = 54,
  yGap = 20,
): {nodes: DagNode[]; edges: DagEdge[]; sharedPrereqs: Set<string>; width: number; height: number} {
  const byId = new Map(items.map(item => [item.evidence_id, item]))
  const dependents = new Map<string, number>()
  for (const item of items) {
    for (const dep of item.dependencies) {
      dependents.set(dep, (dependents.get(dep) ?? 0) + 1)
    }
  }
  const sharedPrereqs = new Set<string>()
  for (const [id, count] of dependents.entries()) {
    if (count > 1) sharedPrereqs.add(id)
  }
  const depthMemo = new Map<string, number>()
  const depthOf = (id: string, visiting = new Set<string>()): number => {
    if (depthMemo.has(id)) return depthMemo.get(id)!
    if (visiting.has(id)) return 0
    visiting.add(id)
    const item = byId.get(id)
    const deps = item ? item.dependencies.filter(dep => byId.has(dep)) : []
    const d = deps.length === 0 ? 0 : 1 + Math.max(...deps.map(dep => depthOf(dep, visiting)))
    depthMemo.set(id, d)
    return d
  }
  const layers = new Map<number, Item[]>()
  for (const item of items) {
    const layer = depthOf(item.evidence_id)
    const bucket = layers.get(layer) ?? []
    bucket.push(item)
    layers.set(layer, bucket)
  }
  const sortedLayers = Array.from(layers.keys()).sort((a, b) => a - b)
  const maxRows = Math.max(1, ...Array.from(layers.values()).map(col => col.length))
  const padX = 16
  const padY = 16
  const width = padX * 2 + Math.max(1, sortedLayers.length) * nodeW + Math.max(0, sortedLayers.length - 1) * xGap
  const height = padY * 2 + maxRows * nodeH + Math.max(0, maxRows - 1) * yGap
  const nodes: DagNode[] = []
  const pos = new Map<string, DagNode>()
  for (const layer of sortedLayers) {
    const col = (layers.get(layer) ?? []).slice().sort((a, b) => a.evidence_id.localeCompare(b.evidence_id))
    const colHeight = col.length * nodeH + Math.max(0, col.length - 1) * yGap
    const startY = (height - colHeight) / 2
    col.forEach((item, idx) => {
      const node: DagNode = {
        item,
        layer,
        x: padX + layer * (nodeW + xGap),
        y: startY + idx * (nodeH + yGap),
        w: nodeW,
        h: nodeH,
        isSharedPrereq: sharedPrereqs.has(item.evidence_id),
      }
      nodes.push(node)
      pos.set(item.evidence_id, node)
    })
  }
  const edges: DagEdge[] = []
  for (const item of items) {
    const to = pos.get(item.evidence_id)
    if (!to) continue
    for (const dep of item.dependencies) {
      const from = pos.get(dep)
      if (!from) continue
      edges.push({
        from: dep,
        to: item.evidence_id,
        x1: from.x + from.w,
        y1: from.y + from.h / 2,
        x2: to.x,
        y2: to.y + to.h / 2,
      })
    }
  }
  return {nodes, edges, sharedPrereqs, width, height}
}

export function benchmarkCoverage(row: BenchmarkRow): number {
  return row.coverage ?? row.per_decision_coverage ?? 0
}
