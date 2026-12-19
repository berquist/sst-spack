#!/usr/bin/env bash

# install_os_deps.sh: Install dependencies at the operating system level
# needed for GitHub CI runs.

set -eu -o pipefail

export DEBIAN_FRONTEND=noninteractive
if command -v brew; then
    brew list
    # Problems with Python overwriting files in /usr/local/bin
    # brew update
    # brew upgrade
    python -m pip install pyyaml
elif command -v dnf > /dev/null 2>&1; then
    # shellcheck source=/dev/null
    el_major="$(. /etc/os-release && echo "${VERSION_ID%%.*}")"
    dnf upgrade -y
    # ccache comes from EPEL, which needs PowerTools/CRB for its
    # dependencies.
    dnf install -y 'dnf-command(config-manager)'
    if [[ "${el_major}" -eq 8 ]]; then
        dnf config-manager -y --set-enabled powertools
    else
        dnf config-manager -y --set-enabled crb
    fi
    dnf install -y epel-release
    # EL 8 and 9 have Python 3.12 as an extra stream.  In EL 10, Python
    # 3.12 is the default python3.
    if [[ "${el_major}" -ge 10 ]]; then
        python_pkg=python3
    else
        python_pkg=python3.12
    fi
    dnf install -y \
        bzip2 \
        ccache \
        findutils \
        gcc-c++ \
        gcc-gfortran \
        git \
        patch \
        "${python_pkg}" \
        "${python_pkg}-pip" \
        "${python_pkg}-pyyaml" \
        unzip \
        xz
elif command -v apt-get > /dev/null 2>&1; then
    apt-get update -y --no-install-recommends
    apt-get install -y --no-install-recommends \
        bzip2 \
        ccache \
        g++ \
        gcc \
        gfortran \
        git \
        patch \
        python3 \
        python3-yaml \
        unzip \
        xz-utils
elif command -v pacman > /dev/null 2>&1; then
    pacman -Syu --noconfirm
    pacman -S --noconfirm \
        ccache \
        findutils \
        gcc-fortran \
        git \
        python \
        python-pip \
        python-pyyaml
fi
