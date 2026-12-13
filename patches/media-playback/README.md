# Media playback continuity fixes

This directory preserves the eight original commits from
`as14725836/wine-dwproton-11.0-17-private`, starting at
`f04a00a03ee1afda0dfaafe03b88b1bf6d2b4bf5` (inclusive) and ending at
`dac50ab4fa64a3e0bbe2c3bab3cdd820dd6d6319`.

Run `python3 patches/apply_media_playback_fixes.py /path/to/wine`.
Both Proton and Wine WOW64 jobs run this mandatory step before configuration.
The original patches are provenance; `hunks.json` contains their before/after
blocks for content-based application. The adapter stages all six files in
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
