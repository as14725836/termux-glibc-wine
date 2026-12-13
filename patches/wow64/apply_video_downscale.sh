#!/usr/bin/env bash
# DWProton f371a4f. Check every component before changing the source tree.
set -euo pipefail
patch_dir=$(cd -- "$(dirname -- "$0")" && pwd)
cd -- "${1:?Wine source root required}"
# A Wine tarball may be unpacked inside the workflow checkout.
export GIT_CEILING_DIRECTORIES="$(dirname -- "$PWD")"

files=(dlls/evr/presenter.c dlls/mfmediaengine/main.c dlls/quartz/vmr9.c)
declare -A pending=()
for file in "${files[@]}"; do
    patch_file="$patch_dir/video-downscale.patch"
    # Upstream EVR ignores StretchRect's HRESULT. DWProton logs it.
    if [[ $file == dlls/evr/presenter.c ]] && ! grep -Fq 'hr = IDirect3DDevice9_StretchRect(device, surface,' "$file"; then
        patch_file="$patch_dir/video-downscale-evr-upstream.patch"
    fi
    if git apply --check --reverse --include="$file" "$patch_file" 2>/dev/null; then
        echo "f371a4f already applied to $file"
    else
        git apply --check --include="$file" "$patch_file"
        pending[$file]=$patch_file
    fi
done

for file in "${!pending[@]}"; do
    git apply --include="$file" "${pending[$file]}"
    git apply --check --reverse --include="$file" "${pending[$file]}"
    echo "f371a4f applied to $file"
done
