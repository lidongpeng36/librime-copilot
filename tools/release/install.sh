#!/bin/bash
# Install a librime-copilot release.
#
#   ./install.sh [--dry-run] [--force] [--no-cli] [--python PATH] [--squirrel APP]
#
# 1. The plugin goes into Squirrel's Frameworks/rime-plugins (needs sudo).
#    Whatever was there is backed up to ~/Library/Caches/rime-copilot/ first.
# 2. Unless --no-cli: the rime-copilot CLI and build_copilot go into
#    ~/Library/Rime/private/bin, through the CLI's own `install` (it records a
#    manifest, so `rime-copilot status` reports drift); dump_copilot beside them.
#
# It does not restart Squirrel and does not touch the schema. A copied dylib
# reaches no running process until `killall Squirrel`.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
squirrel="/Library/Input Methods/Squirrel.app"
dry_run=0
force=0
cli=1
python=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) dry_run=1 ;;
    --force) force=1 ;;
    --no-cli) cli=0 ;;
    --python) python="$2"; shift ;;
    --squirrel) squirrel="$2"; shift ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

release_field() {
  /usr/bin/python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' \
    "$here/tools/RELEASE.json" "$1"
}
want_librime="$(release_field librime)"
want_macos="$(release_field macos_min)"
want_arch="$(release_field arch)"
version="$(release_field version)"

refuse() {
  echo "error: $*" >&2
  if [[ $force -eq 0 ]]; then
    echo "       (--force installs anyway)" >&2
    exit 1
  fi
  echo "       continuing because of --force" >&2
}

[[ "$(uname -m)" == "$want_arch" ]] || refuse "this release is for $want_arch, this Mac is $(uname -m)"
have_macos="$(sw_vers -productVersion)"
if [[ "${have_macos%%.*}" -lt "${want_macos%%.*}" ]]; then
  refuse "this release needs macOS $want_macos or later, this Mac runs $have_macos"
fi

frameworks="$squirrel/Contents/Frameworks"
if [[ ! -f "$frameworks/librime.1.dylib" ]]; then
  echo "error: no Squirrel at $squirrel (install Squirrel first, or pass --squirrel)" >&2
  exit 1
fi
# librime's own install name carries its version: "current version 1.16.0".
# A plugin compiled against other headers can load and then misbehave, so the
# major.minor has to match what this release was built against.
have_librime="$(otool -L "$frameworks/librime.1.dylib" | sed -n 2p \
  | sed -n 's/.*current version \([0-9.]*\).*/\1/p')"
if [[ "${have_librime%.*}" != "${want_librime%.*}" ]]; then
  refuse "Squirrel bundles librime $have_librime; this release was built against $want_librime"
fi

plugin_dir="$frameworks/rime-plugins"
target="$plugin_dir/librime-copilot.dylib"
backup_dir="$HOME/Library/Caches/rime-copilot"
rime_dir="$HOME/Library/Rime"

echo "librime-copilot $version -> $squirrel (librime $have_librime, macOS $have_macos)"
echo "  plugin   $target"
[[ -f "$target" ]] && echo "  backup   $backup_dir/librime-copilot.dylib.<time>"
[[ $cli -eq 1 ]] && echo "  cli      $rime_dir/private/bin (rime-copilot, build_copilot, dump_copilot)"
if [[ $dry_run -eq 1 ]]; then
  if [[ $cli -eq 1 ]]; then
    "${python:-python3}" "$here/tools/rime-copilot" --dry-run install \
      --builder "$here/bin/build_copilot" ${python:+--python "$python"}
  fi
  echo "dry run: nothing written"
  exit 0
fi

# A browser download marks every extracted file quarantined, and these are
# ad-hoc signed: strip the mark here rather than have Gatekeeper refuse the
# tools later with a dialog that names none of this.
xattr -dr com.apple.quarantine "$here" 2>/dev/null || true

if [[ -f "$target" ]]; then
  mkdir -p "$backup_dir"
  cp "$target" "$backup_dir/librime-copilot.dylib.$(date +%Y%m%d-%H%M%S)"
fi
sudo mkdir -p "$plugin_dir"
sudo install -m 0755 "$here/lib/rime-plugins/librime-copilot.dylib" "$target"

if [[ $cli -eq 1 ]]; then
  "${python:-python3}" "$here/tools/rime-copilot" install \
    --builder "$here/bin/build_copilot" ${python:+--python "$python"}
  install -m 0755 "$here/bin/dump_copilot" "$rime_dir/private/bin/dump_copilot"
fi

cat <<NEXT

Installed. Two more steps:
  killall Squirrel                                # load the new plugin
  ~/Library/Rime/private/bin/rime-copilot status  # read every line
NEXT
