# V58 AF：修正半按自动对焦时的横纹

[项目回顾](PROJECT_HISTORY.md) · [TNCS 色彩和白平衡](TNCS_V57.md) · [3.1 与 3.2 地址对照](TNCS_ADDRESSES.md) · [源码入口](../tools/build_tncs.py)

**V58 改的是 `firmware.bin` 中的 MAIN，卡上的 `M1PLUS.BIN` 沿用 V57。** 测试机反馈，原来 AF-S / AF-C 半按出现的横纹已经消失，取景流畅。仍有偶发整机卡死，原因未确定。本页记录这台机身的反馈和离线验证，不等于所有镜头、光照和机身都通过了稳定性测试。

## 从现象到修改

松开快门后画面正常，重复半按时横纹的位置和样式会变。后来进一步缩小到自动对焦模式。绿框出现和横纹发生的时间接近，但仅凭屏摄不能断定是绘框造成的。我们保留原来的合焦框、传感器调用、对焦扫描和帧调度，转而对比从半按进入 AF、再恢复普通取景的 ISP 配置。

在 [ARM 对照](v58/af_arm.json) 中，3.2-f3 和 V57 都能复现两种异常。这里的数字是注入的**相机内部增益**，不应直接当作照片 EXIF ISO。

| 注入条件 | 旧路径观测 | V58 要求 |
| --- | --- | --- |
| 配置中途从 100 变到 1600 | `0x30210B1C` 出现混合值 `0xFF0030` | 本次保持 `0x30`，新值留给下次配置 |
| 从 1600 变到 100 | 出现混合值 `0x20` | 本次保持 `0xFF0020` |
| 原取景增益 900，期间测光提交 1234 | 临时调用退出时又写回 900 | 保留测光刚提交的 1234 |

这给「增益读取和更新时序冲突」提供了可重复的证据。V58 同时改变了 AF 临时降噪的选择，尚不能把所有横纹都归因于其中某一项，也没有在模拟器中生成传感器横纹像素。

## V58 具体改了哪里

[tncs_af.S](../src/firmware/tncs_af.S) 只在照片 M/P/A/S、格调 `0` 或 `0x27..0x30`、ISP bank 0 且符合 AF 条件时接管临时配置。非目标调用按原路径处理，普通取景和成片继续走 V57 TNCS。

| 3.2-f3 VA | 入口 | 行为 |
| --- | --- | --- |
| `0x3D8DE8` | `af_enter` | 进入 `0x15` 配置，采样本次 AF 增益，不临时覆盖全局取景增益。 |
| `0x3D8E1C` | `af_return` | `0x16` 恢复时重新采样当时的取景增益，不把进入 AF 前的旧值写回。 |
| `0x3D6ABC` | `af_words` | 只对匹配本次调用的目标配置复用 `live_publish`，合并每个寄存器的高、低字段后一次写入。不同寄存器仍逐个提交。 |
| `0x3D6CB4` | `af_nr` | 这两次临时配置用原厂降噪，不再按成片增益套用 TNCS 低增益关降噪的条件。 |

相对 V57，重新解包后的差异限定在以上四条跳转和 `0x927000` 起的 **268 字节**。V57 的 12 KiB 校验区、原 f3 加载器以及 ND1、IPL、PTBL 三段内容不变。整包仍包含四段，不能把「只改 MAIN」理解成可单独刷写 MAIN 的说明。

## 版本核对

| 文件 | 字节 | SHA-256 |
| --- | ---: | --- |
| V58 AF `firmware.bin` | 11,704,832 | `50bc31b65f97447d55ea0dfa0037251434d201d5c5f266f5e9dbc3a2128e29b3` |
| 用于对照的 V57 `firmware.bin` | 11,704,832 | `f4a7708480a7a2b5f0385f78373a08b3478bf5c925d6a7fea0a014abe1126c80` |
| 两版共用的 V57 `M1PLUS.BIN` | 833,764 | `01fe4fd9985d647695faed1579c284234de3d3ace83c06ee16e72a940008e53b` |

