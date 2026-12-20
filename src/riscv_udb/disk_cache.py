# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear

"""A disk cache of results that depend only on their input texts and the package code.

Each entry is a pickle. Its key is a hash of the input texts and of the package source code,
so a change to the data or to the code makes a new key. A wheel can hold entries for its
bundled data in ``riscv_udb/_cache``. Other entries go in the user cache directory. Set
``RISCV_UDB_CACHE_DIR`` to choose that directory. Set it to an empty value to disable the
cache, including the wheel entries.
"""

from __future__ import annotations

import contextlib
import copyreg
import hashlib
import io
import os
import pickle
import tempfile
from collections.abc import Callable, Iterable
from functools import cache
from importlib import resources
from pathlib import Path
from types import MappingProxyType
from typing import Any, TypeVar

_FORMAT = b"riscv-udb-cache-1"
# The user cache keeps at most this many entries. The oldest entries are removed first.
_MAX_ENTRIES = 256
_PACKAGE = Path(__file__).resolve().parent
# These directories hold data, not code that makes cached values.
_NOT_CODE = ("_data", "_cache", "generators/cpp_hart/runtime")

T = TypeVar("T")


def _read_only(value: dict[Any, Any]) -> MappingProxyType[Any, Any]:
    return MappingProxyType(value)


_DISPATCH = copyreg.dispatch_table.copy()
_DISPATCH[MappingProxyType] = lambda value: (_read_only, (dict(value),))


def cache_directory() -> Path | None:
    """Return the user cache directory, or None if the cache is disabled."""
    configured = os.environ.get("RISCV_UDB_CACHE_DIR")
    if configured == "" or _code_digest() is None:
        return None
    if configured is not None:
        return Path(configured)
    base = os.environ.get("XDG_CACHE_HOME")
    return (Path(base) if base else Path.home() / ".cache") / "riscv-udb"


@cache
def _code_digest() -> bytes | None:
    """Return a digest of the package code, or None if the code cannot be read."""
    from ruamel.yaml import version_info as yaml_version

    # The YAML parser makes the parsed documents, so its minor version is part of the key.
    digest = hashlib.blake2b(_FORMAT + repr(yaml_version[:2]).encode(), digest_size=16)
    files: list[tuple[str, str]] = []
    for directory, subdirectories, names in os.walk(_PACKAGE):
        relative = Path(directory).relative_to(_PACKAGE).as_posix()
        subdirectories[:] = [
            name
            for name in subdirectories
            if name != "__pycache__"
            and (f"{relative}/{name}" if relative != "." else name) not in _NOT_CODE
        ]
        files.extend((relative, name) for name in names if name.endswith(".py"))
    try:
        for relative, name in sorted(files):
            path = _PACKAGE / relative / name
            digest.update(f"{relative}/{name}".encode() + b"\0" + path.read_bytes())
    except OSError:
        return None
    return digest.digest()


def cache_key(kind: str, texts: Iterable[tuple[str, str]]) -> str:
    """Return a key for a value of *kind* that is made from *texts* (name and text pairs)."""
    # A disabled cache uses no keys, so it does not read the package code.
    code = _code_digest() if cache_directory() is not None else None
    digest = hashlib.blake2b(code or b"", digest_size=20)
    digest.update(kind.encode())
    for name, text in texts:
        digest.update(b"\0" + name.encode() + b"\0" + text.encode())
    return f"{kind}-{digest.hexdigest()}"


def load(key: str) -> Any | None:
    """Return the cached value for *key*, or None."""
    directory = cache_directory()
    if directory is None:
        return None
    bundled = resources.files("riscv_udb").joinpath("_cache", f"{key}.pickle")
    for path in (bundled, directory / f"{key}.pickle"):
        try:
            with path.open("rb") as stream:
                return pickle.load(stream)
        except Exception:  # noqa: BLE001, S112 - a missing or bad entry is rebuilt
            continue
    return None


def store(key: str, value: Any) -> None:
    """Try to store *value* for *key*. Errors are ignored, because the cache is optional."""
    directory = cache_directory()
    if directory is None:
        return
    temporary: Path | None = None
    try:
        buffer = io.BytesIO()
        pickler = pickle.Pickler(buffer, protocol=pickle.HIGHEST_PROTOCOL)
        pickler.dispatch_table = _DISPATCH
        pickler.dump(value)
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=directory, suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(buffer.getvalue())
        os.replace(temporary, directory / f"{key}.pickle")
        temporary = None
        entries = sorted(directory.glob("*.pickle"), key=lambda path: path.stat().st_mtime)
        for path in entries[:-_MAX_ENTRIES]:
            path.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001, S110
        pass
    finally:
        if temporary is not None:
            with contextlib.suppress(OSError):
                temporary.unlink()


def cached(key: str, build: Callable[[], T]) -> T:
    """Return the cached value for *key*, or build it and try to store it."""
    value = load(key)
    if value is None:
        value = build()
        store(key, value)
    return value
