import io
from pathlib import Path
import sys
import unittest

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from m1_compare_light import compare


def jpeg(size=(640, 480)):
    image = Image.new('RGB', size, 'white')
    image.paste((80, 80, 80), (160, 120, 480, 360))
    buf = io.BytesIO()
    image.save(buf, 'JPEG', quality=98)
    return buf


class CompareLight(unittest.TestCase):
    def setUp(self):
        self.status = dict(hud=40, isp=1, pre=[1, 100, 600, 100, 451, 513, 1, 712],
                           shot=[1, 0, 200, 425, 499, 1, 128, 40], liveY=210)

    def test_center_not_current_view(self):
        row = compare(self.status, jpeg())
        for hud in (41,42,43,44,45,53):
            self.assertEqual(compare(dict(self.status, hud=hud, af=[0,23]), jpeg()), row)
        self.assertEqual(compare(dict(self.status, hud=56, pipeline='TNCS-DC1'), jpeg()), row)
        self.assertEqual(compare(dict(self.status, hud=57, pipeline='TNCS-57'), jpeg()), row)
        self.assertEqual(compare(dict(self.status, hud=59, pipeline='TNCS-59'), jpeg()), row)
        self.assertEqual(row['jpeg_minus_preview_Y'], -20)
        self.assertEqual(row['preview_then_still']['wb_rb'], [[451, 513], [425, 499]])

    def test_invalid(self):
        for change in (dict(isp=0), dict(hud=39), dict(hud=56), dict(hud=57, pipeline='TNCS-DC1'), dict(shot=None),
                       dict(hud=59, pipeline='TNCS-57'), dict(shot=[2]*8), dict(pre=[1, 256]+[0]*6)):
            with self.assertRaises(ValueError):
                compare({**self.status, **change}, jpeg())
        with self.assertRaises(ValueError):
            compare(self.status, jpeg((640, 360)))