调试服务已开启时，`/lut` 显示 `hud:57`、`pipeline:TNCS-57`、`isp:1` 是正常情况，不能只凭这个字段区分 V57、V58 主固件。`M1LUT.BIN` 格式没变。首页的 V42 历史包不属于本组合。以上哈希用于辨识已有文件，这次源码提交不附整包。

## 参考与输入

- **@番茄君**：提供最终版《小蚁 M1（3.1-cn / IMX269）ISP 色彩与降噪方案可复现技术规范》、自动白平衡算法和补充 C 参数表。感谢他提出检查增益取值和时序的方向。DogCheck 负责 3.2-f3 实现、与 v149 的配合及 AF 路径修正。
- **李叶（小红书 @奶狗酸奶）**：原始固件修改资料。感谢 [XiaoyiM1-reverse/yim1-m1-repro](https://github.com/XiaoyiM1-reverse/yim1-m1-repro) 的复现工程、构建工具、模拟器和 [3.1base 地址研究](https://github.com/XiaoyiM1-reverse/yim1-m1-repro/tree/3.1base)。地址表固定到 [0b31ecf 的 research31/addresses.csv](https://github.com/XiaoyiM1-reverse/yim1-m1-repro/blob/0b31ecf9b13140c629abf52211a8d7807d325c3a/research31/addresses.csv)，未用 3.1 镜像作为生成包的底包。
- 本仓库按相对路径提供修改文件，非完整上游工程。许可与第三方材料见 [LICENSES.md](../LICENSES.md)。原厂文件、完整模块、作者 PDF 与 C 原件、商业 LUT、字形和私人设备日志不随本次提交分发。请自行取得有权使用的输入。

| 本地输入 | SHA-256 |
| --- | --- |
| `work/32plus_orig/firmware.bin`，3.2-f3 | `c3fbfc8875e734e68c2e18688a6dd17ddfe3687257bf85c9c72da93ac5a2d84a` |
| `work/32plus_orig/M1PLUS.BIN`，原始 v149，仅构建模块需要 | `99a838893d2635713c2570c36df8e3847f59fbac1080806389069c1becc501da` |
| `stock31.zip` 内唯一以 `/firmware.bin` 结尾的 3.1-cn 文件，非 ZIP 哈希 | `97dfa394efc91f8643c3b1a0673be2dd96590754b29080ce60d3498ebe3d15be` |
| `addresses.csv`，保留原始字节及换行 | `e7468e47e675070b8bbaa2bfda3644922512eb35bce0ca3718c216205feef321` |
| `Xiaoyi_M1_ISP_Color_NR_Repro_Spec.md.pdf`，最终 12 页版 | `963d4295b61be339475271a7b3e21fba070d59bbc74a1673198773c775530133` |
| `M1 31cn Isp Color Nr.c`，含 2048 点 Gamma | `f24931592f6c9171de1548e2e6c6fddc9584a910c3b5a4743d13af99c0faa836` |

## 离线复现

在独立的[上游工作副本](https://github.com/XiaoyiM1-reverse/yim1-m1-repro/tree/d5392ab30a25a394b80508fef93f4c7083e671bb)中，按相对路径合并本项目 `src`、`tools`、`tests`，保留上游其余文件和 `sim`。按上游说明准备环境，包括 Python 3.10 或以上、Zig 0.13.0、Capstone、Unicorn、NumPy、Pillow，另需 `pypdf`。升级模拟还要本地 `official/firmware_3.2-cn.bin`。不要用 Python `-O` 关闭断言。

下面是 Windows PowerShell 示例。参考 ZIP 和 CSV 放入 `input/refs`，PDF、补充 C 文件放入 `input`。每个构建目标用新目录。命令只在电脑本地运行，不连接相机。

```powershell
$env:PYTHONPATH = 'tools;tests;sim'
$spec = 'input/Xiaoyi_M1_ISP_Color_NR_Repro_Spec.md.pdf'
$tables = 'input/M1 31cn Isp Color Nr.c'
$prior = 'out/v57/M1-TNCS-32f3.V57.OFFLINE.bin'
python -B tools/build_tncs.py --upstream . --refs input/refs --spec $spec --header $tables --f3 --out out/v57
python -B tools/build_tncs.py --upstream . --refs input/refs --spec $spec --header $tables --f3 --af --out out/v58
python -B tests/test_tncs_af.py --upstream . --out out/v58 --prior $prior
python -B tests/test_tncs.py --upstream . --out out/v58 --spec $spec --header $tables --camera --update --from-v57 $prior
Get-FileHash -Algorithm SHA256 -LiteralPath $prior, 'out/v58/M1-TNCS-32f3.V58-AF.OFFLINE.bin'
```

保留生成的 `build/manifest.json` 和原始文件名。`--header` 在这里指补充 C 文件；`--dogcheck-gamma` 和 `--simulate-interpolated` 都不是作者完整曲线。若任一输入或校验值不匹配，停止并核对来源，不要删去检查。

**模块是可选的独立步骤。** 构建工具的 `--tncs-f3` 只接受上面的 V57 整包，不能传 V58。还需要原始 v149、上游资源、本机字体和已核验的 M9 拟合文件或原始色表。下面按参考模块参数列出，`--stall-trial` 会跳过两处卡死重启判断，不能证明卡死已经修复。RTOS 测试读取与模块同目录的 `symbols.json`，并检查参考模块的哈希。

```powershell
python -B tools/build_lut_page.py --fit 'input/徕卡M9.json' --out out/module57 --fast-peaking --stall-trial --lensless-focus --tncs-f3 $prior
python -B tests/test_tncs_af.py --upstream . --out out/v58 --prior $prior --rtos --module out/module57/build/M1PLUS.BIN
$env:M1_ISP_IMAGE = $prior
$env:M1_PEAK_BUILD = 'out/module57/build'
python -B -m unittest test_m1_compare_light test_soft_peak test_ae_preview
```

最后一行验证的是以 V57 为基线的模块功能；它不替代前面的 V58 回归。历史配套工具 [test_tncs_pair.py](../tests/test_tncs_pair.py) 也锁定 V57 输入，不能将其直接改名当作 V58 测试。

## 证据和限制

| 记录 | 实际检查的内容 |
| --- | --- |
| [构建清单](v58/manifest.json) | 来源哈希、代码布局、打包、34 处地址对照和 33 处修改。 |
| [ARM 注入](v58/af_arm.json) | 22 组固定值、110 组单次变更、22 组多次变更、264 组模式组合、17 组旁路和 15 组直接调用。目标路径未新增全局取景增益写入。 |
| [RTOS 半按与拍摄](v58/af_rtos.json) | 原始 f3、V57、V58 共 19 组对照、39 轮半按与松手，覆盖 AF-S、AF-C、MF、有无模块和模拟镜头未就绪；另测拍照流程。镜头未就绪时未进入同一 AF 配置，不能据此推断无电子镜头的实拍表现。 |
| [无模块回归](v58/regression.json) | 5,200 字节表格、52 组 AWB、192 组 ISP、138 组非目标对照；FAT32 和 exFAT 模拟拍照、冷启动、升级及回退。 |
| [V57 模块启动](v58/v57_boot.json) · [配套拍摄](v58/v57_camera.json) | V58 主固件搭配原 V57 模块，核对正常、缺失、损坏、版本错配，以及 11 种格调、HSL 修改和复位、110 种切换、6 种中断与两种模拟卡。 |

模拟器使用合成的镜头状态、测光和中断，不能验证真实 ISP 像素、显示扫描、DMA 时序或长时间运行。需要实机复核时，可在稳定光源下固定构图和镜头，分别用固定 ISO 200 和自动 ISO，比较 AF-S、AF-C、MF 半按、保持、松开的画面与同次 JPEG。反馈请区分「只在取景出现」和「写进照片」，不要公开私人设备日志。

**刷机风险：** 正常模拟中，从原始 f3 或 V57 升级和回退，菜单与开机两条路径均完成 59 笔写入和回读。第 2、30、58 笔写入后分别模拟断电，MAIN 均无法正常启动。正常回退依赖可工作的 MAIN，不是独立救砖手段。没有确认恢复条件前不建议刷写。升级失败时保持供电，不要在同一次开机中再次启动升级，也不要拔电池或拔卡。
