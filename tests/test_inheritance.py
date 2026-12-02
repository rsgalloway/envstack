"""Regression coverage for self-reference accumulation (issue #140)."""

import os

import pytest
import yaml

from envstack import env as env_module
from envstack.env import load_environ, resolve_environ


@pytest.fixture
def stacks(tmp_path, monkeypatch):
    monkeypatch.setenv("ENVPATH", str(tmp_path))
    monkeypatch.setattr(env_module, "seen_stacks", set())

    def write(name, values, includes=()):
        data = {"include": list(includes)}
        for platform in ("linux", "darwin", "windows"):
            data[platform] = {
                k: v.replace("PLATFORM", platform) if isinstance(v, str) else v
                for k, v in values.items()
            }
        (tmp_path / (name + ".env")).write_text(yaml.safe_dump(data, sort_keys=False))

    write("default", {"PYTHONPATH": "/base:${PYTHONPATH}"})
    write(
        "toola",
        {"PYTHONPATH": "${PYTHONPATH}:${TOOLA_ROOT}/PLATFORM", "TOOLA_ROOT": "/toola"},
        ["default"],
    )
    write("toolb", {"PYTHONPATH": "${PYTHONPATH}:/toolb/PLATFORM"}, ["default"])
    write("app_two", {"X": 1, "ALIAS": "${PYTHONPATH}"}, ["toola", "toolb"])
    write("app_set", {"PYTHONPATH": "${PYTHONPATH}:/app"}, ["toola"])
    return tmp_path, write


@pytest.fixture
def path_separator():
    return os.pathsep


@pytest.mark.parametrize("platform", ["linux", "darwin", "windows"])
@pytest.mark.parametrize("shell", [None, "", "ORIG"])
@pytest.mark.parametrize(
    "names,tools",
    [
        ("toola", ["toola"]),
        ("app_two", ["toola", "toolb"]),
        ("app_set", ["toola", "app"]),
        (["toola", "toolb"], ["toola", "toolb"]),
    ],
)
def test_accumulation(stacks, monkeypatch, platform, shell, names, tools):
    path_separator = ";" if platform == "windows" else ":"
    root, _ = stacks
    if shell is None:
        monkeypatch.delenv("PYTHONPATH", raising=False)
    else:
        monkeypatch.setenv("PYTHONPATH", shell)
    raw = load_environ(names, platform=platform, scope=str(root))
    original = dict(raw)
    expected = ["/base"] + ([shell] if shell else [])
    expected += ["/app" if tool == "app" else "/" + tool + "/" + platform for tool in tools]
    resolved = resolve_environ(raw)
    assert resolved["PYTHONPATH"] == path_separator.join(expected)
    if "ALIAS" in resolved:
        assert resolved["ALIAS"] == resolved["PYTHONPATH"]
    assert dict(raw) == original
    assert resolve_environ(raw) == resolved


def test_literal_reset_and_final_root_override(stacks, monkeypatch, path_separator):
    root, write = stacks
    monkeypatch.setenv("PYTHONPATH", "ORIG")
    write("reset", {"PYTHONPATH": "/reset"}, ["toola"])
    write("app", {"PYTHONPATH": "${PYTHONPATH}:/app"}, ["reset"])
    assert resolve_environ(load_environ("app", scope=str(root)))[
        "PYTHONPATH"
    ] == path_separator.join(["/reset", "/app"])
    env_module.seen_stacks.clear()
    write("override", {"TOOLA_ROOT": "/custom"}, ["toola"])
    resolved = resolve_environ(load_environ("override", platform="windows", scope=str(root)))
    assert resolved["PYTHONPATH"] == ";".join(["/base", "ORIG", "/custom/windows"])


@pytest.mark.parametrize("operator", [":=", ":-"])
def test_defaults_use_nearest_include(stacks, monkeypatch, operator):
    root, write = stacks
    monkeypatch.setenv("VALUE", "shell")
    write("first", {"VALUE": "first"})
    write("second", {"VALUE": "second"}, ["first"])
    write("third", {"VALUE": "${VALUE" + operator + "fallback}"}, ["second"])
    assert resolve_environ(load_environ("third", scope=str(root)))["VALUE"] == "second"


