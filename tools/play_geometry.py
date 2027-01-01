"""Keep v149's MPF acceleration only for compatible playback geometry."""
import hashlib
from pathlib import Path
import struct

OFFSET, START, CODE, END = 0x36db0, 0x793b4, 0x79514, 0x795b0
TEMPLATE = 'ee0269aa17ce422e66311b1f1be41ce85afbdb264f303ccaa8078321cff6ab0e'


def install(image):
    import cc

    # v149 copies all 127 words, including its trailing bx lr padding, to RAM.
    buf = memoryview(image)[OFFSET:OFFSET + END - START]
    if hashlib.sha256(buf).hexdigest() != TEMPLATE:
        raise ValueError('Unexpected v149 playback loader')
    source = Path(__file__).resolve().parents[1] / 'src/mta/play_geometry.S'
    branches = {0x793c4: 'play_main_size', 0x79480: 'play_preview_size'}
    obj = cc.build([str(source)], CODE, dict(play_type=0x793c8, play_height_check=0x79484,
                                            play_full=0x794fc), keep=list(branches.values()))
    if CODE + len(obj.data) > END or obj.bss[1]:
        raise ValueError('Playback guard exceeds v149 padding')
    buf[CODE-START:CODE-START+len(obj.data)] = obj.data
    for site, symbol in branches.items():
        target = obj.sym[symbol]
        if target & 3 or not CODE <= target < END:
            raise ValueError('Invalid playback branch')
        struct.pack_into('<I', buf, site-START, 0xea000000 | ((target-site-8) >> 2))


def rebuild(original):
    """Apply the same change to an already released module without relinking its UI."""
    from build_32plus_mta import verify_32f3_image

    if not __debug__:
        raise ValueError('Module verification requires assertions')
    verify_32f3_image(original)
    image = bytearray(original)
    install(image)
    struct.pack_into('<I', image, 20, 0)
    checksum = -sum(struct.unpack(f'<{len(image)//4}I', image)) & 0xffffffff
    struct.pack_into('<I', image, 20, checksum)
    verify_32f3_image(image)
    return bytes(image)


if __name__ == '__main__':
    import argparse
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--upstream', type=Path, required=True)
    parser.add_argument('original', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    sys.path.append(str(args.upstream/'tools'))
    data = rebuild(args.original.read_bytes())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('xb') as dest:
        dest.write(data)
    print(args.output, len(data), hashlib.sha256(data).hexdigest())
