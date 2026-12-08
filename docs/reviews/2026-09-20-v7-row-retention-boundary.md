# V7 row-retention boundary — September 20, 2026

## Result

The post-freeze retention boundary is now implemented in
`nn_meta.v7.assembly.release_build_stores`.

It requires a complete receipt-verified assembly, verifies that the explicit
proposal and feature directories are the exact assembly parents, records a
file-level release intent with SHA-256 hashes and byte counts, then removes
only those two build stores. The factorized row shards, outcomes and lineage
remain under the assembly directory and `verify_assembly` continues to read
them after release. An interrupted deletion is recoverable from the intent
receipt; changed surviving files are rejected.

The focused assembly and proposal-store tests pass **14/14**. The assembly
test also reads a retained factorized shard after both build stores have been
released.

## Real pilot measurement

The current real AMT 1-minute pilot remains the only complete current-code
pilot. Its already-compacted stores occupy:

| Store | Bytes |
|---|---:|
| causal feature store | 499,250,275 |
| compact proposal store | 2,067,663 |
| total retained pre-row assembly | 501,317,938 (~478.2 MiB) |

This is a storage measurement, not final-row evidence: the pilot has no
completed option-tick assembly and it covers only the 1-minute timeframe.
The four-timeframe, one-security benchmark still requires dated option
captures and a completed assembly for the remaining timeframes.

## Gate interpretation

This closes the implementation/design portion of the retention boundary, but
does not close V7 item 7-2. Before a catalog restart, run one real security
through all four timeframes with final row materialization, record peak disk
and runtime, interrupt/resume at a sealed boundary, verify downstream fold
reads after release, and compare the measured retained footprint with the
100 GiB reserve and total-project budget.
