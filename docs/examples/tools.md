# Tools and Runtime Activation

The stacks in [`examples/tools/`](https://github.com/rsgalloway/envstack/tree/master/examples/tools)
connect distman 0.9.0's `install` command to envstack 1.0.6 runtime metadata.
They expose pure-Python packages from a shared directory and native packages
from the active platform, architecture, and Python major.minor directory.
No embedded commands or `ALLOW_COMMANDS` setting are needed.

## Runtime Search Paths

`default.env` matches `examples/default/default.env`, with `include: [tools]`
added. It retains the platform roots, prompts, `ENVPATH`, and deployment-level
`bin` and `lib/python` paths. The included `tools.env` adds shared and
runtime-specific tool paths, using `${DEPLOY_ROOT}/tools` unless `TOOLS_ROOT`
is set:

```yaml
TOOLS_SHARED_LIB_PATH: ${TOOLS_ROOT}/lib/python
TOOLS_SHARED_BIN_PATH: ${TOOLS_ROOT}/bin
TOOLS_RUNTIME_LIB_PATH: ${TOOLS_ROOT}/${ENVSTACK_PLATFORM}/${ENVSTACK_ARCH}/python${ENVSTACK_PYVERSION}/lib/python
TOOLS_RUNTIME_BIN_PATH: ${TOOLS_ROOT}/${ENVSTACK_PLATFORM}/${ENVSTACK_ARCH}/python${ENVSTACK_PYVERSION}/bin
PYTHONPATH: ${TOOLS_SHARED_LIB_PATH}:${TOOLS_RUNTIME_LIB_PATH}:${PYTHONPATH}
PATH: ${TOOLS_SHARED_BIN_PATH}:${TOOLS_RUNTIME_BIN_PATH}:${PATH}
```

For `DEPLOY_ROOT=/studio/prod`, `TOOLS_ROOT=/studio/prod/tools`, and Linux
x86_64 Python 3.11, the layout is:

```text
/studio/prod/
  lib/python/                        # project libraries in this example
  bin/                               # deployment commands
  tools/
    lib/python/                      # shared pure-Python tool packages
    bin/                             # shared package commands
    linux/x86_64/python3.11/
      lib/python/                    # runtime-specific packages
      bin/                           # runtime-specific package commands
```

With no inherited `PYTHONPATH`, the default stack resolves it to:

```text
/studio/prod/lib/python:/studio/prod/tools/lib/python:/studio/prod/tools/linux/x86_64/python3.11/lib/python
```

Existing `PYTHONPATH` entries follow those three directories. `PATH` retains the
deployment bin, shared tools bin, runtime tools bin, and inherited entries.
Windows paths use semicolons. `ENVSTACK_ARCH` normalizes `AMD64` to `x86_64`
and `aarch64` to `arm64`, matching distman.

Run envstack and the application with the same interpreter and architecture.
Metadata describes the loading process; `--platform` selects YAML sections,
not a different runtime. These directories do not encode every ABI distinction;
use separate `TOOLS_ROOT` values for incompatible builds sharing the same
platform/architecture/major.minor, such as different Python implementations.

## Install and Launch

Use an environment with envstack 1.0.6 and distman 0.9.0 installed for the
intended Python interpreter. The tools paths match distman's default shared
and runtime-specific installation layout.

First edit the active platform's `ROOT` in
`examples/tools/default.env` to your writable deployment root. As in the base
example, those literal platform roots override shell `ROOT` values. `ENV` is
`prod`, and `DEPLOY_ROOT` is `${ROOT}/${ENV}`. From the repository root, in Bash:

```bash
export ENVPATH="$PWD/examples/tools"
# Use the tools directory beneath the configured deployment root.
unset TOOLS_ROOT

envstack -r TOOLS_RUNTIME_LIB_PATH PYTHONPATH PATH
envstack -- distman install packaging numpy --dryrun
envstack -- distman install packaging numpy
envstack -- python -c "import packaging, numpy; print(packaging.__file__); print(numpy.__file__)"
```

The first command only displays paths. Installation selects compatible wheels
for the active interpreter; a missing compatible wheel is an installation error.
The printed module paths should point to `${TOOLS_ROOT}/lib/python` and the
selected tools runtime directory.
Installation and application launch use the same stack; neither changes the
parent shell's search paths. A nonempty `TOOLS_ROOT` overrides the tools directory; the deployment root
is defined by the default stack.

In PowerShell, select the example after configuring its platform root:

```powershell
$env:ENVPATH = "$PWD/examples/tools"
Remove-Item Env:TOOLS_ROOT -ErrorAction SilentlyContinue
envstack -r TOOLS_RUNTIME_LIB_PATH PYTHONPATH PATH
envstack -- distman install packaging numpy --dryrun
envstack -- distman install packaging numpy
envstack -- python -c "import packaging, numpy; print(packaging.__file__); print(numpy.__file__)"
```

## Installation and Activation Responsibilities

These examples define activation paths only. Distman owns the installation
policy and target templates; no `distman.env` or `DISTMAN_*` settings are
provided here. Shared and runtime-specific tool paths match distman 0.9.0's
default layout. Projects own their `dist.json` destinations and can choose
`DEPLOY_ROOT`, `TOOLS_ROOT`, or other roots; this example also activates the
conventional `${DEPLOY_ROOT}/lib/python` directory.

`TOOLS_SHARED_*` and `TOOLS_RUNTIME_*` are concrete lookup paths. They do not
set distman's installation destinations. If you customize the installation
layout in distman, update these activation paths to match it.

For example, distman can select a different installation target while envstack
continues to describe the host runtime:

```bash
envstack -- distman install numpy --platform windows --arch x86_64 --python 3.11 --dryrun
```

Deploying Windows wheels from Linux does not make them importable on Linux.
On a matching target machine, the same activation stack selects its own runtime
directory. Baking preserves the metadata references and omits the injected
values so the baked stack remains portable.

## Installing Packages and Publishing the Configuration

Packages share the same tools directories, so no package-specific env files are
needed. Install the desired packages with distman, then launch through the default stack:

```bash
envstack -- distman install numpy Pillow OpenEXR --dryrun
envstack -- distman install numpy Pillow OpenEXR
envstack -- python -c "import numpy, OpenEXR; print(numpy.__file__); print(OpenEXR.__file__)"
```

This replaces the previous per-package/version staging layout. The old
`NUMPY_ROOT`, `PILLOW_ROOT`, `OPENEXR_ROOT`, and package-version variables no
longer select directories in these examples. Use `TOOLS_ROOT` to select a
complete deployment; configure separate roots for incompatible package sets.
Application stacks can include `default` for both deployment and tools paths.
Include `tools` alone when the application already supplies `DEPLOY_ROOT` or
`TOOLS_ROOT`. Add package-specific stacks only
when they provide additional configuration or distinct paths.

`dist.json` now publishes only the `.env` files. Package payloads are managed
by `distman install`, not by per-package staging targets. From `examples/tools`,
with `ENVPATH` pointing to that directory, preview and publish the configuration:

```bash
envstack -- dist --all --dryrun -t env
envstack -- dist --all -t env
```

Afterward, point `ENVPATH` at the deployment's `env` directory. If you customize
installation templates, keep the concrete paths in `tools.env` aligned with them.
See [Runtime context](../runtime-context.md) for metadata semantics and
[Variable expansion](../expansion.md) for include and self-reference behavior.
