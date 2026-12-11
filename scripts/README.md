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

The script exports baseline `lib/` files and copies the working-tree library
into sibling temporary directories, excluding existing bytecode. This keeps
library filesystem costs comparable, including CLI imports. It launches fresh
Python workers using the same interpreter and dependencies for both sides.
It alternates baseline/candidate order between samples, reports median time per
operation, and saves individual measurements and revision/environment metadata
in JSON. Fixture creation and correctness assertions are outside the timer.

## Example workloads

Both revisions use the **same working-tree example files**, copied into temporary
directories. Only machine-specific `ROOT` values are changed. These scenarios
use a controlled environment rather than inherited user overrides or paths.

| Prefix | Workload |
| --- | --- |
| `example_default` | `examples/default/default.env`: prod paths and variable defaults |
| `example_tools` | `examples/tools/default.env` including `tools.env`: shared pure-Python and platform/architecture/Python-specific paths |
| `example_dev` | `examples/default/dev.env` including default: dev paths ahead of prod |
| `example_project` | `examples/project/project.env` plus the default example and a temporary `demo.env`: project composition discovers a stack through the updated `ENVPATH` |

Each prefix has six operation suffixes:

- `cold_resolve`: first discovery, composition, and variable resolution.
- `warm_resolve`: repeated discovery and resolution with discovery caches warm.
- `cold_init`: first activation, including resolution, environment updates, and
  import-path replacement.
- `warm_init`: repeated activation with discovery caches warm.
- `revert`: restoration after activation; prerequisite activation is not timed.
- `cli`: a fresh Python process running the CLI's `-r` operation. This includes
  interpreter startup, library imports, argument parsing, resolution, and output
  capture. It bypasses the installed console-script shim and does not time shell
  startup or launching an external tool.

Library scenarios exclude process startup. Activation checks validate resolved
values, exact path precedence, `sys.path` identity, and restoration of the original
process environment and import paths. CLI checks validate resolved output.
Each activation is paired with a revert so repeated samples do not accumulate
paths or variables.

## Focused synthetic workloads

- `cold_shared`: first load of a graph with 20 layers sharing one base.
- `warm_shared`: repeated loads of that graph with memoization kept warm.
- `uncached_shared`: repeated loads with memoization disabled, exposing discovery
  state that leaks between calls.
- `cold_deep` and `warm_deep`: first and cached loads of a 20-layer include chain.
- `collision`: a working-directory `base.env` loaded directly, followed by an
  application including the `base` namespace through `ENVPATH`. A separate
  `shared/base.env` must also contribute its values.
- `envpath`: a stack prepending a dev directory, followed by an application that
  must discover the new dev default through its includes.
- `cold_init` and `warm_init`: first and cached activation of the shared graph.
- `revert`: restoration after a warm activation of that graph.

Synthetic activation scenarios use 20 old and 20 new `PYTHONPATH` entries, with
ten shared entries. They check fixture values, exact import-path ordering,
list identity, and restoration of the original environment. Discovery scenarios
check fixture values and source count.

## Sampling and interpretation

Select scenarios and adjust sampling when investigating a particular cost:

```sh
python scripts/benchmark.py --baseline master --samples 7 --iterations 200 \
  --scenarios example_default_warm_init example_tools_warm_init \
  example_dev_warm_init example_project_warm_init revert
```

Each sample starts a fresh worker. Cold, CLI, collision, and dynamic-ENVPATH
scenarios run once per sample. Warm, uncached, and revert scenarios use
`--iterations` operations per sample (default 100). The default is five samples.
Cold means an empty envstack memoization cache, not an empty OS filesystem cache.
Repeated uncached timings include file reads and YAML parsing.

A correctness failure marks that revision/scenario `INVALID`, suppresses its
timing comparison, and causes exit status 1. Timing deltas are informational and
do not fail the run. Check absolute costs as well as percentages, and repeat
unexpected changes before drawing conclusions. Measurements use local temporary
files; they do not simulate network-share latency, disk-cache eviction, or all
possible production environment sizes.

This harness complements the correctness suite; it does not measure concurrent
import safety. Deterministic tests in `tests/test_sys_path.py` cover that behavior,
while discovery edge cases are covered in `tests/test_discovery.py` and
`tests/test_envpath.py`. Command substitution and external tool execution are not
part of these benchmarks.

Keep regression assertions and coarse time budgets in `tests/`. Use this script
for branch comparisons, reports, and a future GitHub Actions benchmark job. Choose
performance failure thresholds only after measuring runner variability.
