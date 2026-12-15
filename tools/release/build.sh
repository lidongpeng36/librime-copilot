#!/bin/bash
# Build the release artifacts against the librime Squirrel ships.
#
#   tools/release/build.sh WORKDIR
#
# .github/workflows/release.yml runs exactly this, so a local run reproduces
# CI. WORKDIR is reused between runs: librime, its dependency bundle and Boost
# are fetched once; this checkout is re-synced into librime/plugins/copilot
# every time.
#
# Why each pin is what it is:
#   LIBRIME_TAG    Squirrel 1.1.2 bundles librime.1.dylib "current version
#                  1.16.0". A plugin built against other headers can load and
#                  then misbehave, so the tag is the ABI contract.
#   deps bundle    rime-deps-<sha>-macOS-universal from that same librime
#                  release: the glog/yaml-cpp/leveldb/marisa/opencc static
#                  libraries Squirrel's own librime was linked with. Verified
#                  by sha256, never by name alone.
#   GGML_NATIVE    OFF. Left ON, ggml compiles with -mcpu=native, which on an
#                  M4 adds +sme: the binary then dies with SIGILL on M1-M3 the
#                  first time the CPU path runs. OFF leaves clang's arm64 macOS
#                  baseline (apple-m1), the oldest Apple Silicon.
#   DEPLOYMENT     26.0. Unset, the toolchain stamps the build host's own
#                  version (the dylib deployed on 2026-12-15 said minos 27.0
#                  and would not load on macOS 26 at all).
set -euo pipefail

: "${LIBRIME_TAG:=1.16.0}"
: "${LIBRIME_DEPS_ASSET:=rime-deps-a251145-macOS-universal.tar.bz2}"
: "${LIBRIME_DEPS_SHA256:=087e753056f092f644cc4a470f64ecf2cd9de18e684b220e0588f86f6b91dfcc}"
: "${BOOST_VERSION:=1.89.0}"
: "${DEPLOYMENT_TARGET:=26.0}"
: "${ARCH:=arm64}"

if [[ $# -ne 1 ]]; then
  echo "usage: $0 WORKDIR" >&2
  exit 2
fi
work="$(mkdir -p "$1" && cd "$1" && pwd)"
src="$(cd "$(dirname "$0")/../.." && pwd)"
librime="$work/librime"

if [[ ! -d "$librime/.git" ]]; then
  git clone --quiet --depth 1 --branch "$LIBRIME_TAG" https://github.com/rime/librime.git "$librime"
fi
actual_tag="$(git -C "$librime" describe --tags --exact-match 2>/dev/null || true)"
if [[ "$actual_tag" != "$LIBRIME_TAG" ]]; then
  echo "error: $librime is at '${actual_tag:-no tag}', not $LIBRIME_TAG; remove it and rerun" >&2
  exit 1
fi

if [[ ! -f "$librime/lib/libglog.a" ]]; then
  tarball="$work/$LIBRIME_DEPS_ASSET"
  if [[ ! -f "$tarball" ]]; then
    curl -fsSL -o "$tarball.part" \
      "https://github.com/rime/librime/releases/download/$LIBRIME_TAG/$LIBRIME_DEPS_ASSET"
    mv "$tarball.part" "$tarball"
  fi
  echo "$LIBRIME_DEPS_SHA256  $tarball" | shasum -a 256 -c -
  tar -xjf "$tarball" -C "$librime"
fi

boost_root="$librime/deps/boost-$BOOST_VERSION"
if [[ ! -f "$boost_root/boost/version.hpp" ]]; then
  (cd "$librime" && boost_version="$BOOST_VERSION" BOOST_ROOT="$boost_root" ./install-boost.sh)
fi

# The plugin directory is librime's to glob (plugins/CMakeLists.txt); with
# RIME_PLUGINS set it would build that list instead, so make sure it is not.
unset RIME_PLUGINS
if [[ "$src" != "$librime/plugins/copilot" ]]; then
  mkdir -p "$librime/plugins/copilot"
  rsync -a --delete --exclude /build --exclude /.git --exclude /docs/superpowers \
    --exclude __pycache__ --exclude .python-version "$src/" "$librime/plugins/copilot/"
fi

if command -v ninja >/dev/null; then generator=Ninja; else generator="Unix Makefiles"; fi
BOOST_ROOT="$boost_root" cmake -S "$librime" -B "$librime/build" -G "$generator" \
  -DCMAKE_BUILD_TYPE=Release \
  -DBUILD_MERGED_PLUGINS=OFF \
  -DENABLE_EXTERNAL_PLUGINS=ON \
  -DBUILD_TEST=ON \
  -DCMAKE_OSX_ARCHITECTURES="$ARCH" \
  -DCMAKE_OSX_DEPLOYMENT_TARGET="$DEPLOYMENT_TARGET" \
  -DGGML_NATIVE=OFF
cmake --build "$librime/build" --parallel
ctest --test-dir "$librime/build" -R copilot_test --output-on-failure
echo "built: $librime/build/lib/rime-plugins/librime-copilot.dylib"
