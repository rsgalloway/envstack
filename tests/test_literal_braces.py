"""Literal template braces within variable expansion arguments (#150)."""

import os
from pathlib import Path

import pytest
import yaml

from envstack import env
from envstack.resolver import evaluate_modifiers


@pytest.mark.parametrize("entry_point", ["expression", "environment"])
@pytest.mark.parametrize("operator", [":=", ":-"])
@pytest.mark.parametrize(
    "argument,expected",
    [
        ("x/{b}", "x/{b}"),
        ("${B}/{c}/d", "root/{c}/d"),
        ("{show}/{seq}/{shot}", "{show}/{seq}/{shot}"),
        ("{{token}}", "{{token}}"),
        ("${C:-${B}/{c}}", "root/{c}"),
        ("{outer/{inner}}/${C:-{leaf}}", "{outer/{inner}}/{leaf}"),
    ],
)
def test_literal_default_braces(entry_point, operator, argument, expected, monkeypatch) -> None:
    """Consume the entire balanced default without stripping literal tokens."""
    for key in ("A", "B", "C"):
        monkeypatch.delenv(key, raising=False)
    expression = "${A" + operator + argument + "}"
    values = {"B": "root"}
    if entry_point == "expression":
        actual = evaluate_modifiers(expression, values)
    else:
        actual = env.resolve_environ(dict(values, RESULT=expression))["RESULT"]
    assert actual == expected


@pytest.mark.parametrize("operator", [":=", ":-", ":?"])
def test_set_value_consumes_entire_argument(operator, monkeypatch) -> None:
    """An unused braced argument must not leave suffixes behind."""
    monkeypatch.delenv("A", raising=False)
    expression = "prefix/${A" + operator + "${B:-{token}}}/suffix"
    assert evaluate_modifiers(expression, {"A": "chosen"}) == "prefix/chosen/suffix"
    assert (
        env.resolve_environ({"A": "chosen", "RESULT": expression})["RESULT"]
        == "prefix/chosen/suffix"
    )


@pytest.mark.parametrize(
    "expression,expected",
    [
        ("${A:=x}/{b}", "x/{b}"),
        ("${A:=}", ""),
        ("${A:-}", ""),
        ("${A:=x/{b}}|${A}|${C:-{d}}", "x/{b}|x/{b}|{d}"),
        ("literal}", "literal}"),
        ("${A:-value}}", "value}"),
    ],
)
def test_literal_suffixes_and_empty_defaults(expression, expected, monkeypatch) -> None:
    """Only syntactic expansion braces are removed, including with adjacent references."""
    for key in ("A", "C"):
        monkeypatch.delenv(key, raising=False)
    assert evaluate_modifiers(expression, {}) == expected


def test_error_message_keeps_literal_braces(monkeypatch) -> None:
    """Required-value messages retain the complete literal template."""
    monkeypatch.delenv("A", raising=False)
    for expression in ("${A:?missing {token}}", "${A:?message}"):
        with pytest.raises(ValueError) as error:
            evaluate_modifiers(expression, {})
        assert str(error.value) == expression[5:-1]


