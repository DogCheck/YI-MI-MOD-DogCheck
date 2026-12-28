"""Opt-in V32 comparison build. Never changes the regular build or base firmware."""
import hashlib
import struct
from pathlib import Path
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R2, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3

root = Path(__file__).resolve().parents[3] / 'outputs'
base = 0x15da000
original = (root / 'lut_hud_v32/trial/M1PLUS.BIN').read_bytes()
if hashlib.sha256(original).hexdigest() != 'dd31d2a4210a05cd36897559f917692f6943c96d17f543aa370884ac8a7a1f55':
    raise ValueError('Expected the verified V32 module')
image = bytearray(original)
for address, expected in [(0x160990a, 0xe0b2), (0x1609a6e, 0xd800)]:
    offset = address - base
    if struct.unpack_from('<H', image, offset)[0] != expected:
        raise ValueError(hex(address))
    # Thumb-1 mov r8,r8: fall through without changing flags or counters.
    struct.pack_into('<H', image, offset, 0x46c0)
tag = b'"hud":32,'
if image.count(tag) != 1:
    raise ValueError('Unexpected /lut version')
image[image.index(tag)+7] = ord('3')
words = struct.Struct(f'<{len(image)//4}I')
struct.pack_into('<I', image, 20, 0)
struct.pack_into('<I', image, 20, -sum(words.unpack(image)) & 0xffffffff)
if sum(words.unpack(image)) & 0xffffffff:
    raise ValueError('Bad module checksum')

for data in (original, image):
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    u.mem_map(base, 0xd0000)
    u.mem_write(base, bytes(data))
    for start, normal in [(0x1609904, 0x160990c), (0x1609a6a, 0x16098b0)]:
        for value in (0, 1):
            u.reg_write(UC_ARM_REG_R1, 0)
            u.reg_write(UC_ARM_REG_R3, 0)
            u.reg_write(UC_ARM_REG_R0, value)
            u.reg_write(UC_ARM_REG_R2, value)
            stop = 0x1609a72 if data is original and value else normal
            u.emu_start(start | 1, stop, count=5)
            if u.reg_read(UC_ARM_REG_PC) != stop:
                raise ValueError('Unexpected monitor path')
out = root / 'lut_hud_v33_stall_trial/trial/M1PLUS.BIN'
out.parent.mkdir(parents=True, exist_ok=True)
out.write_bytes(image)
print(out, hashlib.sha256(image).hexdigest())
print([hex(i) for i,(x,y) in enumerate(zip(original,image)) if x!=y])
