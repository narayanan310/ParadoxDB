# Limitations

The prototype assumes one coordinator writer and bounded, declared manifests. It provides a simulated replica log and network. It models additive state changes over finite latent choices and Boolean decisions. Production authentication, Byzantine sources, general noncommutative merges, unrestricted schema inference, and autonomous transactions are outside this model.

The bounded reasoner and explicit pair generation reach a configured resource limit quickly as uncertainty grows. The evidence validator checks observations against the model before acceptance. If it cannot establish consistency, it quarantines the observation. The symbolic method has a worst-case exponential search space and needs a native Z3 run to establish observed scaling.

A partial transfer may leave a valid prefix committed. Retrying from the current revision avoids charging accepted prerequisites again. An interrupted process can lack a final acquisition receipt for its committed prefix. The append-only acquired records remain available for recovery. Multi-process synchronization and disk-backed high-throughput benchmarking were outside the local run.

The current experiments measure seeded warehouse fixtures on the finite engine and in-memory coordinator. They do not substantiate distributional generalization, algorithmic superiority against adaptive baselines, or system throughput. Browser layout could not be verified in this workspace's restricted environment.
