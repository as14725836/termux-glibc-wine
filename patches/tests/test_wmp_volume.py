import importlib.util
from pathlib import Path
import unittest

SPEC = importlib.util.spec_from_file_location("wmp_volume", Path(__file__).resolve().parents[1] / "apply_wmp_volume.py")
volume = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(volume)
PLAYER = '#include "wmp_private.h"\nstatic HRESULT WINAPI WMPSettings_put_volume(IWMPSettings *iface, LONG v)\n{\n    This->volume = v;\n    v = 10000 * v / 100 - 10000;\n    return IBasicAudio_put_Volume(This->basic_audio, v);\n}\n'
GAIN = 'static LONG get_effective_volume(LONG volume)\n{\n    if (volume == DSBVOLUME_MIN)\n        return volume;\n    return min(volume + 5000, DSBVOLUME_MAX);\n}\nIDirectSoundBuffer_SetVolume(filter->dsbuffer, get_effective_volume(filter->volume));\nIDirectSoundBuffer_SetVolume(filter->dsbuffer, get_effective_volume(volume));\n'

class VolumePatchTest(unittest.TestCase):
    def test_upstream_and_private_gain_are_idempotent(self):
        for quartz in ("/* upstream without gain */", volume.COMMENT + GAIN):
            with self.subTest(private_gain="get_effective_volume" in quartz):
                player, output = volume.transform(PLAYER, quartz)
                self.assertIn(volume.FORMULA, player)
                self.assertEqual(player.count("#include <math.h>"), 1)
                self.assertIn("This->volume = v;", player)
                self.assertIn("return IBasicAudio_put_Volume(This->basic_audio, v);", player)
                self.assertNotIn("get_effective_volume", output)
                self.assertNotIn(volume.COMMENT, output)
                self.assertEqual(volume.transform(player, output), (player, output))

    def test_unknown_implementations_fail(self):
        with self.assertRaises(ValueError):
            volume.transform(PLAYER.replace("10000 * v / 100 - 10000", "custom_volume(v)"), GAIN)
        with self.assertRaises(ValueError):
            volume.transform(PLAYER, GAIN.replace("volume + 5000", "volume + 3000"))

if __name__ == "__main__":
    unittest.main()
