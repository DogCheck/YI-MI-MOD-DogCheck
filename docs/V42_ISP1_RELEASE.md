# 小蚁 M1 | V42 拍摄页、ISP v1 主固件与 LUT 转换工具

**[下载 V42 完整包（ZIP，8,788,874 字节）](https://github.com/XiaoyiM1-reverse/YI-MI-MOD-DogCheck/releases/download/v42-isp1/YI-M1-DogCheck-V42-ISP1-Full-2026-12-29.zip)** · 2026-12-29 · 社区实验版，非官方固件

下载发布附件中的完整 ZIP，不要选 GitHub 自动生成的 `Source code`。本次发布的是成品包和说明，标签下的源码快照不包含 V42 的全部源码改动。

## 我需要哪个文件？

| 你的目的 | 解压后使用 | 注意事项 |
| --- | --- | --- |
| 只想把 `.cube` 导入相机 | `03_LUT转换工具_原生版/M1LUT转换工具.exe` | 在 Windows 上运行，无需 Python。生成或追加 `M1LUT.BIN`，不用刷机。 |
| 已装本项目 3.2-f3 ISP v1，想更新拍摄页 | `01_V42_SD模块/M1PLUS.BIN` | 只替换 SD 卡根目录的模块，保留原有色表和索引。无需重刷主固件。 |
| 研究新的色彩和降噪管线 | `02_ISP_v1_完整主固件_实验版/firmware.bin` | 四段完整主固件，包含 MAIN、ND1、IPL、PTBL。并非 SD 模块或原厂恢复包。 |

> **普通 3.2-f3 继续使用 V37，不要直接装 V42。** 两种主固件显示的版本号相同。无法确认是否已装 ISP v1 时，先保留原模块。不要把整个 ZIP 解压到 SD 卡，也不要把两个 BIN 相互改名。

## 拍摄和调色

- V42 扩大胶片、闪光灯、视频和照片规格、比例、格式、对焦模式及 PEAK 的触摸范围。按下时锁定目标，轻微移动不易误触对焦。点选参数后拨波轮，点 PEAK 进入峰值设置。
- 支持多页外置 LUT、七色 HSL、整体饱和度、滤镜强度、构图线、直方图及 1/8000 秒快门。回放时按照片索引查找实际使用的 LUT 名称，缺少索引或色表被改名时仍可能只显示 `LUT`。
- 新 ISP 色彩和降噪方案由 **@番茄君** 制作，DogCheck 移植到 3.2-f3 并适配拍摄模块。取景偶发横纹和 JPEG 亮度差仍需实拍验证。该模块为 `stall_trial: 1` 测试构建，跳过两处卡死重启判断，卡死时可能需要手动恢复。

## 使用前必读

1. **更新模块**：等相机停止写卡，正常关机。备份 `M1PLUS.BIN`、`M1LUT.BIN` 和 `M1LUT.IDX`（如有）。确认已装 ISP v1 后只换模块，重启并连接相机热点，访问 `http://192.168.0.10/lut`，应看到 `hud: 42`、`isp: 1`。若 `isp: 0`，停止使用，待写卡结束后关机恢复原模块。更换模块不会回退主固件。
2. **导入 LUT**：按 `LUT导入教程.txt` 拖入三维 `.cube`。追加时先载入备份的 `M1LUT.BIN`，再添加新文件，最多 26 个外置 LUT。把生成的 `M1LUT.BIN` 放到 SD 卡根目录，不是把 `.cube` 直接放进去。
3. **主固件风险**：先读 `安装教程.txt` 和 `04_验证资料/ISP_v1_验证报告.md`。建议仅离线研究。三次模拟写入中断后均无法正常冷启动，不能保证真机刷写安全。出现升级错误时保持供电、记录提示，不要反复点升级或强制断电。包内没有原厂恢复固件。

**对安装教程第三节第 6 步的补充：** `/lut` 由加载的模块提供，旧模块可能没有 `isp` 字段，未加载模块时也可能没有该页面。它不是独立的主固件检测工具。看不到该字段不代表刷写失败，不要据此重复刷机。

## 文件校验

| 文件 | 字节 | SHA-256 |
| --- | ---: | --- |
| 完整 ZIP | 8,788,874 | `F52F868C40D99B6C3DDC6A1A777CD206428E3B1A7F4F9EE6C468C93BC3029B6F` |
| `M1PLUS.BIN` | 833,764 | `D71637F82FC5F62E5678F975F93C3955D39576A2DC2C93DF72488CEC39C90DB4` |
| `firmware.bin` | 11,704,832 | `EA24C1F97A845F4D9AB1653B86BA766CEC9E4E0C541863928DCF1EBB957D0E6C` |
| `M1LUT转换工具.exe` | 126,464 | `CA15E9826586C459555117A8DC94AC82A53218BC49FC50301B8AF9C1240C4C95` |

## 致谢与许可

感谢李叶（@奶狗酸奶）和 [XiaoyiM1-reverse/yim1-m1-repro](https://github.com/XiaoyiM1-reverse/yim1-m1-repro) 提供增强模块、工具链和复现资料。参见 [ISP v1 移植与验证](ISP_V1.md)及[上游与第三方声明](../LICENSES.md)。仓库的 MIT 许可不涵盖完整固件和模块中的所有第三方内容。

Portra 400、UltraMax 400 和 Gold 200 相关数据从 Andrea Volpato 的 [spektrafilm](https://github.com/andreavolpato/spektrafilm) 衍生并修改，这部分数据沿用 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)。[发布页](https://github.com/XiaoyiM1-reverse/YI-MI-MOD-DogCheck/releases/tag/v42-isp1)随附 `CREDITS.txt`、`CHANGELOG.txt` 和 `SPEKTRAFILM_LICENSE.txt`，请与完整包一同保留，不用放入相机。
