"""Compare the packaged V61 stats loop and task load; synthetic IRQs, not hardware timings."""
import argparse
from collections import Counter
import gc
import json
from pathlib import Path
import random
from statistics import median
import struct
import sys

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_PC

from test_isp_raw import REGS
from test_tncs import tn

BEGIN, END = 0x374a44, 0x374afc
TABLE, STACK, OUTPUT, FLAG = 0xc1000000, 0xc1001000, 0xc1002000, 0xc14dbeab
PHASE_MS, PROBES = {'idle': 4800, 'half': 650, 'release': 4800}, 96


class Loop:
    def __init__(self, parts):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for start, base, length in ((0x374000, 0x2000, 8192), (0x927000, 0x43f800, 4096)):
            u.mem_map(start, length)
            u.mem_write(start, parts[base][start-base:start-base+length])
        u.mem_map(TABLE, 3*4096)
        u.mem_map(FLAG & ~4095, 4096)

        def write(m, access, addr, size, value, data):
            assert ((addr, size) in ((STACK+20, 4), (FLAG, 1)) or
                    OUTPUT+24 <= addr < OUTPUT+24+8*self.width and size == 4), hex(addr)
            self.writes.append((addr, size, value))
        u.hook_add(UC_HOOK_MEM_WRITE, write)

    def run(self, table, samples, initial, skip, measure):
        u = self.u
        self.writes, self.width, self.count = [], int.from_bytes(table[:4], 'little'), 0
        for addr, data in ((TABLE, table), (STACK, samples), (OUTPUT, initial), (FLAG, b'\0')):
            u.mem_write(addr, data)
        u.reg_write(REGS[-1], 0xa0000013)
        for k, reg in enumerate(REGS[:15]):
            u.reg_write(reg, {4: OUTPUT, 7: TABLE, 10: skip, 13: STACK}.get(k, 0x45670000+k))

        def count(m, pc, size, data):
            self.count += 1
        if measure:
            hook = u.hook_add(UC_HOOK_CODE, count)
        u.emu_start(BEGIN, END, count=500000)
        if measure:
            u.hook_del(hook)
        assert u.reg_read(UC_ARM_REG_PC) == END and u.mem_read(TABLE, len(table)) == table
        return ([u.reg_read(reg) for reg in REGS], self.writes, u.mem_read(OUTPUT, len(initial)),
                u.mem_read(STACK, len(samples)), u.mem_read(FLAG, 1))


def differential(old, new, live):
    prior, fast = Loop(old), Loop(new)
    rng = random.Random(61081)

    def pack(width, masks):
        return struct.pack('<II', width, len(masks)) + b''.join(
            struct.pack('<I', rng.randrange(256)) + m.to_bytes(12, 'little') for m in masks)

    edges = [0, 1, 30, 31, 32, 33, 62, 63, 64, 65, 79, 80, 81, 95]
    all_bits = (1 << 96)-1
    cases = [live, pack(81, [0]*81), pack(81, [all_bits]*81),
             pack(81, [sum(1 << b for b in edges)]*81), pack(81, [1 << (i % 96) for i in range(81)]),
             pack(81, [1 << edges[i % len(edges)] for i in range(81)])]
    cases += [pack(w, [all_bits]*h) for w, h in ((0, 81), (81, 0), (1, 1), (32, 81), (80, 81),
                                                  (81, 80), (81, 82), (82, 81), (96, 81))]
    for _ in range(36):
        cases.append(pack(81, [rng.getrandbits(96) & rng.getrandbits(96) for _ in range(81)]))
    results = {}
    for i, table in enumerate(cases):
        samples, initial = rng.randbytes(0x540), rng.randbytes(0x400)
        if i in (2, 3, 4):
            # First accumulation crosses, hits exactly, or wraps below 0xffff.
            samples = samples[:0x118]+b'\x01\0'*256+samples[0x318:]
            initial = struct.pack('<I', (0xffff, 0xfffe, 0xffffffff)[i-2])*256
        for skip in ((0, 1) if i == 0 else (0,)):
            args = (table, samples, initial, skip, i == 0 and not skip)
            ref, got = prior.run(*args), fast.run(*args)
            assert ref == got, (i, skip)
            if args[-1]:
                assert 0 < fast.count < prior.count//8
                results.update(prior_instructions=prior.count, new_instructions=fast.count)
            if i in (2, 3, 4):
                assert got[-1][0] == int(i != 4)
    results.update(cases=len(cases)+1, table_sha256=tn.sha(live))
    print('[PASS] Identical registers, flags, ordered stores, buffers:', results)
    return results


