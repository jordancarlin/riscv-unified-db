# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear

from pathlib import Path
from types import MappingProxyType

import pytest

from riscv_udb import disk_cache as cache

ROOT = Path(__file__).parents[2]


@pytest.fixture
def cache_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("RISCV_UDB_CACHE_DIR", str(tmp_path))
    return tmp_path


def test_key_depends_on_kind_names_and_texts():
    key = cache.cache_key("group", [("a.yaml", "x: 1")])
    assert key == cache.cache_key("group", [("a.yaml", "x: 1")])
    assert key != cache.cache_key("idl", [("a.yaml", "x: 1")])
    assert key != cache.cache_key("group", [("b.yaml", "x: 1")])
    assert key != cache.cache_key("group", [("a.yaml", "x: 2")])


def test_round_trip_keeps_read_only_mappings(cache_dir):
    value = {"doc": MappingProxyType({"a": (1, MappingProxyType({"b": 2}))})}
    calls = []

    def build():
        calls.append(1)
        return value

    assert cache.cached("test-1", build) == value
    loaded = cache.cached("test-1", build)
    assert calls == [1]
    assert isinstance(loaded["doc"], MappingProxyType)
    assert isinstance(loaded["doc"]["a"][1], MappingProxyType)


def test_bad_entry_is_rebuilt(cache_dir):
    (cache_dir / "test-2.pickle").write_bytes(b"not a pickle")
    assert cache.cached("test-2", lambda: 5) == 5
    assert cache.load("test-2") == 5


def test_empty_directory_setting_disables_the_cache(monkeypatch):
    monkeypatch.setenv("RISCV_UDB_CACHE_DIR", "")
    calls = []
    cache.store("test-3", 1)
    assert cache.load("test-3") is None
    assert cache.cached("test-3", lambda: calls.append(1) or 2) == 2
    assert calls == [1]


def _bundled_results():
    from riscv_udb import Database
    from riscv_udb.architecture.compiler.globals import global_ast
    from riscv_udb.generators import generate_config_header

    database = Database.bundled()
    architecture = database.configure(ROOT / "cfgs/mc100-32-full-example.yaml")
    check = architecture.check()
    return (
        check.status,
        [item.message for item in check.diagnostics],
        generate_config_header(architecture, "c"),
        sorted(str(item) for item in architecture.possible_extensions),
        database.unconfigured.check().status,
        type(global_ast(database)),
    )


@pytest.mark.slow
def test_warm_run_matches_cold_run_and_skips_the_work(cache_dir, monkeypatch):
    # Another test in this process can have loaded the shared bundled database.
    monkeypatch.setattr("riscv_udb.database.database._bundled", None)
    cold = _bundled_results()
    kinds = {path.name.rsplit("-", 1)[0] for path in cache_dir.glob("*.pickle")}
    assert kinds == {"group", "architecture-invariants", "conditions", "idl"}

    def fail(*args, **kwargs):
        raise AssertionError("the cache entry was not used")

    monkeypatch.setattr("riscv_udb.database.database._resolve_group", fail)
    monkeypatch.setattr("riscv_udb.architecture.compiler.environment.condition_symbol_table", fail)
    monkeypatch.setattr("riscv_udb.architecture.compiler.globals.parse_isa", fail)
    monkeypatch.setattr("riscv_udb.database.database._bundled", None)
    assert _bundled_results() == cold
