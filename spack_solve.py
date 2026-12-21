"""
spack_solve.py: Concretize specs in parallel, and cache whether each one is
satisfiable.

The worker is in this module, not in build_spack_specs.py, so that a process
pool can pickle it by name.  macOS starts pool workers with spawn, which
imports the worker's module again in the child.

A cache entry is valid only for the same Spack, host architecture and solver
configuration.  In addition:

- A satisfiable result keeps a hash of each package in its solved DAG.  A
  change to another package does not invalidate it.
- An unsatisfiable result has no DAG, so it keeps a hash of all package
  repositories.  A change to any package invalidates it.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import sys
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import spack
import spack.concretize
import spack.config
import spack.error
import spack.repo
import spack.solver.asp
import spack.spec
import spack.util.parallel

# Increase when the entry format or the solver settings below change.
_CACHE_FORMAT = 1

# Solver settings for each solve.  They match
# ``spack concretize --fresh --deprecated`` in run.sh.
_OVERRIDES = (("concretizer:reuse", False), ("config:deprecated", True))

# Configuration sections that can change a solve.
_CONFIG_SECTIONS = ("compilers", "concretizer", "packages", "repos")


@dataclass
class SolveResult:
    """A Spack spec for which concretization has been attempted."""

    spec: str
    """The spec string that was concretized."""
    reason: str | None
    """None when the spec is satisfiable, else Spack's failure reason."""
    packages: tuple[str, ...] = ()
    """The package names in the solved DAG.  Empty when unsatisfiable."""


def solve(spec_str: str) -> SolveResult:
    """Concretize one spec alone."""
    print(f"==> concretizing: {spec_str}", file=sys.stderr)
    try:
        with spack.config.override(*_OVERRIDES[0]), spack.config.override(*_OVERRIDES[1]):
            concrete = spack.concretize.concretize_one(spack.spec.Spec(spec_str))
    except spack.solver.asp.InternalConcretizerError:
        # Spack raises this for its own bugs, not for a spec that cannot
        # be built.  It is a subclass of UnsatisfiableSpecError, so let it
        # through here, before it is cached as a property of the spec.
        raise
    except spack.error.UnsatisfiableSpecError as exc:
        return SolveResult(spec=spec_str, reason=str(exc))
    names = sorted({str(node.name) for node in concrete.traverse()})
    return SolveResult(spec=spec_str, reason=None, packages=tuple(names))


