# Media playback continuity fixes

This directory preserves the eight original commits from
`as14725836/wine-dwproton-11.0-17-private`, starting at
`f04a00a03ee1afda0dfaafe03b88b1bf6d2b4bf5` (inclusive) and ending at
`dac50ab4fa64a3e0bbe2c3bab3cdd820dd6d6319`.

Run `python3 patches/apply_media_playback_fixes.py /path/to/wine`.
Both Proton and Wine WOW64 jobs run this mandatory step before configuration.
The original patches are provenance; `hunks.json` contains their before/after
blocks for content-based application. The adapter stages all seven files in
memory and rejects missing or ambiguous anchors before writing any changes.
Repeated application recognizes existing fixes.

Compatibility adaptations:

- Wine 10/11 without a ProcessOutput loop delivers format events without
  immediately allocating and processing another sample.
- Trees without an output sample cache do not need the cached-capacity fix;
  this is reported explicitly. Existing cache size constraints are preserved.
- Proton 10's additional audio input filtering is preserved when adding FIFO
  backpressure handling.
- Synchronous-only session implementations remove eager output reads without
  referencing the newer asynchronous transform field.
- Older media sources lacking thin/rate operations route every operation they
  actually implement through the dedicated queue.
- WineGStreamer implementations without a stepper probe their input/output
  queues and drain state; implementations with a stepper also check its FIFO.
  The probe never decodes or maps an output surface.

The repository's Wine 10 minimum remains enforced. Some dispatch choices are
legacy aliases whose VERSION is below 10 (Pipetto oldstable/stable and arm64ec/arm64ec-esync, DWProton
wine base, Valve dxvk-vrclient/makefile-buildsystem); the existing version guard
rejects them before patching or compilation.

Source adaptation checks and repeated-application checks are distinct from
Actions compilation and real-device playback validation.

## Playback fixes for Wine 10 and newer

The adapter applies the three changes from `b2a1886` by source layout.
`wine-11.23-mf-playback.patch` preserves the original Wine Staging diff.
The adapter replaces the standalone patch step.

- Audio refill uses the running state available in the renderer and keeps
  silence handling on trees that support it (DWProton `7f94b48`).
- Allocator release retries consume an actual `MF_E_SAMPLEALLOCATOR_EMPTY`
  wait once. Flush and format changes clear the wait.
- Single-stream EVR skips at most four consecutive late samples before the
  synchronous mixer. A skip requires a successful replacement request.

Termux Wine and Proton apply the full set. ARM64 Wine and both Winlator jobs
use `--mf-only` to limit changes to `sar.c`, `session.c` and `evr.c`, including
`911cd90` for allocator notification lifetime. All jobs require Wine 10 or newer.
Run `python3 -m unittest discover -s patches/tests -p test_media_playback.py`
for the layout and repeat-application tests.
