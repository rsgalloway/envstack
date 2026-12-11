"""Independent include discovery across cached environment loads (#151)."""

import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Dict, Optional, Sequence, Tuple

import pytest
import yaml

from envstack import env, util


@pytest.fixture
def discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Tuple[SimpleNamespace, Callable[..., None]]:
    """Create a shared include graph and an independently adjustable cache clock."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ENVPATH", str(tmp_path))
    # Advance only the cache clock, without sleeping or changing global time.
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(util, "time", SimpleNamespace(time=lambda: clock.now))

    def write(
        name: str, values: Optional[Dict[str, str]] = None, includes: Sequence[str] = ()
    ) -> None:
        """Write a stack fixture with platform-independent values and includes."""
        (tmp_path / (name + ".env")).write_text(
            yaml.safe_dump({"include": list(includes), "all": values or {}})
        )

    write("base", {"COLOR_MAPPING": "present", "ORDER": "/base"})
    write("first", {"FIRST": "present", "ORDER": "${ORDER}:/first"}, ["base"])
    write("second", {"SECOND": "present", "ORDER": "${ORDER}:/second"}, ["base"])
    write("app", {}, ["first", "second"])
    return clock, write


@pytest.mark.parametrize("platform,separator", [("linux", ":"), ("darwin", ":"), ("windows", ";")])
def test_repeated_loads_before_and_after_cache_expiration(
    discovery, platform: str, separator: str
) -> None:
    """Cache hits and expired entries retain the same complete include graph."""
    clock, _ = discovery
    first = env.load_environ("app", platform=platform)
    cached = env.load_environ("app", platform=platform)
    assert cached.sources[0] is first.sources[0]

    clock.now += util.CACHE_TIMEOUT + 1
    refreshed = env.load_environ("app", platform=platform)
    assert refreshed.sources[0] is not first.sources[0]
    for loaded in (first, cached, refreshed):
        assert loaded["COLOR_MAPPING"] == "present"
        assert [s.namespace() for s in loaded.sources] == ["base", "first", "second", "app"]
        assert env.resolve_environ(loaded)["ORDER"] == separator.join(
            ["/base", "/first", "/second"]
        )


def test_different_stacks_keep_shared_includes(discovery) -> None:
    """Independent loads must each discover their shared base."""
    first = env.load_environ("first")
    second = env.load_environ("second")
    assert first["COLOR_MAPPING"] == second["COLOR_MAPPING"] == "present"
    assert [s.namespace() for s in second.sources] == ["base", "second"]


@pytest.mark.parametrize("names", [("first", "second"), ("second", "first")])
@pytest.mark.parametrize("platform,separator", [("linux", ":"), ("darwin", ":"), ("windows", ";")])
def test_multiple_stacks_keep_order_and_deduplicate(
    discovery, names, platform: str, separator: str
) -> None:
    """Shared includes load once while explicit stack order controls accumulation."""
    clock, _ = discovery
    for _ in range(2):
        loaded = env.load_environ(names, platform=platform)
        assert [s.namespace() for s in loaded.sources] == ["base", *names]
        assert loaded["FIRST"] == loaded["SECOND"] == "present"
        assert env.resolve_environ(loaded)["ORDER"] == separator.join(
            ["/base"] + ["/" + name for name in names]
        )
        sources = env.get_sources(*names, envpath=os.environ["ENVPATH"])
        assert [s.namespace() for s in sources] == ["base", *names]
        clock.now += util.CACHE_TIMEOUT + 1


@pytest.mark.parametrize("includes", [["loop"], ["other"], ["loop.env"]])
def test_cycles_raise_and_do_not_poison_later_loads(discovery, includes) -> None:
    """Failed traversals leave no state that affects subsequent discovery."""
    _, write = discovery
    write("loop", includes=includes)
    write("other", includes=["loop"])
    for _ in range(2):
        with pytest.raises(ValueError, match="Cyclic dependency detected"):
            env.load_environ("loop")
    assert env.load_environ("first")["COLOR_MAPPING"] == "present"


def test_init_reloads_includes_and_revert_restores_environment(discovery, monkeypatch) -> None:
    """Repeated activation retains includes and revert restores the saved environment."""
    clock, _ = discovery
    monkeypatch.delenv("COLOR_MAPPING", raising=False)
    monkeypatch.setattr(env, "saved_environ", None)
    monkeypatch.setattr(sys, "path", list(sys.path))
    original = dict(os.environ)
    try:
        env.init("first")
        assert os.environ["COLOR_MAPPING"] == "present"
        os.environ.pop("COLOR_MAPPING")
        clock.now += util.CACHE_TIMEOUT + 1
        env.init("first")
        assert os.environ["COLOR_MAPPING"] == "present"
    finally:
        env.revert()
    assert dict(os.environ) == original
    assert env.load_environ("second")["COLOR_MAPPING"] == "present"


@pytest.mark.parametrize("platform,separator", [("linux", ":"), ("darwin", ":"), ("windows", ";")])
def test_cached_discovery_respects_each_loads_include_context(
    discovery, platform: str, separator: str
) -> None:
    """Cached sources distinguish standalone and composed include contexts."""
    # The second stack has different include context alone and after the first.
    standalone = env.load_environ("second", platform=platform)
    combined = env.load_environ(["first", "second"], platform=platform)
    repeated = env.load_environ("second", platform=platform)
    assert [s.namespace() for s in standalone.sources] == ["base", "second"]
    assert [s.namespace() for s in combined.sources] == ["base", "first", "second"]
    assert [s.namespace() for s in repeated.sources] == ["base", "second"]
    assert env.resolve_environ(combined)["ORDER"] == separator.join(["/base", "/first", "/second"])
    assert env.resolve_environ(repeated)["ORDER"] == separator.join(["/base", "/second"])


@pytest.mark.parametrize("relative_path", [False, True])
@pytest.mark.parametrize("qualified_include", [False, True])
@pytest.mark.parametrize("explicit_first", [False, True])
def test_path_qualified_stacks_do_not_hide_same_named_includes(
    discovery, tmp_path: Path, qualified_include: bool, explicit_first: bool, relative_path: bool
) -> None:
    """Explicit paths and ENVPATH names retain distinct discovery identities."""
    clock, write = discovery
    custom = tmp_path / "custom"
    custom.mkdir()
    custom_base = custom / "base.env"
    custom_base.write_text("all:\n  CUSTOM_ONLY: present\n")
    custom_name = str(custom_base.relative_to(tmp_path) if relative_path else custom_base)
    if qualified_include:
        write("custom_app", includes=[custom_name])
        custom_name = "custom_app"
    names = [custom_name, "app"] if explicit_first else ["app", custom_name]

    for elapsed in (0, util.CACHE_TIMEOUT + 1, 0):
        clock.now += elapsed
        loaded = env.load_environ(names)
        assert loaded["CUSTOM_ONLY"] == "present"
        assert loaded["COLOR_MAPPING"] == "present"


@pytest.mark.parametrize("cycle", [False, True])
def test_namespace_and_direct_filename_use_resolved_paths(
    discovery, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cycle: bool
) -> None:
    """Same-named files can layer, but returning to the active shared file is a cycle."""
    clock, write = discovery
    shared = tmp_path / "shared"
    shared.mkdir()
    write("base", {"LOCAL": "present", "VALUE": "local"})
    includes = ["base.env", "base"] if cycle else ["base.env"]
    shared_file = shared / "base.env"
    shared_file.write_text(
        yaml.safe_dump({"include": includes, "all": {"SHARED": "present", "VALUE": "shared"}})
    )
    monkeypatch.setenv("ENVPATH", str(shared))

    for elapsed in (0, 0, util.CACHE_TIMEOUT + 1):
        clock.now += elapsed
        if cycle:
            with pytest.raises(ValueError, match="Cyclic dependency detected"):
                env.load_environ("base")
        else:
            loaded = env.load_environ("base")
            assert loaded["LOCAL"] == loaded["SHARED"] == "present"
            assert loaded["VALUE"] == "shared"
            assert [Path(source.path).resolve() for source in loaded.sources] == [
                tmp_path / "base.env",
                shared_file,
            ]


@pytest.mark.parametrize("alias", ["./loop.env", "nested/../loop.env", "absolute"])
def test_cycle_detection_resolves_path_aliases(discovery, tmp_path: Path, alias: str) -> None:
    """A direct or indirect path back to the same active file must raise."""
    _, write = discovery
    (tmp_path / "nested").mkdir()
    target = str(tmp_path / "loop.env") if alias == "absolute" else alias
    write("loop", includes=[target])
    with pytest.raises(ValueError, match="Cyclic dependency detected"):
        env.load_environ("loop")


@pytest.mark.parametrize("direct_first", [False, True])
@pytest.mark.parametrize("via_include", [False, True])
def test_bare_filename_and_namespace_remain_distinct(
    discovery,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    direct_first: bool,
    via_include: bool,
) -> None:
    """A direct base.env must not suppress base lookup or load one file twice."""
    clock, write = discovery
    shared = tmp_path / "shared"
    shared.mkdir()
    write("base", {"LOCAL": "present", "ORDER": "/local"})
    (shared / "base.env").write_text("all:\n  SHARED: present\n")
    write("app", {"APP": "present"}, ["base"])
    names = ["base.env", "app"] if direct_first else ["app", "base.env"]
    if via_include:
        write("bundle", {}, names)
        names = ["bundle"]
    monkeypatch.setenv("ENVPATH", str(shared))
    for elapsed in (0, 0, util.CACHE_TIMEOUT + 1):
        clock.now += elapsed
        loaded = env.load_environ(names)
        assert loaded["LOCAL"] == loaded["SHARED"] == loaded["APP"] == "present"
        paths = [Path(source.path).resolve() for source in loaded.sources]
        assert len(paths) == len(set(paths)) == (4 if via_include else 3)


def test_trace_var_preserves_cached_source_order(discovery, tmp_path: Path) -> None:
    """Tracing the last definition must not reverse later source discovery."""
    scope = str(tmp_path)
    expected = ["base", "first"]
    assert [source.namespace() for source in env.get_sources("first", scope=scope)] == expected
    assert Path(env.trace_var("first", var="ORDER", scope=scope)) == tmp_path / "first.env"
    assert [source.namespace() for source in env.get_sources("first", scope=scope)] == expected


@pytest.mark.parametrize("mutation", ["reverse", "clear"])
def test_get_sources_list_mutation_does_not_change_cached_loads(
    discovery, tmp_path: Path, mutation: str
) -> None:
    """Callers can edit their result list without corrupting cached discovery."""
    sources = env.get_sources("app", scope=str(tmp_path), envpath=str(tmp_path))
    getattr(sources, mutation)()
    repeated = env.get_sources("app", scope=str(tmp_path), envpath=str(tmp_path))
    assert [source.namespace() for source in repeated] == ["base", "first", "second", "app"]
    loaded = env.load_environ("app", scope=str(tmp_path))
    assert [source.namespace() for source in loaded.sources] == ["base", "first", "second", "app"]
    assert loaded["COLOR_MAPPING"] == loaded["FIRST"] == loaded["SECOND"] == "present"


@pytest.mark.parametrize("spelling", ["base.env", "./base.env", "absolute"])
def test_direct_sources_preserve_filename_strings(discovery, tmp_path: Path, spelling: str) -> None:
    """Direct files retain their original string path and support Source.length()."""
    filename = str(tmp_path / "base.env") if spelling == "absolute" else spelling
    source = env.get_sources(filename, scope=str(tmp_path))[0]
    assert source.path == filename
    assert isinstance(source.path, str)
    assert source.length() == len(filename)
