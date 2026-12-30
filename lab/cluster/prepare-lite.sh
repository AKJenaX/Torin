#!/usr/bin/env bash
# Future disposable Linux host only. No cluster creation, sysctl changes or credentials.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
if [[ $# != 1 || $1 != --prepare-source ]]; then
    echo "Usage: bash prepare-lite.sh --prepare-source (fresh Linux lab host only)" >&2
    exit 2
fi
python3 lite_host.py
pin="$(python3 -c 'from lite import PIN; print(PIN)')"
dest="../.runtime/lite-full-$pin"
mkdir -p ../.runtime
mkdir "$dest" # Never reuse a partial or pre-existing checkout.
git init --quiet "$dest"
git -C "$dest" remote add origin https://github.com/SREGym/SREGym.git
git -C "$dest" fetch --depth=1 origin "$pin"
git -C "$dest" checkout --detach "$pin"
git -C "$dest" submodule update --init --recursive
python3 lite_host.py --source "$dest"
(
    cd "$dest"
    unset VIRTUAL_ENV UV_PROJECT_ENVIRONMENT
    uv sync --frozen --python 3.12
)
python3 lite_host.py --source "$dest"
echo "Source and Python environment prepared. No cluster created."
