"""Drive the real M1PLUS HUD dial and the f3 focus settings worker, offline."""
import argparse
import json
from pathlib import Path
import sys

from f3_camera_drill import virtual_module


def run(image, module):
    import camera
    sym = json.loads(module.with_name('symbols.json').read_text())
    assert 'lensless_focus' in sym
    c = camera.Camera(file=str(image), card='exfat', verbose=False)
    virtual_module(c, module.read_bytes())
    c.boot(); c.settings(); c.card_in(); c.liveview(); c.run(900)
    guard = 'tncs_match' if 'tncs_match' in sym else 'isp13_match'
    assert c.ready and c.r32(0xc14c21e0) == 1 and c.call_gui(sym[guard])
    c.skip(0xf479c, 'settings flash', ret=1)
    c.skip(0x2866c, 'UI acknowledgement', ret=0)
    c.call_gui(0x15960c)  # camera.Camera skips the GUI capability table at boot
    c.call_gui(0x15d950)
    c.w32(0xc09bc0dc, 0xc09b8088)
    c.w32(0xc09c306c, 1)
    c.w32(0xc09c3038, 4)
    c.w8(0xc09b7eeb, 0); c.w8(0xc151477d, 0); c.w32(0xc15147b0, 0)
    c.call_gui(0x15b748)
    assert not c.call_gui(0x1597ec, 9, 0) and not c.call_gui(0x1597ec, 9, 1)
    # The display task is not modelled. Allow the module's normal 600 ms
    # timeout between steps instead of forging an acknowledgement.
    def msg(event, delta=0):
        data = c.block(delta & 0xffffffff, 544 | 25 << 16)
        return c.call_gui(sym['ext_global_msg'], 0, c.block(0, 0, event, c.block(0, data)))
    c.call_gui(0x15db34, 11, 1, 0); c.run(500)
    assert c.call_gui(sym['focus_mode']) == 2
    def check(mode):
        actual = [c.call_gui(0x15728c, p) for p in (9, 11)]
        current = [c.r32(0xc1415edc+4*(p*8+4)) for p in (9, 11)]
        assert actual == current == [mode, int(mode == 2)], (mode, actual, current)
        assert c.call_gui(sym['focus_mode']) == mode
        assert c.r32(0xc09c3038) == 4 and not c.r8(0xc09b7eeb) and not c.r32(0xc15147b0)
        assert not c.errors, c.errors
        return actual
    msg(0x400d0); msg(0x400d1)
    assert c.r32(sym['dial_selected']) == 11
    for delta, mode in ((1,0), (1,1), (1,2), (-1,1), (-1,0), (-1,2)):
        msg(0x200c1, delta); c.run(650)
        print(f'[PASS] M, no lens, dial {delta:+}:', ('AF-S', 'AF-C', 'MF')[mode], check(mode))

    # The simulated button dispatcher does not send native shutter events.
    # Exercise the half-press and release handlers with each AF setting.
    for mode in (0, 1):
        if c.r32(sym['dial_selected']) != 11:
            msg(0x400d0); msg(0x400d1)
        msg(0x200c1, 1); c.run(650)
        check(mode)
        for state, fn, wait in ((1, 0x7d09c, 700), (4, 0x7d0fc, 800)):
            c.w32(0xc15147c8, state)
            c.gui(fn, c.block(0, 0, 0))
            c.run(wait)
            check(mode)
        print('[PASS] Half-press and release retained', ('AF-S', 'AF-C')[mode])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('upstream', 'image', 'module'):
        parser.add_argument('--'+key, type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError('Assertions required')
    sys.path[:0] = [str(args.upstream.resolve()/p) for p in ('sim', 'tools')]
    run(args.image, args.module)
