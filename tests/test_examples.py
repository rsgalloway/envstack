"""Check example deployment destinations against their runtime stacks."""

from pathlib import Path

import pytest

from envstack import env as env_module
from envstack.env import load_environ, resolve_environ


@pytest.mark.parametrize(
    "system,machine,arch",
    [("Linux", "x86_64", "x86_64"), ("Windows", "AMD64", "x86_64"), ("Darwin", "aarch64", "arm64")],
)
@pytest.mark.parametrize("version", [(3, 10), (3, 11), (3, 12)])
def test_tools_runtime_paths(monkeypatch, system, machine, arch, version):
    from envstack import config

    root = Path(__file__).resolve().parents[1] / "examples" / "tools"
    monkeypatch.chdir(root)
    monkeypatch.setenv("ENVPATH", str(root))
    for key in ("ROOT", "ENV", "DEPLOY_ROOT", "TOOLS_ROOT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("TOOLS_ROOT", "/studio/custom-tools")
    monkeypatch.setenv("PYTHONPATH", "/existing/python")
    monkeypatch.setenv("PATH", "/existing/bin")
    monkeypatch.setattr(config, "ALLOW_COMMANDS", False)
    monkeypatch.setattr(config.platform, "system", lambda: system)
    monkeypatch.setattr(config.platform, "machine", lambda: machine)
    monkeypatch.setattr(config.sys, "version_info", version)
    platform = system.lower()
    monkeypatch.setattr(env_module, "seen_stacks", set())
    env = resolve_environ(load_environ("default", platform=platform))
    runtime = "/studio/custom-tools/{}/{}/python{}.{}".format(platform, arch, *version)
    separator = ";" if platform == "windows" else ":"
    assert env["PYTHONPATH"].split(separator) == [
        env["DEPLOY_ROOT"] + "/lib/python",
        "/studio/custom-tools/lib/python",
        runtime + "/lib/python",
        "/existing/python",
    ]
    assert env["PATH"].split(separator) == [
        env["DEPLOY_ROOT"] + "/bin",
        "/studio/custom-tools/bin",
        runtime + "/bin",
        "/existing/bin",
    ]
    assert env["ENVSTACK_ARCH"] == arch
    assert env[
        "TOOLS_RUNTIME_LIB_PATH"
    ] == "/studio/custom-tools/{}/{}/python{}.{}/lib/python".format(platform, arch, *version)

    assert not any(key.startswith("DISTMAN_") for key in env)


def test_tools_default_extends_base_example():
    root = Path(__file__).resolve().parents[1] / "examples"
    base = (root / "default/default.env").read_text()
    tools = (root / "tools/default.env").read_text()
    assert tools.replace("include: [tools]\n", "", 1) == base
