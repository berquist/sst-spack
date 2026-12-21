#!/usr/bin/env -S spack python

"""
build_spack_specs.py: Build a set of Spack specs that can exhaustively test
the packaging of SST (core, elements, macro) via Spack.

Which variants exist and the valid combinations are derived from the
package.py files in the active Spack repository.
"""

from __future__ import annotations

import argparse
import subprocess as sp
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import spack.repo
import spack.spec
import spack.variant

# spack python runs the script with runpy.run_path, which does not put the
# script's directory on sys.path.
_SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_SCRIPT_DIR))

from spack_solve import SolveCache, solve_many

_PACKAGES = ("sst-core", "sst-elements", "sst-macro")
_DEFAULT_CACHE_DIR = _SCRIPT_DIR / ".spack-solve-cache"


@dataclass(frozen=True)
class Target:
    """A package to test."""

    name: str
    """The Spack package name, such as ``sst-elements``."""
    version: str
    """The package version to test."""
    compiler_spec: str
    """A compiler constraint for the root, such as ``%gcc@13``, or ``""`` for no constraint."""
    dependencies: list[str]
    """Dependency constraints, such as ``^python@3.12``, that every spec gets."""
    variants: list[str]
    """The boolean variants that the package declares at this version."""

    def spec(self, variant_flags: Sequence[str]) -> str:
        """Form the spec string with the given variant flags."""
        # The compiler comes directly after the root.  After a ``^dep`` it
        # would constrain that dependency, not the root.
        return combine_flags(
            (f"{self.name}@{self.version}", self.compiler_spec, *variant_flags, *self.dependencies)
        )

    def all_set(self, enabled: Sequence[str]) -> str:
        """Return the spec with every variant set: on if in ``enabled``, else off."""
        return self.spec([f"+{v}" if v in enabled else f"~{v}" for v in self.variants])


def combine_flags(flags: Sequence[str]) -> str:
    """Join the non-empty flags with spaces."""
    return " ".join(flag for flag in flags if flag)


def bool_variants(package_name: str, version: str) -> list[str]:
    """Return the boolean variants a package declares at a version."""
    pkg_cls = spack.repo.PATH.get_pkg_class(package_name)
    at_version = spack.spec.Spec(f"{package_name}@{version}")
    names = []
    for variant_name in sorted(pkg_cls.variant_names()):
        for when, variant in pkg_cls.variant_definitions(variant_name):
            is_bool = variant.variant_type == spack.variant.VariantType.BOOL
            if is_bool and at_version.intersects(when):
                names.append(str(variant_name))
                break
    return names


def dependency_constraints(package_name: str, dependency: str, constraint: str) -> list[str]:
    """Return the spec fragments that apply ``constraint`` to a direct dependency.

    The result follows the ``depends_on(dependency, when=...)`` directives of
    the package ``name``:

    - No directives: ``[]``.  The package does not depend on ``dependency``
      directly, so there is nothing to constrain.
    - A directive with no ``when=``: ``["^<constraint>"]``.  The dependency
      is always there.
    - Only directives with ``when=``: one conditional edge for each
      condition, ``["^[when='<condition>'] <constraint>", ...]``.  The
      constraint then applies only when the package has the dependency.

    A plain ``^<constraint>`` is wrong in the last case.  It requires
    the dependency, and so it also requires the condition.  For
    example, sst-macro depends on sst-core only with ``+core``, so a
    plain ``^sst-core@...`` makes every sst-macro spec ``+core``, and
    the specs with ``~core`` fail to concretize.
    """
    pkg_cls = spack.repo.PATH.get_pkg_class(package_name)
    conditions = [str(when) for when, deps in pkg_cls.dependencies.items() if dependency in deps]
    if not conditions:
        return []
    if "" in conditions:
        return [f"^{constraint}"]
    return [f"^[when='{when}'] {constraint}" for when in dict.fromkeys(conditions)]


def missing_dependency_reason(target: Target, variant: str) -> str | None:
    """Find a variant that gates dependencies at other versions, but not at this one.

    An example: ``depends_on("goblin-hmc-sim", when="+goblin @:16.1.0")``.  The
    package then supports ``+goblin`` only up to 16.1.0, even though Spack
    accepts ``+goblin`` at newer versions.
    """
    pkg_cls = spack.repo.PATH.get_pkg_class(target.name)
    enabled = spack.spec.Spec(f"+{variant}")
    gated = [when for when in pkg_cls.dependencies if when.satisfies(enabled)]
    if not gated:
        return None
    candidate = spack.spec.Spec(f"{target.name}@{target.version}+{variant}")
    if any(candidate.intersects(when) for when in gated):
        return None
    conditions = ", ".join(f"'{when}'" for when in gated)
    return f"its dependencies apply only when {conditions}"