def test_root_override_applies_to_accumulated_paths(stacks, monkeypatch):
    root, write = stacks
    monkeypatch.setenv("PYTHONPATH", "ORIG")
    write("app", {"TOOLA_ROOT": "/custom", "PYTHONPATH": "${PYTHONPATH}:/app"}, ["toola"])
    resolved = resolve_environ(load_environ("app", platform="windows", scope=str(root)))
    assert resolved["PYTHONPATH"] == ";".join(["/base", "ORIG", "/custom/windows", "/app"])


@pytest.mark.parametrize("reverse_keys", [False, True])
@pytest.mark.parametrize("root_value", ["${ROOT}", "${ROOT:-/fallback}"])
def test_inherited_path_uses_self_referencing_root(
    stacks, monkeypatch, root_value, path_separator, reverse_keys
):
    root, write = stacks
    monkeypatch.delenv("ROOT", raising=False)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    values = {"ROOT": "/base", "PYTHONPATH": "${ROOT}/lib:${PYTHONPATH}"}
    if reverse_keys:
        values = dict(reversed(list(values.items())))
    write("base", values)
    write(
        "app",
        {"ROOT": root_value, "PYTHONPATH": "${PYTHONPATH}:/app"},
        ["base"],
    )

    resolved = resolve_environ(load_environ("app", scope=str(root)))

    assert resolved["ROOT"] == "/base"
    assert resolved["PYTHONPATH"] == path_separator.join(["/base/lib", "/app"])


@pytest.mark.parametrize("reverse_keys", [False, True])
def test_self_reference_through_inherited_alias(stacks, monkeypatch, path_separator, reverse_keys):
    root, write = stacks
    monkeypatch.delenv("FOO", raising=False)
    monkeypatch.delenv("BAR", raising=False)
    values = {"FOO": "/base", "BAR": "${FOO}"}
    if reverse_keys:
        values = dict(reversed(list(values.items())))
    write("base", values)
    write("app", {"FOO": "${BAR}:/app"}, ["base"])

    resolved = resolve_environ(load_environ("app", scope=str(root)))

    expected = path_separator.join(["/base", "/app"])
    assert resolved["FOO"] == expected
    assert resolved["BAR"] == expected


@pytest.mark.parametrize("variable", ["PATH", "PYTHONPATH", "PLUGIN_PATH"])
@pytest.mark.parametrize("shell", [None, "", "original"])
@pytest.mark.parametrize("platform", ["linux", "windows"])
def test_search_path_variables(stacks, monkeypatch, variable, shell, platform):

    root, write = stacks
    sep = ";" if platform == "windows" else ":"
    base = "C:/shared" if platform == "windows" else "/shared"
    original = "C:/Windows/System32" if platform == "windows" else "/usr/bin"
    if shell is None:
        monkeypatch.delenv(variable, raising=False)
    else:
        monkeypatch.setenv(variable, original if shell else "")
    write("base", {variable: base + "/bin" + sep + "${" + variable + "}"})
    write("first", {variable: "${" + variable + "}" + sep + base + "/first/bin"}, ["base"])
    write("second", {variable: "${" + variable + "}" + sep + base + "/second/bin"}, ["base"])
    write("combined", {"ALIAS": "${" + variable + "}"}, ["first", "second"])
    raw = load_environ("combined", platform=platform, scope=str(root))
    resolved = resolve_environ(raw)
    expected = [base + "/bin"] + ([original] if shell else [])
    expected += [base + "/first/bin", base + "/second/bin"]
    assert resolved[variable] == sep.join(expected)
    assert resolved["ALIAS"] == resolved[variable]


