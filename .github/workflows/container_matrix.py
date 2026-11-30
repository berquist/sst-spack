#!/usr/bin/env python3
"""Print the job matrix for build-inside-spack-on-containers.yml.

The output is one line, ``include=<JSON>``, for ``$GITHUB_OUTPUT``.

The full matrix is the cross product of all images, SST versions and Python
versions.  The pairwise matrix has each (image, SST version) pair once, and
alternates the Python version so that each (image, Python version) pair and
each (SST version, Python version) pair also occurs at least once.
"""

from __future__ import annotations

import argparse
import itertools
import json
import sys

IMAGES = [
    # Can't use default GCC 16 with Pin
    # https://github.com/berquist/sst-spack/issues/24
    #
    # "archlinux:base-devel-20261213.0.638843@sha256:77c25013573c376b92eb96021aa0e2920d7430c0cb81c44dcfe98838d4b05b4a",
    "rockylinux/rockylinux:8.10.20240528@sha256:e8a49c5403b687db05d4d67333fa45808fbe74f36e683cec7abb1f7d0f2338c6",
    "rockylinux/rockylinux:9.9.20261112.0@sha256:bb5755f96bec05ff26165e779ec843d7167544be9e50770508f307019a6d05c4",
    "rockylinux/rockylinux:10.3.20261112.0@sha256:d24beedc58f79b9e0e9289fedaa4fcbcbe692b1438883a86f177fd7c51053ca8",
    "ubuntu:jammy-20260930@sha256:0a9887931b0e38af2e3487ed39e29436b0535c4f3f52e57745baaf79d1898956",
    "ubuntu:noble-20260905@sha256:a053cbffda9d424679c103c5b4f452297efc3774a1e491c110289f726fbb5d34",
    # Can't use default GCC 15 with Pin
    # https://github.com/berquist/sst-spack/issues/24
    #
    # "ubuntu:resolute-20260912@sha256:da6fc2be547864451aa253836dd926da33623312df4a9a243e35dc877c378a78",
]
SST_SPACK_VERSIONS = ["16.0.0", "16.1.0", "develop"]
PYTHON_VERSIONS = ["3.9", "3.14"]


def full_matrix() -> list[dict[str, str]]:
    return [
        {"image": image, "sst-spack-version": sst, "python-version": python}
        for image, sst, python in itertools.product(IMAGES, SST_SPACK_VERSIONS, PYTHON_VERSIONS)
    ]


def pairwise_matrix() -> list[dict[str, str]]:
    return [
        {
            "image": image,
            "sst-spack-version": sst,
            "python-version": PYTHON_VERSIONS[(i + j) % len(PYTHON_VERSIONS)],
        }
        for i, image in enumerate(IMAGES)
        for j, sst in enumerate(SST_SPACK_VERSIONS)
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="Print the job matrix for the container builds.")
    parser.add_argument(
        "--mode",
        choices=["full", "pairwise"],
        required=True,
        help="which matrix to print",
    )
    args = parser.parse_args()
    unpinned = [image for image in IMAGES if "@sha256:" not in image]
    if unpinned:
        sys.exit(f"images without a digest: {', '.join(unpinned)}")
    matrix = full_matrix() if args.mode == "full" else pairwise_matrix()
    print(f"include={json.dumps(matrix, separators=(',', ':'))}")


if __name__ == "__main__":
    main()
