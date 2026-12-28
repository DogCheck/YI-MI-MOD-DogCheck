"""Package a local, offline drag/drop converter without firmware or sample pictures."""
import os, sys, zipfile
from pathlib import Path
import numpy as np
HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
import cube2look as K

def make(dst):
    folder=dst/'tools';folder.mkdir(parents=True,exist_ok=True)
    c,w,_=K.samples()
    np.savez_compressed(folder/'samples.npz',rgb=c,weight=w,gamma=K.M.GAMMA)
    for name in ('films.py','lut.py','colour_model.py','cube2look.py','pack_m1_lut.py'):
        content=(HERE/name).read_text(encoding='utf8')
        # Deploy only the conversion path. Existing source files are not changed.
        if name=='lut.py':
            content=content[:content.index('def main_gamma():')]+'''def main_gamma():
    return np.load(os.path.join(HERE,'samples.npz'))['gamma']

'''+content[content.index('YC = np.array'):]
        if name=='cube2look.py':
            content=content[:content.index('def samples(')]+'''def samples(pictures=(),seed=5):
    if pictures or seed!=5: raise ValueError('This kit uses precomputed image samples')
    with np.load(os.path.join(HERE,'samples.npz')) as f:
        return f['rgb'], f['weight'], None

'''+content[content.index('def frame(want):'):]
            content=content[:content.index('def main():')]
        (folder/name).write_text(content,encoding='utf8')
    script=['@echo off','setlocal','chcp 65001 >nul','set "OPENBLAS_NUM_THREADS=1"',
            'set "PY=%USERPROFILE%\\.cache\\codex-runtimes\\codex-primary-runtime\\dependencies\\python\\python.exe"',
            'if not exist "%PY%" set "PY=python"',
            'if "%~1"=="" (echo Drag 1-8 .cube files onto this script. & pause & exit /b 1)',
            'set "DEST=%~dp0output_%RANDOM%_%RANDOM%"',
            '"%PY%" -X utf8 -B "%~dp0tools\\pack_m1_lut.py" %* --out "%DEST%\\M1LUT.BIN"',
            'if errorlevel 1 (echo Conversion failed. & pause & exit /b 1)',
            'echo Copy the new M1LUT.BIN to the root of the SD card.', 'pause']
    (dst/'CUBE_to_M1.cmd').write_bytes(('\r\n'.join(script)+'\r\n').encode('ascii'))
    for name in ('LICENSE','LICENSES.md'):(dst/name).write_bytes((ROOT/name).read_bytes())
    (dst/'使用说明.txt').write_text('''小蚁 M1 · 第二页 LUT 导入器（Windows）

徕卡M9 已内置，不需要转换。这里添加的是另外 1–8 个三维 .cube 文件。
1. 完整解压，把要放在第二页的文件一起拖到 CUBE_to_M1.cmd 上，或拖一个文件夹。文件夹按名称排序。
2. 等程序显示完成。生成的 output_... 文件夹中只有一个 M1LUT.BIN，里面包含所选全部色彩。工具不连接相机，也不会直接写卡。
3. 相机关机后，把 M1LUT.BIN 放到卡根目录，与支持第二页的 M1PLUS.BIN 并列。替换旧色表前请备份。安全弹出后冷启动。
4. 右滑 → 在右侧九宫格向下滑。第一格是内置徕卡M9，后面是刚导入的文件。文件名不要重复，尽量不超过 4 个汉字。太长时工具会提示缩短。

可以反复使用。每次生成的是一整套色表，不是追加。移除外置色表不会移除内置徕卡M9。原始 .cube 不能直接放到相机上使用。
要求：Python 3.12、NumPy、Pillow，Windows 自带微软雅黑。优先使用本机现有解释器，找不到时使用 PATH 中的 python。
机内是色彩参数拟合，并非逐像素执行原始 3D LUT。外置色表使用精简拟合，适合标准照片风格的 LUT，不做 Log 还原。
基于 XiaoyiM1-reverse / Phiedeir 项目与原作者李叶的色彩模型，详见随附许可。仅供本机自用。
''',encoding='utf-8-sig')

def archive(dst):
    with zipfile.ZipFile(dst.with_suffix('.zip'),'w',zipfile.ZIP_DEFLATED) as z:
        for f in sorted(dst.rglob('*')):
            if f.is_file() and '__pycache__' not in f.parts:z.write(f,f.relative_to(dst.parent))

if __name__=='__main__':
    dst=Path(sys.argv[1]).resolve();make(dst);archive(dst)
