#!/usr/bin/env bash
# Prepare DWProton's pinned Wine only, not a complete Proton distribution.
# Usage: prepare_dwproton_wine.sh <branch> <new absolute checkout directory>
set -euo pipefail

BRANCH="${1:?Usage: prepare_dwproton_wine.sh <branch> <checkout directory>}"
DEST="${2:?Usage: prepare_dwproton_wine.sh <branch> <checkout directory>}"
fail() { echo "[dwproton-wine] ERROR: $*" >&2; exit 1; }
git check-ref-format --branch "$BRANCH" >/dev/null || fail "Invalid branch: $BRANCH"
[[ "$DEST" = /* ]] || fail "Checkout directory must be absolute"
[[ ! -e "$DEST" && ! -L "$DEST" ]] || fail "Checkout directory already exists: $DEST"

# 10.0 and 11.0 may point to different Wine repositories. Use .gitmodules
# and the selected superproject commit's gitlink, never guess a Wine branch.
git clone --depth 1 --filter=blob:none --sparse --branch "$BRANCH" \
    https://dawn.wine/dawn-winery/dwproton.git "$DEST"
git -C "$DEST" sparse-checkout set --skip-checks wine
[[ "$(git -C "$DEST" ls-tree HEAD -- wine)" = 160000* ]] \
    || fail "The selected branch has no pinned wine submodule"
git -C "$DEST" submodule update --init --depth 1 -- wine

expected="$(git -C "$DEST" rev-parse HEAD:wine)"
actual="$(git -C "$DEST/wine" rev-parse HEAD)"
[[ "$actual" = "$expected" ]] || fail "Wine does not match DWProton's gitlink"
WINE_SOURCE="$DEST/wine"
[[ -f "$WINE_SOURCE/configure.ac" && -f "$WINE_SOURCE/server/Makefile.in" ]] \
    || fail "The pinned wine submodule is not a Wine source tree"
[[ -x "$WINE_SOURCE/autogen.sh" ]] || fail "The pinned Wine source lacks autogen.sh"
echo "[dwproton-wine] Branch: $BRANCH"
echo "[dwproton-wine] DWProton commit: $(git -C "$DEST" rev-parse HEAD)"
echo "[dwproton-wine] Wine commit: $actual"
echo "[dwproton-wine] Wine source: $WINE_SOURCE"
