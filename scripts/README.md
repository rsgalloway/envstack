# Performance comparisons

Run the same benchmark harness against the working tree and a Git baseline:

```sh
python scripts/benchmark.py --baseline master --json /tmp/envstack-benchmark.json
```

Use the project's development environment so both revisions have their dependencies
available. `master` is this repository's default branch; `--baseline` also accepts
another local ref or commit SHA. The runner does not fetch remote refs, switch
branches, install dependencies, or modify the index. Candidate library edits in
the working tree are included; the baseline uses committed library files.

The script exports baseline `lib/` files into a temporary directory and launches
fresh Python workers using the same interpreter and dependencies for both sides.
It alternates baseline/candidate order between samples, reports median time per
load, and saves individual measurements and revision/environment metadata in JSON.
Process startup, fixture creation, and correctness assertions are outside the timer.
This measures library loading, not CLI startup or an installed package.

## Scenarios

- `cold_shared`: first load of a graph with 20 layers sharing one base.
- `warm_shared`: repeated loads of that graph with memoization kept warm.
- `uncached_shared`: repeated loads with memoization disabled, exposing discovery
  state that leaks between calls.
- `cold_deep` and `warm_deep`: first and cached loads of a 20-layer include chain.
- `collision`: correctness probe for a working-directory `base.env` followed by
  an application including the separate `base` namespace through `ENVPATH`.
- `envpath`: correctness probe for a stack prepending a dev directory, followed
  by an application that must discover the new dev default through its includes.

Every load checks fixture values and source count. A correctness failure marks
that revision/scenario `INVALID`, suppresses its timing comparison, and causes
exit status 1. Timing deltas are informational and do not fail the run. The
collision, updated-ENVPATH, and repeated uncached discovery probes fail on master; all pass with
this branch's fixes. These failures are reported rather than hidden by resetting
internal state between calls. This harness is not a replacement for the broader
correctness coverage in `tests/test_discovery.py` and `tests/test_envpath.py`.

Select scenarios and adjust sampling when investigating a particular cost:

```sh
python scripts/benchmark.py --baseline master --samples 7 --iterations 200 \
  --scenarios cold_shared warm_shared cold_deep warm_deep
```

Each sample starts a fresh worker. Cold loads run once per sample; warm and
uncached scenarios use `--iterations` loads per sample (default 100). The default
is five samples. Cold means an empty envstack memoization cache, not an empty OS
filesystem cache. Repeated uncached timings include file reads and YAML parsing.

Keep regression assertions and coarse time budgets in `tests/`. Use this script
for branch comparisons, reports, and a future GitHub Actions benchmark job. Choose
performance failure thresholds only after measuring runner variability.
