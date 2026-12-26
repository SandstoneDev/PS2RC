#!/bin/bash
set -eu
src=$(cd "$(dirname "$0")/../.." && pwd)
work=$1
sdk=${2:-${PSPDEV:-}}
if [ -z "$sdk" ]; then sdk=$(psp-config --pspdev-path); fi
for file in hle/core/hle_memcard.c hle/psp/hle_mcfs_psp.c; do
 "$sdk/bin/psp-gcc" -DHLE_PSP -D_PSP_FW_VERSION=660 -G0 -O2 -std=gnu11 -Wall -Werror -Wno-format -Wno-format-truncation \
  -I"$src/hle/core" -I"$src/runtime" -I"$sdk/psp/sdk/include" \
  -c "$src/$file" -o "$work/$(basename "$file" .c).o"
done
"$sdk/bin/psp-size" "$work/hle_memcard.o" "$work/hle_mcfs_psp.o"
