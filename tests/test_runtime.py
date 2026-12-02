"""Reserved runtime metadata and command-free Python package selection."""

import json
import os
import platform
import sys

import pytest

from envstack import config
from envstack.env import load_environ, resolve_environ
from envstack.wrapper import capture_output


@pytest.fixture
def runtime_stack(tmp_path, monkeypatch):
    monkeypatch.setenv("ENVPATH", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "ALLOW_COMMANDS", False)
    return tmp_path


@pytest.mark.parametrize("encrypt", [False, True])
def test_runtime_metadata_without_sources(runtime_stack, encrypt):
    env = load_environ("missing", encrypt=encrypt)
    expected = {
        "ENVSTACK_PLATFORM": platform.system().lower(),
        "ENVSTACK_ON_POSIX": "1" if os.name == "posix" else "0",
        "ENVSTACK_OS_NAME": os.name,
        "ENVSTACK_PYVERSION": "{}.{}".format(*sys.version_info[:2]),
    }
    for values in (env, resolve_environ(env)):
        assert {key: values[key] for key in expected} == expected
    assert "ENVSTACK_PYTHON_VERSION" not in env


@pytest.mark.parametrize("selected_platform", ["linux", "darwin", "windows"])
def test_runtime_overrides_stack_and_process(runtime_stack, monkeypatch, selected_platform):
    monkeypatch.setattr(sys, "version_info", (3, 10, 9))
    for key in config.RUNTIME_ENV_VARS:
        monkeypatch.setenv(key, "inherited")
    source = runtime_stack / "runtime.env"
    source.write_text(
        "all:\n"
        + "".join("  {}: stale\n".format(key) for key in config.RUNTIME_ENV_VARS)
        + "  PYVERSION: ${ENVSTACK_PYVERSION}\n"
        + "  PACKAGE_PATH: /tools/python${PYVERSION}/lib/python\n"
        + "  ENVSTACK_CUSTOM: preserved\n"
    )
    env = load_environ(str(source), platform=selected_platform)
    resolved = resolve_environ(env)
    assert resolved["ENVSTACK_PYVERSION"] == "3.10"
    assert resolved["PACKAGE_PATH"] == "/tools/python3.10/lib/python"
    assert resolved["ENVSTACK_PLATFORM"] == platform.system().lower()
    assert resolved["ENVSTACK_CUSTOM"] == "preserved"
    for key in config.RUNTIME_ENV_VARS:
        assert env[key] == resolved[key]
        assert isinstance(resolved[key], str)
        assert os.environ[key] == "inherited"


def test_runtime_available_for_dynamic_envpath(runtime_stack, monkeypatch):
    monkeypatch.setattr(sys, "version_info", (3, 10, 9))
    directory = runtime_stack / "3.10"
    directory.mkdir()
    (directory / "child.env").write_text("all:\n  FOUND: yes\n")
    (runtime_stack / "parent.env").write_text(
        'all:\n  ENVPATH: "${SEARCH_ROOT}/${ENVSTACK_PYVERSION}"\n'
    )
    monkeypatch.setenv("SEARCH_ROOT", str(runtime_stack))
    env = load_environ(["parent", "child"], ignore_missing=False)
    assert env["FOUND"] is True


@pytest.mark.parametrize("encrypt", [False, True])
def test_baked_metadata_is_recomputed(runtime_stack, monkeypatch, encrypt):
    monkeypatch.setattr(sys, "version_info", (3, 10, 9))
    source = runtime_stack / "runtime.env"
    source.write_text(
        "all:\n  ENVSTACK_PYVERSION: stale\n"
        "  PACKAGE_PATH: /tools/python${ENVSTACK_PYVERSION}\n"
        "linux:\n  ENVSTACK_OS_NAME: stale\n"
    )
    baked = runtime_stack / "baked.env"
    load_environ(str(source)).bake(str(baked), encrypt=encrypt)
    assert "ENVSTACK_PYVERSION:" not in baked.read_text()
    assert "ENVSTACK_OS_NAME:" not in baked.read_text()
    monkeypatch.setattr(sys, "version_info", (3, 11, 0))
    env = resolve_environ(load_environ(str(baked)))
    assert env["ENVSTACK_PYVERSION"] == "3.11"
    assert env["PACKAGE_PATH"] == "/tools/python3.11"


def test_subprocess_receives_runtime_metadata(runtime_stack):
    script = runtime_stack / "inspect_runtime.py"
    script.write_text(
        "import json, os\nprint(json.dumps({k: os.environ[k] for k in "
        + repr(sorted(config.RUNTIME_ENV_VARS))
        + "}))\n"
    )
    rc, out, err = capture_output('"{}" "{}"'.format(sys.executable, script), namespace="missing")
    assert rc == 0, err
    assert json.loads(out) == config.runtime_environ()


@pytest.mark.parametrize(
    "machine,expected",
    [
        ("AMD64", "x86_64"),
        ("x86_64", "x86_64"),
        ("aarch64", "arm64"),
        ("arm64", "arm64"),
        ("RISCV64", "riscv64"),
        ("", ""),
    ],
)
def test_architecture_normalization(runtime_stack, monkeypatch, machine, expected):
    monkeypatch.setattr(platform, "machine", lambda: machine)
    assert resolve_environ(load_environ("missing"))["ENVSTACK_ARCH"] == expected
