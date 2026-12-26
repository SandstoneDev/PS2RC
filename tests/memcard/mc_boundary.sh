#!/bin/bash
set -eu
src=$(cd "$(dirname "$0")/../.." && pwd)
work=$2
mkdir -p "$work"
bin=$(mktemp "$work/mc_boundary_$1"_XXXXXX)
gcc -O1 -g -std=gnu11 -Wall -Wno-unused-function -Wno-format-truncation -I"$src/hle/core" -I"$src/runtime" \
 "$src/tests/memcard/mc_boundary.c" "$src/hle/core/hle_memcard.c" "$src/hle/host/hle_mcfs_host.c" \
 -Wl,--wrap=hle_plat_mc_rename,--wrap=hle_plat_mc_remove,--wrap=close,--wrap=pwrite,--wrap=hle_plat_mc_list,--wrap=hle_plat_mc_exists,--wrap=readdir,--wrap=closedir,--wrap=stat \
 -o "$bin"
card=$(mktemp -d "$work/card_$1"_XXXXXX)
"$bin" "$1" "$card"
if [ "$1" = copy_fail ]; then "$bin" recover_copy "$card"; fi