def test_repeated_stack_load_preserves_template(tmp_path: Path, monkeypatch) -> None:
    """Shell inheritance and earlier stack values must not accumulate closing braces."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ENVPATH", str(tmp_path))
    monkeypatch.delenv("SHOW_ROOT", raising=False)
    (tmp_path / "app.env").write_text(
        yaml.safe_dump(
            {"all": {"ROOT": "/mnt/projects", "SHOW_ROOT": "${SHOW_ROOT:=${ROOT}/{show}}"}}
        )
    )
    for _ in range(3):
        resolved = env.resolve_environ(env.load_environ("app"))
        assert resolved["SHOW_ROOT"] == "/mnt/projects/{show}"
        monkeypatch.setenv("SHOW_ROOT", resolved["SHOW_ROOT"])
    monkeypatch.delenv("SHOW_ROOT")
    (tmp_path / "base.env").write_text(yaml.safe_dump({"all": {"SHOW_ROOT": "/custom/{show}"}}))
    resolved = env.resolve_environ(env.load_environ(["base", "app"]))
    assert resolved["SHOW_ROOT"] == "/custom/{show}"
    assert "SHOW_ROOT" not in os.environ


@pytest.mark.parametrize(
    "expression,expected",
    [
        ("${A:-{token}", "${A:-{token}"),
        ("${A", "${A"),
        ("${NOT-A-NAME}", "${NOT-A-NAME}"),
        ("${B}/${A:-{token}", "root/${A:-{token}"),
    ],
)
def test_incomplete_and_unsupported_expressions(expression, expected) -> None:
    """Preserve malformed outer text while expanding complete supported references."""
    assert evaluate_modifiers(expression, {"B": "root"}) == expected


def test_unused_nested_default_is_not_evaluated(monkeypatch) -> None:
    """A set outer value skips a nested required-value error with literal braces."""
    monkeypatch.delenv("C", raising=False)
    expression = "${A:-${C:?missing {token}}}"
    assert evaluate_modifiers(expression, {"A": "chosen"}) == "chosen"
    assert env.resolve_environ({"A": "chosen", "RESULT": expression})["RESULT"] == "chosen"


@pytest.mark.parametrize("depth", [1, 2, 3, 4, 12])
def test_deep_literal_braces(depth, monkeypatch) -> None:
    """Literal braces are preserved beyond the regex fast path as well."""
    monkeypatch.delenv("A", raising=False)
    literal = "{" * depth + "token" + "}" * depth
    expression = "${A:-" + literal + "}/tail"
    assert evaluate_modifiers(expression, {}) == literal + "/tail"
    assert evaluate_modifiers(expression, {"A": "chosen"}) == "chosen/tail"


@pytest.mark.parametrize("depth", [4, 8])
def test_deep_nested_defaults(depth, monkeypatch) -> None:
    """Deep defaults resolve fully and skip unused branches."""
    expression = "{token}"
    for index in range(depth):
        monkeypatch.delenv("DEPTH_" + str(index), raising=False)
        expression = "${DEPTH_" + str(index) + ":-" + expression + "}"
    assert evaluate_modifiers(expression, {}) == "{token}"
    assert evaluate_modifiers(expression, {"DEPTH_" + str(depth - 1): "chosen"}) == "chosen"


@pytest.mark.parametrize("entry_point", ["expression", "environment"])
@pytest.mark.parametrize(
    "argument",
    [
        "${MISSING:?missing {{{token}}}}",
        "${ASSIGNED:=${C:-${D:-{token}}}}",
        "{{{{${B}}}}}",
    ],
)
def test_deep_unused_defaults_are_not_evaluated(entry_point, argument, monkeypatch) -> None:
    """Skipped arguments neither raise, assign values, nor expand inner references."""
    for key in ("MISSING", "ASSIGNED", "C", "D"):
        monkeypatch.delenv(key, raising=False)
    expression = "${A:-" + argument + "}"
    values = {"A": "chosen", "B": "root"}
    wrapped = "${B}/" + expression + "/${B}"
    if entry_point == "expression":
        actual = evaluate_modifiers(wrapped, values)
        assert "ASSIGNED" not in values
    else:
        values["RESULT"] = wrapped
        resolved = env.resolve_environ(values)
        actual = resolved["RESULT"]
        assert "ASSIGNED" not in resolved
    assert actual == "root/chosen/root"


@pytest.mark.parametrize("entry_point", ["expression", "environment"])
@pytest.mark.parametrize("suffix", ["/{a}", "/{a}/{b}/{c}"])
def test_invalid_outer_syntax_expands_inner_reference(entry_point, suffix) -> None:
    """Unrelated literal braces must not change handling of unsupported syntax."""
    expression = "${BAD-${B}}" + suffix
    values = {"B": "root"}
    if entry_point == "expression":
        actual = evaluate_modifiers(expression, values)
    else:
        actual = env.resolve_environ(dict(values, RESULT=expression))["RESULT"]
    assert actual == "${BAD-root}" + suffix


@pytest.mark.parametrize("entry_point", ["expression", "environment"])
@pytest.mark.parametrize("values,expected", [({}, "{x}"), ({"D": "chosen"}, "chosen")])
def test_nested_default_compatibility(entry_point, values, expected, monkeypatch) -> None:
    """Preserve nested-default results that already worked on master."""
    for key in ("A", "B", "C", "D"):
        monkeypatch.delenv(key, raising=False)
    expression = "${A:-${B:-${C:-${D:-{x}}}}}"
    if entry_point == "expression":
        actual = evaluate_modifiers(expression, dict(values))
    else:
        actual = env.resolve_environ(dict(values, RESULT=expression))["RESULT"]
    assert actual == expected
