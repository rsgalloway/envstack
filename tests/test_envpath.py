"""Discovery after a stack changes ENVPATH within a composed environment."""

from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Dict, Sequence, Tuple

import pytest
import yaml

from envstack import env, util


@pytest.fixture
def layered_stacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Tuple[Path, Callable[..., None], SimpleNamespace]:
    """Build isolated prod/dev/cache layers with an adjustable memoization clock."""
    for name in ("prod", "dev", "cache", "work"):
        (tmp_path / name).mkdir()
    monkeypatch.chdir(tmp_path / "work")
    monkeypatch.setenv("ENVPATH", str(tmp_path / "prod"))
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(util, "time", SimpleNamespace(time=lambda: clock.now))

    def write(folder: str, name: str, values: Dict[str, str], includes: Sequence[str] = ()) -> None:
        """Write one layer without inheriting repository or machine defaults."""
        (tmp_path / folder / (name + ".env")).write_text(
            yaml.safe_dump({"include": list(includes), "all": values})
        )

    write("prod", "default", {"FOO": "bar", "PROD_ONLY": "present"})
    write("prod", "dev", {"ENVPATH": str(tmp_path / "dev") + ":${ENVPATH}"}, ["default"])
    write("dev", "default", {"FOO": "baz", "DEV_ONLY": "present"})
    write("dev", "app", {"APP": "present"}, ["default"])
    return tmp_path, write, clock


def test_changed_envpath_discovers_new_default_layers(layered_stacks) -> None:
    """A later include must find new defaults while applying the prod file only once."""
    root, _, clock = layered_stacks
    for elapsed in (0, 0, util.CACHE_TIMEOUT + 1):
        clock.now += elapsed
        loaded = env.load_environ(["dev", "app"])
        assert loaded["FOO"] == "baz"
        assert loaded["PROD_ONLY"] == loaded["DEV_ONLY"] == loaded["APP"] == "present"
        assert [Path(s.path).relative_to(root).as_posix() for s in loaded.sources] == [
            "prod/default.env",
            "prod/dev.env",
            "dev/default.env",
            "dev/app.env",
        ]


def test_prepended_cache_has_highest_include_precedence(layered_stacks) -> None:
    """An additional prepended directory overrides both project and prod defaults."""
    root, write, _ = layered_stacks
    write("dev", "cache", {"ENVPATH": str(root / "cache") + ":${ENVPATH}"}, ["default"])
    write("cache", "default", {"FOO": "cached", "CACHE_ONLY": "present"})
    loaded = env.load_environ(["dev", "cache", "app"])
    assert loaded["FOO"] == "cached"
    assert loaded["PROD_ONLY"] == loaded["DEV_ONLY"] == loaded["CACHE_ONLY"] == "present"
    paths = [Path(source.path).resolve() for source in loaded.sources]
    assert len(paths) == len(set(paths))


def test_cached_parent_rediscovers_includes_after_envpath_change(layered_stacks) -> None:
    """An already-applied parent can expose new includes through a different search path."""
    _, write, _ = layered_stacks
    write("prod", "parent", {"PARENT": "present"}, ["default"])
    write("dev", "app", {"APP": "present"}, ["parent"])
    loaded = env.load_environ(["parent", "dev", "app"])
    assert loaded["FOO"] == "baz"
    assert [s.namespace() for s in loaded.sources].count("parent") == 1


@pytest.mark.parametrize("name", ["app", "default"])
def test_new_envpath_cycle_is_not_hidden_by_prior_namespace(layered_stacks, name: str) -> None:
    """A newly discovered default including itself must still raise a cycle error."""
    _, write, _ = layered_stacks
    write("dev", "default", {"FOO": "baz"}, ["default"])
    with pytest.raises(ValueError, match="Cyclic dependency detected"):
        env.load_environ(["dev", name])


def test_envpath_assignment_does_not_restart_current_discovery(layered_stacks) -> None:
    """New search directories take effect at the next explicit stack boundary."""
    root, write, _ = layered_stacks
    write("prod", "default", {"FOO": "bar", "ENVPATH": str(root / "dev") + ":${ENVPATH}"})
    loaded = env.load_environ("default")
    assert loaded["FOO"] == "bar"
    assert [Path(s.path) for s in loaded.sources] == [root / "prod" / "default.env"]
