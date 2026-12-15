"""Invalid configuration must never produce a usable partial stack."""

import os
import sys
from pathlib import Path

import pytest
import yaml

from envstack import cli, env, util, wrapper
from envstack.exceptions import InvalidSource, InvalidSyntax


@pytest.mark.parametrize(
    "contents",
    ["all:\n  FOO: [broken\n", "", "# comment\n", "null", "42", "- item", "all: !unknown value"],
)
def test_invalid_yaml_raises(tmp_path: Path, contents: str) -> None:
    """Syntax errors, unknown tags, and non-mapping roots cannot become empty stacks."""
    source = tmp_path / "invalid.env"
    source.write_text(contents)
    with pytest.raises(InvalidSyntax, match="invalid.env") as error:
        util.validate_yaml(str(source))
    assert isinstance(error.value.__cause__, yaml.YAMLError)


def test_yaml_error_context_uses_stderr(tmp_path: Path, capsys) -> None:
    """Diagnostics mark the actual offending line with one-based coordinates."""
    source = tmp_path / "invalid.env"
    source.write_text("all:\n  FOO: @invalid\n")
    with pytest.raises(InvalidSyntax, match="line 2, column 8"):
        util.validate_yaml(str(source))
    captured = capsys.readouterr()
    assert captured.out == ""
    assert str(source) in captured.err
    assert ">> 2:   FOO: @invalid" in captured.err


@pytest.mark.parametrize("contents", ["{}", "all: {}", "all:\n  FOO: bar\n"])
def test_valid_mappings_are_accepted(tmp_path: Path, contents: str) -> None:
    """Explicit empty mappings retain their existing supported behavior."""
    source = tmp_path / "valid.env"
    source.write_text(contents)
    assert util.validate_yaml(str(source)) == yaml.safe_load(contents)


def test_unreadable_yaml_raises(tmp_path: Path) -> None:
    """Reading a directory fails consistently on Windows and POSIX."""
    with pytest.raises(InvalidSource) as error:
        util.validate_yaml(str(tmp_path))
    assert isinstance(error.value.__cause__, OSError)


@pytest.fixture(
    params=[
        "all:\n  FOO: @invalid\n",
        "? [item]\n: value\n",
        "all:\n  ? {item: value}\n  : value\n",
    ]
)
def broken_stack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request) -> Path:
    """Isolate a stack with a valid include followed by a malformed include."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ENVPATH", str(tmp_path))
    (tmp_path / "good.env").write_text("all:\n  PARTIAL_VALUE: must-not-activate\n")
    (tmp_path / "bad.env").write_text(request.param)
    (tmp_path / "app.env").write_text("include: [good, bad]\nall:\n  APP: present\n")
    return tmp_path


@pytest.mark.parametrize("names", [("app",), ("good", "bad")])
def test_failed_init_preserves_environment(broken_stack: Path, monkeypatch, names) -> None:
    """Neither includes nor composed stacks may partially update process state."""
    monkeypatch.setattr(env, "saved_environ", None)
    before = dict(os.environ)
    paths = sys.path
    entries = list(paths)
    with pytest.raises(InvalidSyntax):
        env.init(*names)
    assert dict(os.environ) == before
    assert sys.path is paths
    assert sys.path == entries


def test_failed_load_is_not_cached(broken_stack: Path) -> None:
    """A repaired include can be loaded immediately after a failed attempt."""
    with pytest.raises(InvalidSyntax):
        env.load_environ("app")
    (broken_stack / "bad.env").write_text("all:\n  FOO: fixed\n")
    loaded = env.load_environ("app")
    assert loaded["FOO"] == "fixed"
    assert loaded["PARTIAL_VALUE"] == "must-not-activate"


@pytest.mark.parametrize("namespace", ["bad", "app"])
@pytest.mark.parametrize("operation", ["resolve", "export", "bake", "command", "shell"])
def test_cli_rejects_invalid_stack(
    broken_stack: Path, monkeypatch, capsys, namespace: str, operation: str
) -> None:
    """Every CLI consumer fails before publishing values or starting a subprocess."""
    output = broken_stack / "output.env"
    output.write_text("existing output\n")
    options = {
        "resolve": ["--resolve"],
        "export": ["--export"],
        "bake": ["-o", str(output)],
        "command": ["--", sys.executable, "-c", "print('must not execute')"],
        "shell": [],
    }
    launched = []

    def unexpected_launch(*args, **kwargs):
        launched.append(args)
        raise AssertionError("Invalid stack launched a process")

    monkeypatch.setattr(wrapper.subprocess, "Popen", unexpected_launch)
    monkeypatch.setattr(wrapper.subprocess, "run", unexpected_launch)
    monkeypatch.setattr(sys, "argv", ["envstack", namespace] + options[operation])
    assert cli.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Configuration error:" in captured.err
    assert "bad.env" in captured.err
    assert "Traceback" not in captured.err
    assert output.read_text() == "existing output\n"
    assert launched == []


@pytest.mark.parametrize("key", ["[item]", "{item: value}"])
def test_unhashable_key_reports_location(tmp_path: Path, capsys, key: str) -> None:
    """Sequence and mapping keys retain their source location in configuration errors."""
    source = tmp_path / "invalid.env"
    source.write_text(f"all:\n  ? {key}\n  : value\n")
    with pytest.raises(InvalidSyntax, match="line 2, column 5") as error:
        util.validate_yaml(str(source))
    assert isinstance(error.value.__cause__, yaml.constructor.ConstructorError)
    assert "unhashable key" in str(error.value)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f">> 2:   ? {key}" in captured.err