def _hash_tree(root: Path) -> str:
    """Compute the SHA256 of the contents of a directory."""
    digest = hashlib.sha256()
    files = sorted(
        path for path in root.rglob("*") if path.is_file() and "__pycache__" not in path.parts
    )
    for path in files:
        digest.update(str(path.relative_to(root)).encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


@functools.cache
def package_hash(package_name: str) -> str:
    """Hash the Spack package directory."""
    # For a name that no repository has, this is a path that does not exist.
    directory = Path(spack.repo.PATH.dirname_for_package_name(package_name))
    if not directory.is_dir():
        return "unknown"
    return _hash_tree(directory)


@functools.cache
def repos_hash() -> str:
    """Hash the packages of every repository that Spack uses, in order."""
    digest = hashlib.sha256()
    for repo in spack.repo.PATH.repos:
        digest.update(str(repo.namespace).encode())
        digest.update(b"\0")
        digest.update(_hash_tree(Path(repo.packages_path)).encode())
    return digest.hexdigest()


def _spack_commit() -> str | None:
    """Return the git commit of the running Spack, or None if it is not a git clone."""
    get_commit = getattr(spack, "get_spack_commit", None)
    return str(get_commit()) if get_commit is not None else None


def context_hash() -> str:
    """Hash what every solve depends on, except the package recipes."""
    config = {}
    for section in _CONFIG_SECTIONS:
        try:
            config[section] = spack.config.get(section)
        except spack.error.SpackError:
            config[section] = None
    context = {
        "format": _CACHE_FORMAT,
        "spack": str(spack.spack_version),
        "spack_commit": _spack_commit(),
        "arch": str(spack.spec.ArchSpec.default_arch()),
        "overrides": _OVERRIDES,
        "config": config,
    }
    encoded = json.dumps(context, sort_keys=True, default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


@dataclass
class SolveCache:
    """Solve results on disk, one JSON file for each spec and context."""

    directory: Path | None
    """Where the entries are.  None turns the cache off."""
    context: str = field(default_factory=context_hash)
    """The hash from context_hash(), which is part of every entry's file name."""
    used: set[Path] = field(default_factory=set)
    """The entries that this run read or wrote.  prune() keeps only these."""
    hits: int = 0
    """How many results came from the cache."""
    misses: int = 0
    """How many results needed a solve."""

    def _path(self, spec_str: str) -> Path | None:
        """Return the entry file for a spec, or None when the cache is off."""
        if self.directory is None:
            return None
        key = hashlib.sha256(f"{self.context}\0{spec_str}".encode()).hexdigest()
        return self.directory / f"{key}.json"

    def lookup(self, spec_str: str) -> SolveResult | None:
        """Return the cached result for a spec, or None to solve it again.

        An entry is out of date when a package recipe changed after the
        entry was written.  How this is checked depends on the result:

        - Satisfiable: the entry has a hash of each package in the solved
          DAG.  If one of these packages changed, the entry is out of date.
        - Unsatisfiable: there is no DAG, so any package can be the cause.
          The entry has one hash of all repositories.  If any package
          changed, the entry is out of date.
        """
        path = self._path(spec_str)
        if path is None or not path.is_file():
            return None
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if entry.get("spec") != spec_str:
            return None
        if entry["reason"] is None:
            packages: dict[str, str] = entry["packages"]
            if any(package_hash(name) != value for name, value in packages.items()):
                return None
            result = SolveResult(spec=spec_str, reason=None, packages=tuple(sorted(packages)))
        else:
            if entry.get("repos") != repos_hash():
                return None
            result = SolveResult(spec=spec_str, reason=str(entry["reason"]))
        self.used.add(path)
        return result

    def store(self, result: SolveResult) -> None:
        """Write a result, with the package hashes that lookup() checks."""
        path = self._path(result.spec)
        if path is None:
            return
        entry: dict[str, object] = {"spec": result.spec, "reason": result.reason}
        if result.reason is None:
            entry["packages"] = {name: package_hash(name) for name in result.packages}
        else:
            entry["repos"] = repos_hash()
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write, then rename, so that an interrupted run leaves no partial entry.
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False
        ) as handle:
            json.dump(entry, handle, indent=2, sort_keys=True)
        os.replace(handle.name, path)
        self.used.add(path)

    def prune(self) -> int:
        """Remove the entries that this run did not use.  Return how many."""
        if self.directory is None or not self.directory.is_dir():
            return 0
        removed = 0
        for path in self.directory.glob("*.json"):
            if path not in self.used:
                path.unlink()
                removed += 1
        return removed


def solve_many(specs: Iterable[str], cache: SolveCache, jobs: int | None) -> dict[str, str | None]:
    """Return, for each spec, None if satisfiable, else Spack's reason."""
    results: dict[str, str | None] = {}
    to_solve: list[str] = []
    for spec_str in dict.fromkeys(specs):
        cached = cache.lookup(spec_str)
        if cached is None:
            to_solve.append(spec_str)
        else:
            results[spec_str] = cached.reason
    cache.hits += len(results)
    cache.misses += len(to_solve)

    solved: Sequence[SolveResult]
    workers = min(len(to_solve), jobs or os.cpu_count() or 1)
    if workers <= 1:
        solved = [solve(spec_str) for spec_str in to_solve]
    else:
        with spack.util.parallel.make_concurrent_executor(workers) as executor:
            solved = list(executor.map(solve, to_solve))

    for result in solved:
        cache.store(result)
        results[result.spec] = result.reason
    return results
