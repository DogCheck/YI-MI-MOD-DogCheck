# M1LUT.BIN 格式说明

`M1LUT.BIN` 是本项目定义的外置 LUT bank。相机从 SD 卡根目录读取它。文件中的每个条目是拟合后的 ISP 参数，不是完整的 `.cube` 数据。

所有整数均为 little-endian。

## 文件头

文件头固定为 16 字节：

| 偏移 | 大小 | 内容 |
| --- | ---: | --- |
| `0x00` | 4 | Magic：`0x3141334C` |
| `0x04` | 4 | 条目数量，范围 1 到 26 |
| `0x08` | 4 | 单条记录大小，固定为 352 |
| `0x0C` | 4 | 32 位加法校验补数 |

总文件大小必须严格等于 `16 + count * 352`。把整个文件按 32 位无符号整数相加，结果必须为零。

## 条目

每条记录固定 352 字节。当前公开接口中稳定使用的字段如下：

| 条目内偏移 | 大小 | 内容 |
| --- | ---: | --- |
| `0x00` | 89 | 相机 CEQ/亮度记录 |
| `0x59` | 1 | 外置记录必须为 0 |
| `0x68` | 4 | 类型值，当前为 40 |
| `0x6C` | 4 | LUT key |
| `0x84` | 220 | 88 x 20 的 1 bpp 名称位图 |

LUT key 使用 `0x6C000000 | low24(crc32(UTF-8 名称 + 89 字节记录))` 生成。一个 bank 内不允许出现重复 key。

名称位图按行存储，每 8 个像素压入一个字节，低位对应靠前像素。名称必须能在 88 x 20 区域内排版；转换工具会拒绝过长名称、控制字符、空白位图和重复名称。

## CEQ 记录校验

89 字节记录由 24 个节点和斜率参数编码。除转换器自身的拟合校验外，相机还检查亮度段归一化：

```text
sum(record[i] + record[i + 1], i = 72..87) == 4095
```

不要手工修改记录。文件头校验正确并不代表每条 LUT 都具有有效的 ISP 参数。

## 支持的 CUBE 输入

转换器接受标准文本 `.cube` 中的三维 LUT：

- 必须包含 `LUT_3D_SIZE`；
- 不支持 `LUT_1D_SIZE`；
- 尺寸范围为 2 到 256；
- 支持 `DOMAIN_MIN`、`DOMAIN_MAX` 和 3D input range；
- 颜色行数量必须严格等于 `size^3`；
- 数值必须有限，不能包含 NaN 或 Infinity。

转换过程使用四面体插值采样目标 LUT，再拟合到相机的紧凑参数模型。由于模型能力有限，结果不会逐点等同于源 `.cube`。

## 追加与备份

Windows 工具支持新建 bank，也支持向现有 `M1LUT.BIN` 追加：

- 先验证 magic、数量、记录大小、总长度和校验；
- 保留现有记录的原始字节和顺序；
- 拒绝重复 LUT key；
- 追加后总数不得超过 26；
- 就地覆盖现有文件时创建 `M1LUT.BIN.bak`。

更新前仍建议把原文件复制到其他目录。不要把 `.bak` 当作唯一备份。

## 最小解析示例

```python
import struct
from pathlib import Path

data = Path("M1LUT.BIN").read_bytes()
magic, count, size, checksum = struct.unpack_from("<4I", data)
assert magic == 0x3141334C
assert 1 <= count <= 26
assert size == 352
assert len(data) == 16 + count * size
assert sum(struct.unpack(f"<{len(data) // 4}I", data)) & 0xFFFFFFFF == 0

records = [data[16 + i * size:16 + (i + 1) * size] for i in range(count)]
```

完整生成逻辑以 `tools/pack_m1_lut.py` 和 `tools/m1lut_native/M1LutTool.cs` 为准。
