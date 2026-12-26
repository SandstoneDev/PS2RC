#!/bin/bash
# Portable host replay of actual transport/controller sources. Every fake ms0: lives below a fresh owned /tmp.
set -eu
src=$(cd "$(dirname "$0")/../.." && pwd)
tests="$src/tests/native_saves"
if [ "$1" = build ]; then
 work=$(mktemp -d "${TMPDIR:-/tmp}/ps2rc-native-XXXXXXXX")
 # Optional source override supports immutable prepatch/mutation proof without changing product files.
 controller_source="$src/hle/psp/hle_native_psp.c"
 if [ -n "${2:-}" ]; then cp "$2" "$work/controller_source.c";controller_source="$work/controller_source.c";fi
 gcc -std=gnu11 -O1 -g -Wall -Wextra -Werror -I"$tests/utility_fake" -I"$src/hle/psp" \
  "$tests/utility_fixture.c" "$src/hle/psp/hle_savedata_psp.c" -o "$work/utility"
 gcc -std=gnu11 -O1 -g -Wall -Wno-unused-function -Wno-misleading-indentation -Wno-format-truncation \
  -I"$tests/controller_fake" -I"$tests/utility_fake" -I"$src/hle/core" -I"$src/hle/psp" -I"$src/runtime" \
  "$tests/controller_fixture.c" "$controller_source" "$src/hle/psp/hle_savedata_psp.c" \
  "$src/hle/core/hle_memcard.c" "$src/hle/host/hle_mcfs_host.c" "$src/hle/core/hle_save_tree.c" "$src/hle/core/hle_card_store.c" \
  -Wl,--wrap=hle_plat_mc_config,--wrap=rename -o "$work/controller"
 printf 'WORK=%s\n' "$work"
 exit 0
fi
kind=$1
scenario=$2
work=$3
if [ "$kind" = utility ]; then "$work/utility" "$scenario"; exit 0; fi
test "$kind" = controller
root=$(mktemp -d "$work/${scenario}_XXXXXXXX")
run() { "$work/controller" "$1" "$root"; }
native_a="$root/ms0:/PSP/SAVEDATA/P2RC1234ABCDCARD1A"
native_b="$root/ms0:/PSP/SAVEDATA/P2RC1234ABCDCARD1B"
state="$root/ms0:/PSP/PS2RC/FIXTURE"
case "$scenario" in
 locator_renamed_eboot) run locator_renamed_eboot ;;
 fd_pressure) run fd_pressure ;;
 blank|legacy_metadata|legacy_recover|legacy_deep|locator_mdir_relative|locator_mdir_absolute|locator_ddir_shared|locator_ddir_relative|locator_current_eboot|locator_iso_relative|locator_iso_no_base|locator_missing|locator_no_hint|locator_forbidden|locator_traversal|locator_ddir_traversal|locator_disc0|locator_truncated|locator_io) run "$scenario" ;;
 locator_ddir_current|locator_ddir_iso_no_base) run "$scenario" ;;
 locator_overlap_namespace|locator_overlap_state|locator_overlap_casefold|locator_overlap_sibling) run "$scenario" ;;
 locator_authoritative) run write_home;run "$scenario" ;;
 fat_rounds) run rounds ;;
 repeat_same_time_restart)
  export PS2RC_FIXTURE_FIXED_TIME=1000000
  run write_home
  run read_native
  run read_native
  run read_native
  ;;
 home_native_restart)
  run write_home
  mv "$state" "${state}_local_archived"
  run read_native
  ;;
 budget)
  run write_home
  before=$(sha256sum "$native_a/DATA.BIN")
  run budget
  test "$before" = "$(sha256sum "$native_a/DATA.BIN")"
  run checkpoint_budget
  run read_native
  ;;
 conflict) run write_home;run conflict ;;
 partial_native_only)
  mkdir -p "$native_a"
  printf 'OWNED SFO FIXTURE' > "$native_a/PARAM.SFO"
  printf 'OWNED ICON FIXTURE' > "$native_a/ICON0.PNG"
  before=$(sha256sum "$native_a/PARAM.SFO" "$native_a/ICON0.PNG")
  run partial_native_only
  test "$before" = "$(sha256sum "$native_a/PARAM.SFO" "$native_a/ICON0.PNG")"
  test ! -e "$native_a/DATA.BIN"
  ;;
 partial_native_fallback)
  run write_home
  cp -r "$native_a" "$native_b"
  mv "$state" "${state}_local_archived"
  mv "$native_a/DATA.BIN" "$root/partial_DATA.fixture_backup"
  printf 'OWNED SFO FIXTURE' > "$native_a/PARAM.SFO"
  printf 'OWNED ICON FIXTURE' > "$native_a/ICON0.PNG"
  before=$(sha256sum "$native_a/PARAM.SFO" "$native_a/ICON0.PNG" "$root/partial_DATA.fixture_backup")
  run read_native
  test "$before" = "$(sha256sum "$native_a/PARAM.SFO" "$native_a/ICON0.PNG" "$root/partial_DATA.fixture_backup")"
  test ! -e "$native_a/DATA.BIN"
  ;;
 sdk_broken_fallback|sdk_unknown_fatal)
  run write_home
  cp -r "$native_a" "$native_b"
  mv "$state" "${state}_local_archived"
  run "$scenario"
  ;;
 corrupt_header|corrupt_count|corrupt_both)
  run write_home
  cp -r "$native_a" "$native_b"
  mv "$state" "${state}_local_archived"
  python3 - "$native_a/DATA.BIN" "$native_b/DATA.BIN" "$scenario" <<'PY'
import sys
from pathlib import Path
a,b=map(Path,sys.argv[1:3])
value=bytearray(a.read_bytes())
if sys.argv[3]=='corrupt_count': value[26:28]=b'\0\0'
else: value[0]^=1
a.write_bytes(value)
if sys.argv[3]=='corrupt_both': b.write_bytes(value)
PY
  if [ "$scenario" = corrupt_both ]; then run corrupt_both;else run read_native;fi
  ;;
 *) printf 'Unknown owned scenario: %s\n' "$scenario" >&2;exit 2 ;;
esac
