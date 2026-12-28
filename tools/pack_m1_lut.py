"""Convert one to 26 .cube files into a paginated M1LUT.BIN bank.
The camera reads compact CEQ/luma coefficients, NOT a native 3D table.
  python tools/pack_m1_lut.py one.cube two.cube --out work/my-bank/M1LUT.BIN
  python tools/pack_m1_lut.py path/to/folder
"""
import argparse
import os
from pathlib import Path
import struct
import zlib
import sys
os.environ.setdefault('OPENBLAS_NUM_THREADS','1')
sys.path.insert(0,str(Path(__file__).resolve().parent))
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import cube2look as K

def name_mask(name,bits):
    if not name or any(ord(c)<32 for c in name):
        raise ValueError('Invalid filename')
    path=os.environ.get('M1_LUT_FONT','C:/Windows/Fonts/msyhbd.ttc' if bits==2 else 'C:/Windows/Fonts/msyh.ttc')
    for size in range(20,10,-1):
        f=ImageFont.truetype(path,size)
        l,t,r,b=f.getbbox(name)
        if r-l<=86 and b-t<=20:
            break
    else:
        raise ValueError(f'图标文字太长，请缩短文件名：{name}')
    m=Image.new('L',(88,20)); ImageDraw.Draw(m).text(((88-r+l)//2-l,(20-b+t)//2-t),name,font=f,fill=255)
    px=np.array(m,dtype=np.uint16).ravel()
    values=(px*((1<<bits)-1)+127)//255
    if not values.any(): raise ValueError('Empty label')
    return np.sum(values.reshape(-1,8//bits) << np.arange(0,8,bits),axis=1).astype('uint8').tobytes()

def item(name,fit,primary=False):
    rec=bytes.fromhex(fit['record_hex'])
    nodes=np.array([(n['luma'],n['chroma'],n['turn']) for n in fit['nodes']],dtype=int)
    if len(rec)!=89 or rec!=K.record(nodes,fit['slopes']): raise ValueError('Invalid CEQ record')
    if ('matrix_B_words' in fit)!=primary or ('gamma_slopes' in fit)!=primary:
        raise ValueError('A profile required for bank; B required for primary')
    d=bytearray(576 if primary else 352);d[:89]=rec
    if primary:
        words=fit['matrix_B_words']
        if len(words)!=9 or any(w < -1024 or w > 1023 for w in words): raise ValueError('B matrix out of range')
        d[89]=9
        struct.pack_into('<II',d,96,0x0164D1B0+112,0x0164DF00)
        struct.pack_into('<9H',d,112,*(w&2047 for w in words))
        key=0x314C394D
    else:
        key=0x6C000000 | (zlib.crc32(name.encode('utf8')+rec)&0xFFFFFF)
    struct.pack_into('<II',d,104,40,key)
    mask=name_mask(name,2 if primary else 1);d[132:132+len(mask)]=mask
    return bytes(d)

def bank(items):
    if not 1<=len(items)<=26 or any(len(d)!=352 for d in items): raise ValueError('Choose 1–26 profiles')
    if len(set(bytes(d[108:112]) for d in items))!=len(items):raise ValueError('Duplicate LUT key')
    data=bytearray(struct.pack('<4I',0x3141334C,len(items),352,0)+b''.join(items))
    struct.pack_into('<I',data,12,(-sum(x[0] for x in struct.iter_unpack('<I',data)))&0xffffffff)
    return bytes(data)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('cube',nargs='+',type=Path);ap.add_argument('--out',type=Path,default=Path('M1LUT.BIN'))
    ap.add_argument('--replace',action='store_true',help='explicitly replace an existing local M1LUT.BIN')
    a=ap.parse_args();files=[]
    for p in a.cube:
        files.extend(sorted((f for f in p.iterdir() if f.is_file() and f.suffix.lower()=='.cube'),key=lambda f:f.name.casefold()) if p.is_dir() else [p])
    if not 1<=len(files)<=26:ap.error('请选择 1–26 个额外的 .cube 文件。')
    if a.out.name.upper()!='M1LUT.BIN' or (a.out.exists() and not a.replace):ap.error('指定新目录中的 M1LUT.BIN，或用 --replace 确认覆盖。')
    if len({p.stem.casefold() for p in files})!=len(files) or any(p.stem.casefold()=='徕卡m9' for p in files):ap.error('名称重复，徕卡M9 已经内置。')
    entries=[]
    for p in files:
        if p.suffix.lower()!='.cube':raise ValueError(p)
        print('拟合',p.name,flush=True)
        target=K.lut.Cube.read(str(p))
        if target.dim!=3:raise ValueError('需要三维 LUT')
        entries.append(item(p.stem,K.describe(*K.convert(target))))
    output=bank(entries);a.out.parent.mkdir(parents=True,exist_ok=True)
    with a.out.open('wb' if a.replace else 'xb') as f:f.write(output)
    print(a.out.resolve(),len(output),'bytes')

if __name__=='__main__':main()
