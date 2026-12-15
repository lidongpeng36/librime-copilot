#!/bin/bash
# Assemble, fix up, verify and archive a release from a tree build.sh built.
#
#   tools/release/package.sh LIBRIME_DIR VERSION OUTDIR
#
# Produces OUTDIR/librime-copilot-VERSION-macOS-arm64.tar.gz and its .sha256.
set -euo pipefail

if [[ $# -ne 3 ]]; then
  echo "usage: $0 LIBRIME_DIR VERSION OUTDIR" >&2
  exit 2
fi
librime="$(cd "$1" && pwd)"
version="$2"
out="$(mkdir -p "$3" && cd "$3" && pwd)"
here="$(cd "$(dirname "$0")" && pwd)"
src="$(cd "$here/../.." && pwd)"
build="$librime/build"
: "${LIBRIME_TAG:=1.16.0}"
: "${DEPLOYMENT_TARGET:=26.0}"
: "${ARCH:=arm64}"
# Where the tools find librime.1.dylib at run time: Squirrel's own copy, the
# one the plugin itself is loaded beside. The build tree's absolute LC_RPATHs
# point at a directory that exists only on the build machine.
SQUIRREL_FRAMEWORKS="/Library/Input Methods/Squirrel.app/Contents/Frameworks"

# -mcpu=native on the build host bakes in its CPU features (i8mm/bf16 on M2+,
# SME on M4), and the binary then dies with SIGILL on an older chip. Nothing in
# the finished binary says reliably which flags it was built with, so check
# the tree that built it.
if ! grep -q '^GGML_NATIVE:BOOL=OFF$' "$build/CMakeCache.txt"; then
  echo "error: $build was configured with GGML_NATIVE on; build with tools/release/build.sh" >&2
  exit 1
fi

commit="$(git -C "$src" rev-parse HEAD)"
if [[ -n "$(git -C "$src" status --porcelain --untracked-files=no)" ]]; then
  commit="$commit-dirty"
fi

name="librime-copilot-$version-macOS-$ARCH"
stage="$out/$name"
rm -rf "$stage"
mkdir -p "$stage/lib/rime-plugins" "$stage/bin" "$stage/tools/rime_copilot"

rpaths() { otool -l "$1" | awk '/cmd LC_RPATH/ {getline; getline; print $2}'; }

cp "$build/lib/rime-plugins/librime-copilot.dylib" "$stage/lib/rime-plugins/"
for tool in build_copilot dump_copilot; do
  cp "$build/plugins/copilot/bin/$tool" "$stage/bin/"
done

for f in "$stage/lib/rime-plugins/librime-copilot.dylib" "$stage/bin/"*; do
  while IFS= read -r rp; do
    [[ -n "$rp" ]] && install_name_tool -delete_rpath "$rp" "$f"
  done < <(rpaths "$f")
  # The plugin gets no rpath of its own: it is dlopen'ed by Squirrel, whose
  # executable already resolves @rpath/librime.1.dylib to Frameworks/.
  if [[ "$f" == "$stage/bin/"* ]]; then
    install_name_tool -add_rpath "$SQUIRREL_FRAMEWORKS" "$f"
  fi
  # install_name_tool invalidates the signature, and arm64 refuses to run
  # unsigned code: re-sign ad hoc.
  codesign --force --sign - "$f" 2>/dev/null
done

cp "$src/tools/rime-copilot" "$stage/tools/"
cp "$src/tools/rime_copilot/"*.py "$stage/tools/rime_copilot/"
cp "$src/tools/requirements.txt" "$stage/tools/"
llama_tag="$(sed -n 's/.*GIT_TAG \(b[0-9]*\).*/\1/p' "$src/CMakeLists.txt" | head -1)"
cat > "$stage/tools/RELEASE.json" <<JSON
{
  "version": "$version",
  "commit": "$commit",
  "librime": "$LIBRIME_TAG",
  "llama_cpp": "$llama_tag",
  "arch": "$ARCH",
  "macos_min": "$DEPLOYMENT_TARGET"
}
JSON
cp "$here/install.sh" "$stage/"
cp "$src/LICENSE" "$stage/"
cat > "$stage/README.md" <<MD
# librime-copilot $version (macOS $ARCH)

Built from \`$commit\` against librime $LIBRIME_TAG (the version Squirrel 1.1.x
bundles), llama.cpp $llama_tag, for macOS $DEPLOYMENT_TARGET and later on Apple
Silicon.

    ./install.sh --dry-run   # what it would do
    ./install.sh             # plugin into Squirrel (sudo), CLI into ~/Library/Rime/private/bin
    killall Squirrel         # a copied dylib reaches no running process until this

| path | what |
| --- | --- |
| \`lib/rime-plugins/librime-copilot.dylib\` | the plugin |
| \`bin/build_copilot\`, \`bin/dump_copilot\` | prediction-db builder and probe; they load Squirrel's librime |
| \`tools/\` | the \`rime-copilot\` CLI (Python 3; \`pip install -r tools/requirements.txt\`) |

The schema still has to name the plugin's components. See "Deployment / config"
in the project README.
MD

"$here/verify.sh" "$stage" "$build/lib"

(cd "$out" && COPYFILE_DISABLE=1 tar -czf "$name.tar.gz" "$name" \
  && shasum -a 256 "$name.tar.gz" > "$name.tar.gz.sha256")
echo "packaged: $out/$name.tar.gz"
cat "$out/$name.tar.gz.sha256"
