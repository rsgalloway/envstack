<p align="left">
  <img src="docs/assets/envstack.png" alt="envstack logo" width="560">
</p>

envstack
========

[![PyPI](https://img.shields.io/pypi/v/envstack.svg)](https://pypi.org/project/envstack/)
[![CI](https://github.com/rsgalloway/envstack/actions/workflows/tests.yml/badge.svg)](https://github.com/rsgalloway/envstack/actions/workflows/tests.yml)
[![License](https://img.shields.io/badge/license-BSD--3--Clause-blue.svg)](LICENSE)

Environment variable composition and activation layer for tools and processes.

> envstack is what `.env` files wish they were when they grew up.

## Why envstack?

- Hierarchical environment composition
- Explicit precedence and overrides
- Late-bound environment activation
- Shared, policy-driven environments
- Inspectable and deterministic behavior

envstack environments are layered explicitly. Stack files identify what is being
configured, directories identify scope, and ordering determines precedence.

```mermaid
flowchart LR
  default[default.env] --> prod[prod.env]
  prod --> dev[dev.env]
  prod --> test[test.env]
```

Later layers override earlier ones within the resolved stack. Across
directories, `ENVPATH` ordering defines precedence: earlier paths win when the
same stack exists in multiple locations. Use `envstack -t VAR` to trace where a
value comes from. envstack focuses on **configuration and activation**, not dependency
resolution.

For the core concepts, see
[docs/index.md](https://github.com/rsgalloway/envstack/blob/master/docs/index.md).

## Installation

The easiest way to install:

```bash
pip install -U envstack
```

## Quickstart

Start by getting the latest
[default.env](https://github.com/rsgalloway/envstack/blob/master/examples/default/default.env) 
example file:

```bash
curl -o \
default.env \
https://raw.githubusercontent.com/rsgalloway/envstack/master/examples/default/default.env
```

Running `envstack` will launch a new shell session with the resolved environment:

```shell
$ envstack
🚀 Launching envstack shell... (CTRL+D or "exit" to quit)
(prod) ~$ echo $ENV
prod
```

To inspect selected raw values, use `envstack default -u PATH PYTHONPATH`.
Put stack names before `-u`, as with `-r`; omit variable names to show all values.

To inspect the unresolved environment (before variable expansion):

```bash
$ envstack -u
DEPLOY_ROOT=${ROOT}/${ENV}
ENV=prod
ENVPATH=${DEPLOY_ROOT}/env:${ENVPATH}
LOG_LEVEL=${LOG_LEVEL:=INFO}
PATH=${DEPLOY_ROOT}/bin:${PATH}
PS1=\[\e[32m\](${ENV})\[\e[0m\] \w\$ 
PYTHONPATH=${DEPLOY_ROOT}/lib/python:${PYTHONPATH}
ROOT=/mnt/pipe
STACK=default
```

```bash
$ envstack -r DEPLOY_ROOT
DEPLOY_ROOT=/mnt/pipe/prod
```

## How envstack finds environments

envstack discovers environment definitions via the `ENVPATH` environment variable.
`ENVPATH` is to envstack what `PATH` is to executables:

```bash
ENVPATH=/path/to/dev/env:/path/to/prod/env
```

`ENVPATH` ordering defines precedence. Earlier paths win when the same stack
exists in multiple locations, so a stack found in `/path/to/dev/env` overrides
the same stack found in `/path/to/prod/env`.

As a rule of thumb:

> Files identify stacks; directories identify scope; `ENVPATH` defines precedence.

## Converting `.env` files

Convert existing `.env` files to envstack by piping them into envstack:

```bash
cat .env | envstack --set -o out.env
```

`--set` accepts `KEY=VALUE` and `KEY:VALUE`; only the first delimiter separates
the name from its value, so URLs, Windows paths, and additional `=` characters
are preserved. Variable names must match `[A-Za-z_][A-Za-z0-9_]*`. A bare `KEY`
argument sets an empty value; repeated names use the last assignment.

With no arguments, or with `--set -`, input is read from stdin. Blank lines,
comment lines beginning with `#`, and lines without an assignment delimiter
are skipped. An optional `export` prefix and matching outer quotes around a
value are accepted. Inline `#` characters remain part of the value; stdin is
not evaluated as shell code. Invalid assignment names produce an error on
stderr (including the stdin line number) and exit status 2. Piped input with
no assignments also exits with status 2.

## Running Commands

To run any command line executable inside of an environment stack, where
`[COMMAND]` is the command to run:

```bash
$ envstack [STACK] -- [COMMAND]
```

For example:

```bash 
$ envstack -- echo {ENV}
prod
```

Example of injecting environment into a subprocess:

```bash
$ echo "console.log('Hello ' + process.env.ENV)" > index.js
$ node index.js 
Hello undefined
$ envstack -- node index.js 
Hello prod
```

## Secrets and encryption

envstack supports optional encryption of environment values when writing
environment files, allowing sensitive configuration to be safely stored,
committed, or distributed.

Encryption protects values **at rest** and integrates with environment stacks and
includes. envstack does not attempt to be a full secret management system.

See [docs/secrets.md](https://github.com/rsgalloway/envstack/blob/master/docs/secrets.md) for details.

## Documentation

- [Design & philosophy](https://github.com/rsgalloway/envstack/blob/master/docs/design.md)
- [Examples](https://github.com/rsgalloway/envstack/blob/master/docs/examples/README.md)
- [Wrappers](https://github.com/rsgalloway/envstack/blob/master/docs/examples/wrappers.md)
- [Tool comparisons](https://github.com/rsgalloway/envstack/blob/master/docs/comparison.md)
- [Secrets and encryption](https://github.com/rsgalloway/envstack/blob/master/docs/secrets.md)
- [FAQ & gotchas](https://github.com/rsgalloway/envstack/blob/master/docs/faq.md)
- [API docs](https://github.com/rsgalloway/envstack/blob/master/docs/api.md)
