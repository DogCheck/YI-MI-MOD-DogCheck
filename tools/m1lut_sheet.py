"""M1 v149 proof sheet: apply the provided CUBE and the actual compiled profile to the same RGB pixels."""
import io, os, sys, struct
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
os.environ['M1_FIRMWARE']=str(ROOT/'work/32plus_orig/firmware.bin')
import cube2look as K
import f2image

def profile(data):
    at=0x164D1B0-0x15DA000
    nodes=np.frombuffer(data,'u1',72,at).astype(int).reshape(24,3)
    nodes[:,2]=(nodes[:,2]+128)%256-128
    slopes=np.frombuffer(data,'u1',17,at+72).astype(int)
    mat,table=struct.unpack_from('<II',data,at+96)
    w=np.frombuffer(data,'<u2',9,mat-0x15DA000).astype(int)
    w=(w+1024)%2048-1024
    model=K.from_units(nodes,slopes,w[[0,1,2,4,3,5,7,8,6]].reshape(3,3))
    model.tone=K.M.GAMMA,np.frombuffer(data,'<u2',2048,table-0x15DA000).astype(float)/8190
    return model

def picture(index):
    fw=f2image.image(); a=0x6e68e4+index*8
    return Image.open(io.BytesIO(fw.read(fw.u32(a),fw.u32(a+4)))).convert('RGB')

def sheet(cube,root):
    target=K.lut.Cube.read(str(cube));model=profile((root/'trial/M1PLUS.BIN').read_bytes())
    result=Image.new('RGB',(1312,870),'#f4f3ee');draw=ImageDraw.Draw(result)
    def text(x,y,s,sz=21,col='#232523'):
        draw.text((x,y),s,font=ImageFont.truetype('C:/Windows/Fonts/msyh.ttc',sz),fill=col)
    draw.rectangle((32,30,41,66),fill='#c0332c')
    text(58,22,'徕卡M9   /   色彩对照',32);text(1033,35,'YI M1     ·     64³  CUBE',20,'#706f68')
    for j,s in enumerate(('原图','原始 CUBE 调色','M1 机内参数模拟')):text(32+420*j,92,s,21)
    for row,idx in enumerate((0,4)):
        rgb=np.array(picture(idx).resize((408,306),Image.Resampling.LANCZOS),float)/255
        want=target(rgb);fit=np.concatenate([model(block) for block in np.array_split(rgb,6)],axis=0)
        print('image',idx,'model vs CUBE, mean DE00',round(float(K.M.de2000(K.M.to_lab(want),K.M.to_lab(fit)).mean()),3),flush=True)
        for j,a in enumerate((rgb,want,fit)):
            result.paste(Image.fromarray((a.clip(0,1)*255+.5).astype(np.uint8)),(32+420*j,135+row*318))
    text(32,788,'同一幅样图分别应用原始 LUT 与模块中的色彩参数。右列由软件计算，不是真机拍摄的 JPEG。',19,'#545650')
    text(32,822,'取景与拍照共用色彩配置；实际颜色还会受到曝光、白平衡和光线影响。',17,'#70716a')
    dest=root/'preview';dest.mkdir(exist_ok=True,parents=True);result.save(dest/'M9_LUT.png')

if __name__=='__main__':sheet(Path(sys.argv[1]),Path(sys.argv[2]))
