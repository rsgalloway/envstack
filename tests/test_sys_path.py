"""Regression coverage for uninterrupted Python import paths during activation."""

import importlib
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from typing import Iterator

import pytest

from envstack import env, util


@pytest.fixture(autouse=True)
def restore_process_state() -> Iterator[None]:
    """Restore process globals even when activation or an assertion fails."""
    environ = dict(os.environ)
    path_object = sys.path
    path = sys.path[:]
    saved = env.saved_environ
    env.saved_environ = None
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(environ)
        sys.path = path_object
        sys.path[:] = path
        env.saved_environ = saved
        sys.modules.pop("envstack_import_probe", None)


@pytest.mark.parametrize("operation", ["init", "revert"])
def test_import_during_environment_update(
    operation: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Imports remain available while activation/restoration is deliberately paused."""
    (tmp_path / "envstack_import_probe.py").write_text("VALUE = 149\n")
    path = str(tmp_path)
    monkeypatch.setenv("PYTHONPATH", path)
    sys.path.insert(0, path)
    original_path = sys.path
    entered, release = Event(), Event()

    def pause() -> None:
        """Let the importing thread run at the former missing-path window."""
        entered.set()
        if not release.wait(10):
            raise RuntimeError("Timed out waiting for import check")

    if operation == "init":

        def load(*args, **kwargs) -> env.Env:
            """Simulate slow stack discovery while preserving PYTHONPATH."""
            pause()
            return env.Env({"PYTHONPATH": path})

        monkeypatch.setattr(env, "load_environ", load)
    else:
        env.saved_environ = dict(os.environ)
        update = os.environ.update

        def restore(*args, **kwargs) -> None:
            """Pause before restoring the saved environment."""
            pause()
            update(*args, **kwargs)

        monkeypatch.setattr(os.environ, "update", restore)

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(getattr(env, operation))
        try:
            assert entered.wait(10), "Environment update never reached the pause"
            importlib.invalidate_caches()
            assert importlib.import_module("envstack_import_probe").VALUE == 149
        finally:
            release.set()
            future.result(timeout=10)
    assert sys.path is not original_path
    assert sys.path.count(path) == 1


def test_failed_init_preserves_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed stack load must leave the existing import search path intact."""
    monkeypatch.setenv("PYTHONPATH", "old")
    sys.path.insert(0, "old")
    before = sys.path[:]

    def fail(*args, **kwargs) -> None:
        """Simulate a stack that cannot be loaded."""
        raise ValueError("invalid stack")

    monkeypatch.setattr(env, "load_environ", fail)
    with pytest.raises(ValueError, match="invalid stack"):
        env.init("broken")
    assert sys.path == before


@pytest.mark.parametrize(
    "value, expected",
    [
        ("new;shared;new;;last", ["new", "shared", "last", "", "stdlib", "custom"]),
        ("", ["", "stdlib", "custom", "shared"]),
    ],
)
def test_replace_sys_path(value: str, expected: list, monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace managed paths, deduplicate new entries, and preserve unrelated entries."""
    monkeypatch.setenv("TEST_PATH", value)
    sys.path[:] = ["", "old", "stdlib", "old", "custom", "shared"]
    original = sys.path
    util.replace_sys_path(["old", ""], var="TEST_PATH", pathsep=";")
    assert sys.path is not original
    assert original == ["", "old", "stdlib", "old", "custom", "shared"]
    assert sys.path == expected


def test_activate_and_revert_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Real stack activation replaces stale paths and revert restores the original ones."""
    import yaml

    old, shared, new = [str(tmp_path / name) for name in ("old", "shared", "new")]
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([old, shared]))
    sys.path[:0] = [old, shared]
    before = sys.path[:]
    stack = tmp_path / "activate.env"
    stack.write_text(yaml.safe_dump({"all": {"PYTHONPATH": os.pathsep.join([new, shared])}}))
    env.init(str(stack))
    assert sys.path == [new, shared] + [p for p in before if p not in (old, shared, new)]
    assert os.environ["PYTHONPATH"] == os.pathsep.join([new, shared])
    env.revert()
    assert sys.path == before
    assert os.environ["PYTHONPATH"] == os.pathsep.join([old, shared])
    assert env.saved_environ is None


def test_revert_without_saved_environment() -> None:
    """Reverting without an activation leaves import paths untouched."""
    before = sys.path[:]
    env.revert()
    assert sys.path == before


@pytest.mark.parametrize("operation", ["init", "revert"])
@pytest.mark.parametrize("mode", ["concurrent", "reentrant"])
def test_activation_during_path_traversal(
    operation: str, mode: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An importer retains its path snapshot when activation removes an earlier entry."""
    old, shared = str(tmp_path / "old"), str(tmp_path / "shared")
    Path(shared).mkdir()
    (Path(shared) / "envstack_import_probe.py").write_text("VALUE = 149\n")
    sys.path[:0] = [old, shared]
    previous_path = sys.path
    previous_values = sys.path[:]
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([old, shared]))
    if operation == "init":
        monkeypatch.setattr(
            env, "load_environ", lambda *args, **kwargs: env.Env({"PYTHONPATH": shared})
        )
    else:
        env.saved_environ = dict(os.environ, PYTHONPATH=shared)
    activate = getattr(env, operation)
    entered, release = Event(), Event()

    class Finder:
        """Pause discovery after the iterator has consumed the entry being removed."""

        def find_spec(self, fullname: str, target=None) -> None:
            if fullname == "envstack_import_probe":
                if mode == "reentrant":
                    activate()
                else:
                    entered.set()
                    if not release.wait(10):
                        raise RuntimeError("Timed out waiting for activation")
            return None

    monkeypatch.setitem(sys.path_importer_cache, old, Finder())
    if mode == "reentrant":
        module = importlib.import_module("envstack_import_probe")
    else:
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(importlib.import_module, "envstack_import_probe")
            try:
                assert entered.wait(10), "Import never reached the first path entry"
                activate()
            finally:
                release.set()
            module = future.result(timeout=10)
    assert module.VALUE == 149
    assert old not in sys.path
    assert shared in sys.path
    assert sys.path is not previous_path
    assert previous_path == previous_values


@pytest.mark.parametrize("operation", ["init", "revert"])
@pytest.mark.parametrize("entry", [[], {}, bytearray(b"path"), None, 149, Path("custom")])
def test_preserve_non_string_entries(
    operation: str, entry: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Activation retains unrelated non-string entries without hashing them."""
    monkeypatch.setenv("PYTHONPATH", "old")
    sys.path[:0] = ["old", entry]
    before = sys.path[:]
    previous = sys.path
    if operation == "init":
        monkeypatch.setattr(
            env, "load_environ", lambda *args, **kwargs: env.Env({"PYTHONPATH": "new"})
        )
    else:
        env.saved_environ = dict(os.environ, PYTHONPATH="new")
    getattr(env, operation)()
    assert os.environ["PYTHONPATH"] == "new"
    assert sys.path == ["new"] + before[1:]
    assert sys.path[1] is entry
    assert previous == before
