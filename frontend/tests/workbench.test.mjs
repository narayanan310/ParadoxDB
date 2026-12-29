import assert from 'node:assert/strict'
import test from 'node:test'
import { api } from '../.test-build/api.js'
import {
  benchmarkCoverage,
  classifyThreshold,
  decisionIdFor,
  formatExpression,
  gaugeGeometry,
  layoutEvidenceDag,
} from '../.test-build/logic.js'

test('classifyThreshold handles all operators accurately', () => {
  assert.equal(classifyThreshold(1500, 1580, '>=', 1450), 'CERTIFIED_TRUE')
  assert.equal(classifyThreshold(1500, 1580, '>=', 1550), 'AMBIGUOUS')
  assert.equal(classifyThreshold(1500, 1580, '>=', 1600), 'CERTIFIED_FALSE')
  assert.equal(classifyThreshold(100, 140, '<=', 140), 'CERTIFIED_TRUE')
  assert.equal(classifyThreshold(100, 140, '<=', 130), 'AMBIGUOUS')
  assert.equal(classifyThreshold(100, 140, '<=', 90), 'CERTIFIED_FALSE')
  assert.equal(classifyThreshold(6, 8, '>', 5), 'CERTIFIED_TRUE')
  assert.equal(classifyThreshold(6, 8, '>', 6), 'AMBIGUOUS')
  assert.equal(classifyThreshold(6, 8, '<', 9), 'CERTIFIED_TRUE')
  assert.equal(classifyThreshold(6, 8, '<', 6), 'CERTIFIED_FALSE')
  assert.equal(classifyThreshold(8, 8, '==', 8), 'CERTIFIED_TRUE')
  assert.equal(classifyThreshold(6, 8, '==', 7), 'AMBIGUOUS')
  assert.equal(classifyThreshold(6, 8, '==', 9), 'CERTIFIED_FALSE')
})

test('formatExpression and decisionIdFor produce safe generic labels', () => {
  assert.equal(formatExpression(['>=', 'merchant-acme.merchant_net', 1550]), 'merchant_net ≥ 1550')
  assert.equal(formatExpression(['<=', 'tax_withheld', 130]), 'tax_withheld ≤ 130')
  const id = decisionIdFor('abc123', ['>=', 'merchant-acme.merchant_net', 1550])
  assert.match(id, /^[A-Za-z0-9_/:@-]+$/)
})

test('gaugeGeometry keeps interval and threshold inside track bounds', () => {
  const g = gaugeGeometry(1400, 1700, 1500, 1580, 1550, 520, 30)
  assert.ok(g.intervalX >= g.trackX)
  assert.ok(g.intervalX + g.intervalW <= g.trackX + g.trackW)
  assert.ok(g.needleX > g.intervalX && g.needleX < g.intervalX + g.intervalW)
  const pt = gaugeGeometry(0, 10, 10, 10, 10, 520, 30)
  assert.ok(pt.intervalX >= pt.trackX)
  assert.ok(pt.intervalX + pt.intervalW <= pt.trackX + pt.trackW)
})

test('layoutEvidenceDag layers prerequisites and marks shared nodes', () => {
  const dag = layoutEvidenceDag([
    {evidence_id: 'manifest', label: 'Manifest', cost: 1, dependencies: [], available: true},
    {evidence_id: 'tier', label: 'Tier', cost: 2, dependencies: ['manifest'], available: true},
    {evidence_id: 'tax', label: 'Tax', cost: 2, dependencies: ['manifest'], available: true},
    {evidence_id: 'bulk', label: 'Bulk', cost: 7, dependencies: [], available: true},
  ])
  assert.ok(dag.sharedPrereqs.has('manifest'))
  assert.equal(dag.edges.length, 2)
  const manifest = dag.nodes.find(n => n.item.evidence_id === 'manifest')
  const tier = dag.nodes.find(n => n.item.evidence_id === 'tier')
  assert.ok(manifest && tier && tier.x > manifest.x)
})

test('benchmarkCoverage supports legacy and factorial schemas', () => {
  assert.equal(benchmarkCoverage({name: 'a', mean_cost: 1, coverage: 0.9, p50_ms: 1, p95_ms: 2, mean_bytes: 10, incorrect: 0}), 0.9)
  assert.equal(benchmarkCoverage({name: 'b', mean_cost: 1, per_decision_coverage: 0.857, p50_ms: 1, p95_ms: 2, mean_bytes: 10, incorrect: 0}), 0.857)
})

test('api parses JSON and surfaces structured backend errors', async () => {
  const origFetch = globalThis.fetch
  try {
    globalThis.fetch = async () => new Response(JSON.stringify({ok: true}), {status: 200})
    const ok = await api('/health')
    assert.deepEqual(ok, {ok: true})

    globalThis.fetch = async () => new Response(JSON.stringify({error: 'Invalid', message: 'Bad snapshot'}), {status: 422})
    await assert.rejects(() => api('/decisions/certify', {}), /Bad snapshot/)

    globalThis.fetch = async () => new Response('not-json', {status: 200})
    await assert.rejects(() => api('/health'), /Invalid JSON response/)
  } finally {
    globalThis.fetch = origFetch
  }
})
