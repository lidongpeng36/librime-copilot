#!/bin/bash
# Check a staged release before it is archived.
#
#   tools/release/verify.sh STAGE [LIBRIME_LIB_DIR]
#
# Each check is one that has actually been wrong: the deployment target
# (minos 27.0 on a dylib meant for 26), a build-machine LC_RPATH, a dependency
# outside the system and librime. With LIBRIME_LIB_DIR, also dlopen the plugin
# and run the builder end to end against that librime.
set -euo pipefail
: "${DEPLOYMENT_TARGET:=26.0}"
: "${ARCH:=arm64}"
stage="$(cd "$1" && pwd)"
lib_dir="${2:-}"
SQUIRREL_FRAMEWORKS="/Library/Input Methods/Squirrel.app/Contents/Frameworks"
plugin="$stage/lib/rime-plugins/librime-copilot.dylib"
fail=0
bad() { echo "FAIL: $*" >&2; fail=1; }

for f in "$plugin" "$stage/bin/build_copilot" "$stage/bin/dump_copilot"; do
  rel="${f#$stage/}"
  archs="$(lipo -archs "$f")"
  [[ "$archs" == "$ARCH" ]] || bad "$rel: architectures '$archs', want '$ARCH'"
  minos="$(vtool -show-build "$f" | awk '/minos/ {print $2; exit}')"
  [[ "$minos" == "$DEPLOYMENT_TARGET" ]] || bad "$rel: minos $minos, want $DEPLOYMENT_TARGET"
  while IFS= read -r dep; do
    case "$dep" in
      /System/Library/*|/usr/lib/*|@rpath/librime.1.dylib|@rpath/librime-copilot.dylib) ;;
      *) bad "$rel: links $dep" ;;
    esac
  done < <(otool -L "$f" | tail -n +2 | awk '{print $1}')
  while IFS= read -r rp; do
    [[ -z "$rp" ]] && continue
    if [[ "$f" == "$plugin" || "$rp" != "$SQUIRREL_FRAMEWORKS" ]]; then
      bad "$rel: LC_RPATH $rp"
    fi
  done < <(otool -l "$f" | awk '/cmd LC_RPATH/ {getline; getline; $1=""; sub(/^ /, ""); sub(/ \(offset [0-9]+\)$/, ""); print}')
  codesign --verify "$f" 2>/dev/null || bad "$rel: signature does not verify"
done
# Captured, not piped into grep -q: under pipefail, grep exiting on the first
# match kills nm with SIGPIPE and the pipeline reports failure.
exports="$(nm -gU "$plugin")"
grep -q ' __Z27rime_require_module_copilotv$' <<<"$exports" \
  || bad "plugin does not export rime_require_module_copilot"
python3 -c 'import json, sys; json.load(open(sys.argv[1]))' "$stage/tools/RELEASE.json" \
  || bad "tools/RELEASE.json does not parse"

if [[ -n "$lib_dir" ]]; then
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  # dlopen with chained fixups binds every symbol at load time, so this is
  # what catches a symbol Squirrel's librime does not export.
  cat > "$tmp/load.c" <<'C'
#include <dlfcn.h>
#include <stdio.h>
int main(int argc, char** argv) {
  void* h = dlopen(argv[1], RTLD_NOW);
  if (!h) { fprintf(stderr, "%s\n", dlerror()); return 1; }
  if (!dlsym(h, "_Z27rime_require_module_copilotv")) { fprintf(stderr, "no entry\n"); return 1; }
  return 0;
}
C
  cc -o "$tmp/load" "$tmp/load.c"
  DYLD_LIBRARY_PATH="$lib_dir" "$tmp/load" "$plugin" || bad "plugin does not load against $lib_dir"
  printf '你 好 100\n你 们 50\n' > "$tmp/in.txt"
  if DYLD_LIBRARY_PATH="$lib_dir" "$stage/bin/build_copilot" "$tmp/t.db" < "$tmp/in.txt" >/dev/null 2>&1 \
     && [[ -s "$tmp/t.db" ]]; then
    :
  else
    bad "build_copilot did not build a db"
  fi
fi

if [[ $fail -ne 0 ]]; then
  echo "verify: FAILED" >&2
  exit 1
fi
echo "verify: ok ($ARCH, macOS $DEPLOYMENT_TARGET+)"
