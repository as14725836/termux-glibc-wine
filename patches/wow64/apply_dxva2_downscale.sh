#!/usr/bin/env bash
# Apply DWProton 0cf0d55 after fix_evr_dxva2.py, including on prepatched sources.
set -euo pipefail
root=${1:?Wine source root required}
file="$root/dlls/dxva2/main.c"
diff_file="$(dirname "$0")/dxva2-downscale.patch"
if [[ ! -f "$file" ]] || ! grep -q 'video_processor_convert_copy(' "$file"; then
    echo "::warning::DXVA2 0cf0d55 skipped: no EVR conversion helper in $file"
    exit 0
fi

# Check all three hunks before writing. Never insert a second helper.
apply=(patch -d "$root" -p1 --force --fuzz=0 --no-backup-if-mismatch)
if grep -q 'video_processor_stretch_rect(' "$file"; then
    "${apply[@]}" --reverse --dry-run < "$diff_file"
    echo "DXVA2 0cf0d55 already applied"
else
    "${apply[@]}" --dry-run < "$diff_file"
    "${apply[@]}" < "$diff_file"
    "${apply[@]}" --reverse --dry-run < "$diff_file"
    echo "DXVA2 0cf0d55 applied: linear downscaling with point fallback"
fi