def add_specs(
    *,
    sst_version: str,
    python_version: str,
    compiler_spec: str | None,
    cache: SolveCache,
    jobs: int | None,
    dropped: list[str],
) -> list[str]:
    """Form the list of specs to install in the env."""
    python_dep = f"^python@{python_version}"
    targets = [
        Target(
            name=name,
            version=sst_version,
            compiler_spec=compiler_spec or "",
            # re-specifying Python for elements and macro because the run
            # requirement is separate from core linkage, and it is safest to
            # keep them in sync
            dependencies=[
                *dependency_constraints(name, "sst-core", f"sst-core@{sst_version}"),
                python_dep,
            ],
            variants=bool_variants(name, sst_version),
        )
        for name in _PACKAGES
    ]

    # Phase 1: a variant is not valid at this version if its dependencies stop
    # at an earlier version, or if it cannot be enabled alone, with the other
    # variants at their defaults.
    singles: dict[tuple[str, str], str] = {}
    for target in targets:
        for variant in target.variants:
            reason = missing_dependency_reason(target, variant)
            if reason is None:
                singles[(target.name, variant)] = target.spec([f"+{variant}"])
            else:
                dropped.append(f"{target.name}@{target.version} +{variant}: {reason}")
    single_results = solve_many(singles.values(), cache, jobs)
    usable: dict[str, list[str]] = {target.name: [] for target in targets}
    for (name, variant), spec_str in singles.items():
        reason = single_results[spec_str]
        if reason is None:
            usable[name].append(variant)
        else:
            dropped.append(f"{spec_str}: {reason}")

    # Phase 2: all usable variants on, and all variants off.
    all_on = {target.name: target.all_set(usable[target.name]) for target in targets}
    all_off = {target.name: target.all_set([]) for target in targets}
    combined_results = solve_many([*all_on.values(), *all_off.values()], cache, jobs)

    specs: list[str] = []
    for target in targets:
        # Phase 3, only when the usable variants do not all fit together: add
        # them one at a time, and keep each one that still fits.
        enabled = list(usable[target.name])
        if combined_results[all_on[target.name]] is not None:
            enabled = []
            for variant in usable[target.name]:
                trial = target.all_set([*enabled, variant])
                if solve_many([trial], cache, jobs)[trial] is None:
                    enabled.append(variant)
        specs.append(target.all_set(enabled))

        off_reason = combined_results[all_off[target.name]]
        if off_reason is None:
            specs.append(all_off[target.name])
        else:
            dropped.append(f"{all_off[target.name]}: {off_reason}")

        # A usable variant that does not fit with the others gets a spec of its own.
        specs.extend(singles[(target.name, v)] for v in usable[target.name] if v not in enabled)
    return specs


def main() -> int:
    """Generate the specs, report what was left out, and add the specs to the env."""
    parser = argparse.ArgumentParser()
    parser.add_argument("sst_version", type=str)
    parser.add_argument("python_version", type=str)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--compiler-spec", type=str, default=None)
    parser.add_argument(
        "--jobs",
        type=int,
        default=None,
        help="number of solves to run at the same time (default: number of CPUs)",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=_DEFAULT_CACHE_DIR,
        help=f"where to keep solve results (default: {_DEFAULT_CACHE_DIR})",
    )
    parser.add_argument("--no-cache", action="store_true", help="do not read or write the cache")
    parser.add_argument(
        "--prune",
        action="store_true",
        help="remove the cache entries that this run did not use",
    )
    args = parser.parse_args()

    cache = SolveCache(directory=None if args.no_cache else args.cache_dir)
    dropped: list[str] = []
    specs = add_specs(
        sst_version=args.sst_version,
        python_version=args.python_version,
        compiler_spec=args.compiler_spec,
        cache=cache,
        jobs=args.jobs,
        dropped=dropped,
    )

    for line in dropped:
        print(f"==> left out: {line}", file=sys.stderr)
    print(f"==> solves: {cache.hits} from cache, {cache.misses} run", file=sys.stderr)
    if args.prune:
        print(f"==> pruned {cache.prune()} unused cache entries", file=sys.stderr)

    if args.dry_run:
        for spec in specs:
            print(spec)
    else:
        for spec in specs:
            _ = sp.run(["spack", "add", spec], check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