def monitor(image, module):
    import camera
    import test_isp_half as half
    from test_tncs_af import prepare_focus
    c = camera.Camera(file=str(image), card='exfat', verbose=False)
    if module:
        half.virtual_module(c, module)
    ticks = []

    def frame(m):
        ticks.append(m.now())
        return True

    half.start_monitor(c, 0, frame_due=frame)
    assert c.r32(0xc14c21e0) == int(bool(module))
    initial = c.forced.copy()
    maps, report, starts, costs = set(), {'boot_forced': {hex(k): v for k, v in initial.items()}}, {}, []
    tasks = Counter()
    events = []

    def visit(m):
        key = (m.who(), m.r[13])
        if m.r[15] == BEGIN:
            p = m.r[7]
            if m.r[10] != 1 and (m.r32(p), m.r32(p+4)) == (81, 81):
                maps.add(bytes(m.read_bytes(p, 8+81*16)))
                starts[key] = m.icount
        elif key in starts:
            costs.append(m.icount-starts.pop(key))
            tasks[key[0]] += 1

    for pc in (BEGIN, END):
        assert pc not in c.code_hooks
        c.code_hooks[pc] = visit
    for pc in (0x36e51c, 0x36e344, 0x36e5cc, 0x7d5fc):
        assert pc not in c.code_hooks
        c.code_hooks[pc] = lambda m: events.append(m.r[15])
    for phase, duration in PHASE_MS.items():
        if phase == 'half':
            prepare_focus(c, 0, True)
            c.code_hooks[0x359040] = lambda m: m.w32(m.r[4]+0x18, half.PROGRAM['P'])
        tasks.clear()
        costs.clear()
        starts.clear()
        ticks.clear()
        events.clear()
        before = c.icount
        if phase == 'half':
            half.press(c, 'P', 3125)
        if phase == 'release':
            half.finish(c, False)
        c.run(duration)
        assert c.ready and c.lv_on and not c.errors and c.forced == initial, (phase, c.errors, c.forced-initial)
        assert len(ticks) == c.fps*duration//1000 and max(b-a for a, b in zip(ticks, ticks[1:])) < 1.1e6/c.fps
        if phase == 'half':
            assert events == [0x36e51c, 0x36e344, 0x36e5cc], events
        else:
            assert costs
        if phase == 'release':
            assert events == [0x7d5fc] and not any(c.r32(a) for a in half.BUSY)
        report[phase] = dict(instructions=c.icount-before, tasks=dict(tasks), calls=len(costs), frame_irqs=len(ticks),
                             min_cost=min(costs, default=None), max_cost=max(costs, default=None))
    assert len(maps) == 1
    live = maps.pop()
    assert sum(int.from_bytes(live[i:i+12], 'little').bit_count() for i in range(12, len(live), 16)) == 81
    print('[PASS] Monitor', c.sha[:8], 'module', bool(module), report)
    return live, report


def queue_probe(image, module, *, jitter=False):
    """Probe the GUI during the stats pass, or at independent, repeatable offsets."""
    import camera
    import test_isp_half as half
    c = camera.Camera(file=str(image), card='exfat', verbose=False)
    if module:
        half.virtual_module(c, module)
    half.start_monitor(c, 0)
    initial, before, start = c.forced.copy(), c.icount, c.ms()
    visits, delays = [], []

    def submit(m):
        sent = m.now()
        m.gui(lambda z: delays.append(round(z.now()-sent)))

    def visit(m):
        visits.append(m.ms())
        m.after(0.025, submit)

    if jitter:
        rng = random.Random(61)
        count = PHASE_MS['idle']//20
        for i in range(count):
            c.after(20*i+rng.uniform(0, 16), submit)
        c.run(PHASE_MS['idle'])
    else:
        count = PROBES
        c.code_hooks[BEGIN] = visit
        c.run_until(lambda m: len(delays) >= count, 8000)
        assert len(visits) == count and max(b-a for a, b in zip(visits, visits[1:])) < 110
    assert len(delays) == count and c.forced == initial and not c.errors and c.ready and c.lv_on
    delays.sort()
    result = dict(calls=count, elapsed_ms=round(c.ms()-start, 3), instructions=c.icount-before,
                  median_us=median(delays), p95_us=delays[(count*95+99)//100-1], p99_us=delays[(count*99+99)//100-1],
                  max_us=delays[-1], at_least_2ms=sum(d >= 2000 for d in delays))
    print('[PASS] GUI queue', 'jitter' if jitter else 'during stats', c.sha[:8], 'module', bool(module), result)
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'out', 'prior', 'module'):
        ap.add_argument('--'+name, type=Path, required=True)
    args = ap.parse_args()
    if not __debug__:
        raise ValueError('Assertions required')
    sys.path.extend(str(args.upstream/d) for d in ('tools', 'tests', 'sim'))
    import m1codec as mc
    import test_isp_f3 as isp
    meta = json.loads((args.out/'build/manifest.json').read_bytes())
    image, module = args.out/meta['image'], args.module.read_bytes()
    assert tn.sha(args.prior.read_bytes()) == tn.FHD_IMAGE and tn.sha(image.read_bytes()) == meta['sha256']
    assert meta['meter_sha256'] == tn.METER_SHA
    report = dict(model=__doc__, firmware=meta['sha256'], prior=tn.FHD_IMAGE, module=tn.sha(module), phase_ms=PHASE_MS)
    maps = set()
    for label, mod in (('standalone', None), ('paired', module)):
        report[label] = {}
        for version, fw in (('prior', args.prior), ('new', image)):
            live, stats = monitor(fw, mod)
            maps.add(live)
            report[label][version] = stats
            gc.collect()
            stats['gui'] = queue_probe(fw, mod)
            gc.collect()
            stats['jitter'] = queue_probe(fw, mod, jitter=True)
            gc.collect()
        assert report[label]['prior']['boot_forced'] == report[label]['new']['boot_forced']
        a, b = (report[label][v]['gui'] for v in ('prior', 'new'))
        assert b['median_us'] < a['median_us'] and b['p95_us'] < a['p95_us'] and b['max_us'] < a['max_us']
        for phase in ('idle', 'release'):
            a, b = (report[label][v][phase] for v in ('prior', 'new'))
            assert b['max_cost'] < a['min_cost'] and b['calls'] >= a['calls']*0.9
    assert len(maps) == 1
    old, new = (isp.decode(mc, path.read_bytes()) for path in (args.prior, image))
    report['arm'] = differential(old, new, maps.pop())
    (args.out/'meter.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