@pytest.mark.parametrize("platform", ["linux", "darwin", "windows"])
def test_tools_example_shared_includes(monkeypatch, platform):
    from pathlib import Path

    from envstack import config

    root = Path(__file__).resolve().parents[1] / "examples" / "tools"
    monkeypatch.chdir(root)
    monkeypatch.setenv("ENVPATH", str(root))
    monkeypatch.setenv("TOOLS_ROOT", "/shared/prod/tools")
    monkeypatch.setenv("PATH", "/system/bin")
    monkeypatch.setenv("PYTHONPATH", "/existing/python")
    monkeypatch.setattr(config, "ALLOW_COMMANDS", False)
    monkeypatch.setattr(env_module, "seen_stacks", set())
    raw = load_environ(["default", "tools"], platform=platform)
    assert [source.namespace() for source in raw.sources] == [
        "tools",
        "default",
    ]
    resolved = resolve_environ(raw)
    sep = ";" if platform == "windows" else ":"
    assert resolved["PYTHONPATH"].split(sep) == [
        resolved["DEPLOY_ROOT"] + "/lib/python",
        resolved["TOOLS_SHARED_LIB_PATH"],
        resolved["TOOLS_RUNTIME_LIB_PATH"],
        "/existing/python",
    ]
    assert resolved["PATH"].split(sep) == [
        resolved["DEPLOY_ROOT"] + "/bin",
        resolved["TOOLS_SHARED_BIN_PATH"],
        resolved["TOOLS_RUNTIME_BIN_PATH"],
        "/system/bin",
    ]


@pytest.mark.parametrize("platform", ["linux", "darwin", "windows"])
def test_default_example_includes_tools(monkeypatch, platform):
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "examples" / "tools"
    monkeypatch.setattr(env_module, "seen_stacks", set())
    monkeypatch.setenv("ENVPATH", str(root))
    raw = load_environ("default", platform=platform, scope=str(root))
    assert [source.namespace() for source in raw.sources] == [
        "tools",
        "default",
    ]


def test_tools_example_detects_runtime(monkeypatch):
    import sys
    from pathlib import Path

    from envstack import config, util

    root = Path(__file__).resolve().parents[1] / "examples" / "tools"
    monkeypatch.setattr(config, "ALLOW_COMMANDS", False)
    monkeypatch.setattr(env_module, "seen_stacks", set())
    monkeypatch.setenv("ENVPATH", str(root))
    monkeypatch.setenv("TOOLS_ROOT", "/shared/prod/tools")
    monkeypatch.delenv("PYTHONPATH", raising=False)
    resolved = resolve_environ(load_environ("tools", scope=str(root)))
    runtime = config.runtime_environ()
    expected = "{}.{}".format(*sys.version_info[:2])
    assert util.split_paths(resolved["PYTHONPATH"]) == [
        "/shared/prod/tools/lib/python",
        "/shared/prod/tools/{}/{}/python{}/lib/python".format(
            runtime["ENVSTACK_PLATFORM"], runtime["ENVSTACK_ARCH"], expected
        ),
    ]


@pytest.mark.parametrize("reverse_keys", [False, True])
def test_late_bound_root_and_alias(stacks, monkeypatch, path_separator, reverse_keys):
    root, write = stacks
    for key in ("ROOT", "ALIAS", "PYTHONPATH"):
        monkeypatch.delenv(key, raising=False)
    values = {
        "ROOT": "/base",
        "ALIAS": "${ROOT}",
        "PYTHONPATH": "${ALIAS}/lib:${PYTHONPATH}",
    }
    if reverse_keys:
        values = dict(reversed(list(values.items())))
    write("base", values)
    write("app", {"ROOT": "/custom", "PYTHONPATH": "${PYTHONPATH}:/app"}, ["base"])
    raw = load_environ("app", scope=str(root))
    original = dict(raw)
    resolved = resolve_environ(raw)
    assert resolved["ROOT"] == resolved["ALIAS"] == "/custom"
    assert resolved["PYTHONPATH"] == path_separator.join(["/custom/lib", "/app"])
    assert dict(raw) == original
    assert resolve_environ(raw) == resolved


