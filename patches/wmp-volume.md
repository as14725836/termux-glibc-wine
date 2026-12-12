# WMP audio volume conversion

The built-in WMP player converts volume percentages to DirectShow attenuation
using 2000 * log10(volume / 100), in hundredths of a decibel. Zero maps to
-10000 (mute), and 100 maps to 0 (no attenuation). For example, 50 now maps
to about -602 rather than -5000.

This replaces the previous fixed 50 dB compensation in quartz. Volume is
converted before forwarding it to the playback graph, so this applies
with both native and built-in quartz renderers. No environment variable
or application-name matching is used. DirectShow clients that bypass WMP
retain their requested attenuation unchanged.

The modified built-in wmp.dll must be loaded. External WMP implementations
and external DirectSound drivers are not changed.

Applied by `apply_wmp_volume.py` before configure in both common workflow jobs.
Unknown implementations fail the build; repeated application leaves files unchanged.
Source: as14725836/wine-dwproton-11.0-17-private@37dbc7824ec6141a062df0bc770b76f211c548dd.
