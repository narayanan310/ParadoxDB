# Assumptions

- A caller declares the event manifest complete within a bounded scope. The coordinator validates its causal closure and event hashes. Undiscovered remote writes require another snapshot.
- The warehouse model uses additive operations and applies nonnegativity to the resulting snapshot state. Local business rules that depend on intermediate event ordering require an extended model.
- Each legacy removal in the fixture affects a single category. Categories and rule-local alternatives come from the contract.
- Remote sources are honest in the modeled protocol. Simulated faults exercise evidence validation and quarantine. Source identifiers and content digests are application metadata.
- Costs are nonnegative abstract units. Modeled network latency and observed serialized bytes are measured separately. The simulator executes locally.
