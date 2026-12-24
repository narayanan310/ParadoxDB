# Implementation decisions

| Decision | Rationale |
|---|---|
| MongoDB for the main stack and SQLite for offline development | Keep coordinator documents durable while enabling functional tests on hosts without Docker. |
| Use Z3 for Boolean certification and the symbolic optimization master | Reuse the same SMT expressions for both worlds and use integer objectives with explicit proven bounds. |
| Use a heap-based topological order | Keep event and evidence graph validation deterministic with a small dependency footprint. |
| Keep dashboard dependency information in DOM rows | Make prerequisites, transfer outcomes and decision provenance readable at narrow widths. |
| Use evidence revisions as immutable maps | Evidence history can be reloaded after restart, and plans can reject stale acquisition requests. |
| Verify accepted facts incrementally | A transfer failure preserves a causally closed prefix and a solver failure stays visible. |
| Add an adaptive EC2 comparator | Measure whether superiority over simpler comparators survives a test designed to distinguish decision classes. |