@pytest.mark.parametrize("shell_root", [None, "/shell"])
def test_deleted_variable_is_not_restored_from_sources(stacks, monkeypatch, shell_root):
    root, write = stacks
    if shell_root is None:
        monkeypatch.delenv("ROOT", raising=False)
    else:
        monkeypatch.setenv("ROOT", shell_root)
    write("base", {"ROOT": "/base", "LIB": "${ROOT}/lib"})
    raw = load_environ("base", scope=str(root))
    del raw["ROOT"]

    resolved = resolve_environ(raw)

    assert "ROOT" not in raw
    assert "ROOT" not in resolved
    assert resolved["LIB"] == (shell_root or "") + "/lib"


@pytest.mark.parametrize("variable", ["PATH", "PYTHONPATH", "PLUGIN_PATH"])
def test_empty_assignment_resets_inherited_paths(stacks, monkeypatch, variable, path_separator):
    root, write = stacks
    monkeypatch.setenv(variable, "/shell")
    write("base", {variable: "/base:${" + variable + "}"})
    write("reset", {variable: "", "ALIAS": "${" + variable + "}"}, ["base"])
    resolved = resolve_environ(load_environ("reset", scope=str(root)))
    assert resolved[variable] == resolved["ALIAS"] == ""

    env_module.seen_stacks.clear()
    write("app", {variable: "${" + variable + "}:/app"}, ["reset"])
    resolved = resolve_environ(load_environ("app", scope=str(root)))
    assert resolved[variable] == resolved["ALIAS"] == path_separator.join(["/app"])


@pytest.mark.parametrize("reverse_keys", [False, True])
@pytest.mark.parametrize("operator", [":=", ":-"])
@pytest.mark.parametrize("shell_root", [None, "/shell"])
def test_inherited_default_preserves_final_root(
    stacks, monkeypatch, reverse_keys, operator, shell_root
):
    root, write = stacks
    if shell_root is None:
        monkeypatch.delenv("ROOT", raising=False)
    else:
        monkeypatch.setenv("ROOT", shell_root)
    write("base", {"ROOT": "${ROOT" + operator + "/base}"})
    write("middle", {"ROOT": "${ROOT}/middle"}, ["base"])
    values = {"ROOT": "${ROOT}/suffix", "LIB": "${ROOT}/lib", "ALIAS": "${ROOT}"}
    if reverse_keys:
        values = dict(reversed(list(values.items())))
    write("app", values, ["middle"])
    raw = load_environ("app", scope=str(root))
    original = dict(raw)

    resolved = resolve_environ(raw)

    expected = (shell_root or "/base") + "/middle/suffix"
    assert resolved["ROOT"] == resolved["ALIAS"] == expected
    assert resolved["LIB"] == expected + "/lib"
    assert dict(raw) == original
    assert resolve_environ(raw) == resolved


@pytest.mark.parametrize("platform", ["linux", "darwin", "windows"])
def test_selected_platform_controls_path_normalization(stacks, monkeypatch, platform):
    root, write = stacks
    monkeypatch.delenv("PYTHONPATH", raising=False)
    monkeypatch.delenv("MISSING", raising=False)
    sep = ";" if platform == "windows" else ":"
    base = "//server/base" if platform == "windows" else "/base"
    app = "//server/app" if platform == "windows" else "/app"
    write("base", {"PYTHONPATH": base + sep + base})
    write(
        "app",
        {
            "PYTHONPATH": "${PYTHONPATH}" + sep + app,
            "FALLBACK": "${MISSING:-" + base + sep + base + "}",
            "NESTED": [base + sep + base, {"path": "${PYTHONPATH}"}],
        },
        ["base"],
    )

    resolved = resolve_environ(load_environ("app", platform=platform, scope=str(root)))

    assert resolved["PYTHONPATH"] == sep.join([base, app])
    assert resolved["FALLBACK"] == base
    assert resolved["NESTED"] == [base, {"path": sep.join([base, app])}]
    assert resolved.platform == platform
    assert resolve_environ(resolved) == resolved
