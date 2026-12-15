"""Assignment parsing preserves values and diagnoses invalid CLI input."""

import argparse
import io
import sys
from pathlib import Path

import pytest

from envstack import cli


@pytest.mark.parametrize(
    "item, expected",
    [
        ("URL=https://example.com:8080/a?x=1", {"URL": "https://example.com:8080/a?x=1"}),
        ("URL:https://example.com?x=1", {"URL": "https://example.com?x=1"}),
        (r"ROOT=C:\tools\bin", {"ROOT": r"C:\tools\bin"}),
        ("TOKEN=abc==", {"TOKEN": "abc=="}),
        ("EXPR=${ROOT:-/tmp}", {"EXPR": "${ROOT:-/tmp}"}),
        ("_KEY9:one=two:three", {"_KEY9": "one=two:three"}),
        ("EMPTY=", {"EMPTY": ""}),
        ("EMPTY:", {"EMPTY": ""}),
        ("EMPTY", {"EMPTY": ""}),
        ("FOO=  value  ", {"FOO": "  value  "}),
        ("FOO='literal quotes'", {"FOO": "'literal quotes'"}),
    ],
)
def test_explicit_assignments(item: str, expected: dict) -> None:
    """Only the first delimiter splits an argument; the value stays literal."""
    assert cli._parse_keyvals([item]) == expected


@pytest.mark.parametrize("key", ["", "9BAD", "BAD-NAME", "BAD NAME", "A.B", "<<", "é"])
def test_invalid_names(key: str) -> None:
    """Assignment names must be portable environment variable identifiers."""
    with pytest.raises(argparse.ArgumentTypeError, match="invalid variable name") as error:
        cli._parse_keyvals([key + "=secret-value"])
    assert "secret-value" not in str(error.value)


def test_stdin_comments_quotes_and_delimiters() -> None:
    """Piped dotenv-style input accepts comments, export prefixes, and quoted values."""
    lines = io.StringIO(
        "\n  # comment: ignored=value\nnot an assignment\nexport BARE\n"
        "export URL=https://example.com:8080/?x=1\n"
        "  export MESSAGE = '  hello # world  '  \n"
        'ROOT: "C:\\tools\\bin"\nEMPTY=\nTOKEN=abc==\n'
        "URL:https://other.example\n"
    )
    assert cli._parse_env_lines(lines) == {
        "URL": "https://other.example",
        "MESSAGE": "  hello # world  ",
        "ROOT": "C:\\tools\\bin",
        "EMPTY": "",
        "TOKEN": "abc==",
    }


def test_invalid_stdin_reports_line() -> None:
    """Invalid assignments report their original line number without leaking the value."""
    with pytest.raises(argparse.ArgumentTypeError, match="stdin line 3") as error:
        cli._parse_env_lines(["# comment\n", "\n", "BAD-NAME=secret-value\n"])
    assert "secret-value" not in str(error.value)


@pytest.mark.parametrize("explicit_stdin", [False, True])
def test_cli_piped_input(monkeypatch, capsys, explicit_stdin: bool) -> None:
    """Both --set and --set - accept piped input without blank-line failures."""
    monkeypatch.setattr(
        sys, "argv", ["envstack", "--bare", "--set"] + (["-"] if explicit_stdin else [])
    )
    monkeypatch.setattr(
        sys, "stdin", io.StringIO("# comment\n\nexport URL=https://example.com?a=b\n")
    )
    assert cli.main() is None
    captured = capsys.readouterr()
    assert captured.out == "URL=https://example.com?a=b\n"
    assert captured.err == ""


@pytest.mark.parametrize("input_kind", ["argument", "stdin", "empty"])
def test_cli_invalid_input_does_not_write(
    tmp_path: Path, monkeypatch, capsys, input_kind: str
) -> None:
    """Bad input fails cleanly before replacing an existing output file."""
    output = tmp_path / "output.env"
    output.write_text("existing output\n")
    args = ["envstack", "--bare", "-o", str(output), "--set"]
    if input_kind == "argument":
        args += ["GOOD=valid", "BAD-NAME=secret-value"]
    else:
        args += ["-"]
        data = (
            "GOOD=valid\nBAD-NAME=secret-value\n"
            if input_kind == "stdin"
            else "# comment\n\nignored\n"
        )
        monkeypatch.setattr(sys, "stdin", io.StringIO(data))
    monkeypatch.setattr(sys, "argv", args)
    assert cli.main() == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error:" in captured.err
    assert "Traceback" not in captured.err
    assert "secret-value" not in captured.err
    assert output.read_text() == "existing output\n"


@pytest.mark.parametrize(
    "item", ["URL=https://example.com:8080/?x=1", "URL:https://example.com:8080/?x=1"]
)
def test_cli_explicit_url(monkeypatch, capsys, item: str) -> None:
    """Explicit CLI URL assignments retain both their scheme and query delimiters."""
    monkeypatch.setattr(sys, "argv", ["envstack", "--bare", "--set", "URL=old", item])
    assert cli.main() is None
    captured = capsys.readouterr()
    assert captured.out == "URL=https://example.com:8080/?x=1\n"
    assert captured.err == ""


@pytest.mark.parametrize("delimiter", ["=", ":"])
@pytest.mark.parametrize("spacing", ["", " ", "   ", "\t", " \t "])
@pytest.mark.parametrize("prefix", ["", "export "])
def test_stdin_variable_named_export(delimiter: str, spacing: str, prefix: str) -> None:
    """The optional export prefix must not consume an assignment's variable name."""
    line = f"{prefix}export{spacing}{delimiter}value\n"
    assert cli._parse_env_lines([line]) == {"export": "value"}


def test_cli_piped_variable_named_export(monkeypatch, capsys) -> None:
    """Whitespace before the delimiter must not turn a valid stdin name into an error."""
    monkeypatch.setattr(sys, "argv", ["envstack", "--bare", "--set", "-"])
    monkeypatch.setattr(sys, "stdin", io.StringIO("export   =value\n"))
    assert cli.main() is None
    captured = capsys.readouterr()
    assert captured.out == "export=value\n"
    assert captured.err == ""
