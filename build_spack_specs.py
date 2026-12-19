#!/usr/bin/env python

"""
build_spack_specs.py: Build a set of Spack specs that can exhaustively test
the packaging of SST (core, elements, macro) via Spack.
"""

import platform
import shlex
import subprocess as sp
from collections.abc import Sequence
from typing import Optional

# TODO consider building MPI independently of all other variants
_SAFE_VARIANTS_CORE = ["hdf5", "pdes_mpi", "preview", "profile", "trackevents", "trackperf", "zlib"]
# dramsim2 vs. dramsim3
# pin ~darwin
_SAFE_VARIANTS_ELEMENTS = [
    # TODO broken on modern compilers
    # "flashdimmsim",
    "goblin",
    # TODO problem on macOS
    # "hbm",
    # TODO requires dramsim2 and nvdimmsim
    # "hybridsim",
    "otf2",
    # TODO broken on modern compilers
    # "nvdimmsim",
    # TODO broken on modern compilers
    # "ramulator",
]
_UNSAFE_VARIANTS_ELEMENTS = [
    "dramsim2",
    "dramsim3",
    "flashdimmsim",
    "hbm",
    "hybridsim",
    "nvdimmsim",
    "otf",
    "ramulator",
]
# _SAFE_VARIANTS_MACRO = []


def make_all_variants(flags: Sequence[str], enable: bool) -> list[str]:
    enable_or_disable = "+" if enable else "~"
    return [f"{enable_or_disable}{flag}" for flag in flags]


def combine_flags(flags: Sequence[str]) -> str:
    return " ".join(flag for flag in flags if flag)


def make_all_core_variants(version: str) -> list[str]:
    if version >= "14.0.0":
        variants = _SAFE_VARIANTS_CORE + ["curses"]
    else:
        variants = _SAFE_VARIANTS_CORE
    return [
        combine_flags(flags)
        for flags in [make_all_variants(variants, True), make_all_variants(variants, False)]
    ]


def make_all_elements_variants(version: str) -> list[str]:
    unsafe_variants = make_all_variants(_UNSAFE_VARIANTS_ELEMENTS, False)
    created_variant_lines = [
        make_all_variants(_SAFE_VARIANTS_ELEMENTS, True) + unsafe_variants,
        make_all_variants(_SAFE_VARIANTS_ELEMENTS, False) + unsafe_variants,
        # TODO broken
        # make_all_variants(["dramsim2"], True),
        # TODO broken
        # make_all_variants(["dramsim3"], True),
        # TODO not supported?
        # make_all_variants(["otf"], True),
    ]
    if platform.system() == "Linux":
        created_variant_lines.append(
            make_all_variants(["pin"], True) + unsafe_variants,
        )
        if version > "14.1.0":
            created_variant_lines.append(
                make_all_variants(["ariel_mpi"], True) + unsafe_variants,
            )

    return [combine_flags(flags) for flags in created_variant_lines]


def add_specs(
    *,
    sst_version: str,
    python_version: str,
    compiler_spec: Optional[str],  # ruff: ignore[FA100]
    add_elements: bool = True,
    add_macro: bool = True,
) -> list[str]:
    """Form the list of specs to install in the env."""
    specs: list[str] = []
    constraints = ""
    if compiler_spec is None:
        compiler_spec = ""
    specs.extend(
        combine_flags(
            (
                f"sst-core@{sst_version}",
                variant_line,
                constraints,
                f"^python@{python_version}",
                compiler_spec,
            )
        )
        for variant_line in make_all_core_variants(sst_version)
    )
    if add_elements:
        specs.extend(
            combine_flags(
                (
                    f"sst-elements@{sst_version}",
                    variant_line,
                    constraints,
                    f"^sst-core@{sst_version}",
                    # re-specifying Python for elements because run requirement is
                    # separate from core linkage, and it is safest to keep them in
                    # sync
                    f"^python@{python_version}",
                    compiler_spec,
                )
            )
            for variant_line in make_all_elements_variants(sst_version)
        )
    if add_macro:  # ruff: ignore[SIM102]
        # TODO this is because the binutils dependency isn't compiling
        # properly on Tahoe + apple-clang@21; not sure yet which is the
        # controlling variable
        if platform.system() != "Darwin":
            specs.extend(
                (
                    f"sst-macro@{sst_version} +core ^sst-core@{sst_version}+pdes_mpi ^python@{python_version} {compiler_spec}",
                    f"sst-macro@{sst_version} +pdes_mpi ^python@{python_version} {compiler_spec}",
                    f"sst-macro@{sst_version} ~core ~pdes_mpi ^python@{python_version} {compiler_spec}",
                    # pdes_mpi requires core, so this spec will never be satisfiable
                    # f"sst-macro@{sst_version} ~core +pdes_mpi {compiler_spec}",
                )
            )

    return specs


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("sst_version", type=str)
    parser.add_argument("python_version", type=str)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--compiler-spec", type=str, default=None)
    args = parser.parse_args()

    specs = add_specs(
        sst_version=args.sst_version,
        python_version=args.python_version,
        compiler_spec=args.compiler_spec,
        add_elements=True,
        add_macro=True,
    )
    if args.dry_run:
        from pprint import pprint

        pprint(specs)
    else:
        for spec in specs:
            spec_tokens = shlex.split(spec)
            _ = sp.run(["spack", "add"] + spec_tokens, check=True)
