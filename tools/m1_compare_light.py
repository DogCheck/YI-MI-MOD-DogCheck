"""Compare an ISP v1 or TNCS /lut snapshot with its original 4:3 JPEG. Offline, read-only."""
import argparse
import json
from pathlib import Path

from PIL import Image


def compare(status, filename):
    if not isinstance(status, dict) or status.get('isp') != 1 or not (
            status.get('hud') in (40,41,42,43,44,45,53) or
            (status.get('hud'), status.get('pipeline')) in ((56, 'TNCS-DC1'), (57, 'TNCS-57'), (59, 'TNCS-59'))):
        raise ValueError('Expected a V40-V45, V53, V56, V57 or V59 /lut response')
    pre, shot = status.get('pre'), status.get('shot')
    for values in (pre, shot):
        if not isinstance(values, list) or len(values) != 8 or not all(
                type(n) is int and 0 <= n <= 0xffffffff for n in values):
            raise ValueError('Missing or incomplete capture: return to live view and read /lut again')
    if not pre[0] or pre[0] != shot[0] or pre[1] > 255:
        raise ValueError('No matching stable pre-shutter frame; repeat a single exposure')

    with Image.open(filename) as im:
        if im.format != 'JPEG' or im.width * 3 != im.height * 4:
            raise ValueError('Use the original uncropped 4:3 camera JPEG')
        # Keep sensor orientation (before EXIF rotation). Decode the luma
        # plane directly to avoid clipping a second time in an RGB roundtrip.
        exif = im.getexif().get_ifd(0x8769)
        im.draft('L', im.size)
        if im.mode != 'L':
            raise ValueError('Expected a YCbCr or grayscale JPEG')
        plane = im.resize((720, 480), Image.Resampling.BOX)
        pixels = plane.load()
        total = 0
        for y in range(127, 360, 15):
            for i in range(16):
                x = 2 * (90 + ((45 * i + 22) >> 2))
                total += pixels[x, y] + pixels[x + 1, y]
    jpeg_y = (total + 256) >> 9
    tags = {0x8827: 'ISO', 0x829a: 'seconds', 0x829d: 'f_number', 0x9204: 'ev_bias'}
    return {
        'press': pre[0], 'preview_Y': pre[1], 'jpeg_Y': jpeg_y,
        'jpeg_minus_preview_Y': jpeg_y - pre[1],
        'exif': {name: str(exif[tag]) for tag, name in tags.items() if tag in exif},
        'tv10': pre[2], 'range': shot[1], 'mode': shot[7],
        'preview_then_still': {'gain': [pre[3], shot[2]], 'wb_rb': [pre[4:6], shot[3:5]],
                               'gamma_slot': [pre[6], shot[5]], 'sat0': [pre[7], shot[6]]},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path, help='saved /lut JSON after this exposure')
    parser.add_argument('jpeg', type=Path, help='matching camera JPEG, not a screenshot')
    args = parser.parse_args()
    try:
        data = json.loads(args.snapshot.read_bytes())
        print(json.dumps(compare(data, args.jpeg), indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
