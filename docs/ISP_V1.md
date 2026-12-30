# ISP v1 系列：3.2-f3 移植与验证

> 这是早期实验记录。后续的 [V57 TNCS](TNCS_V57.md) 和 [V58 AF](TNCS_V58_AF.md) 从原始 3.2-f3 重新生成，不是在 v1.5 上继续打补丁。以下模块和打包命令不适用于 TNCS。

**原始 ISP 色彩管线与降噪方案作者：@番茄君。** 依据《小蚁 M1（3.1-cn / IMX269）ISP 色彩与降噪方案可复现技术规范》移植。原规范中的地址以 3.1-cn 为例，不能直接套在 3.2-f3 上。这里发布的是 DogCheck 的移植代码、模块适配和测试，不包含规范原文、原厂镜像或完整模块。

## V55：无镜头对焦选择

已运行 ISP v1.3 的机身只需更换 SD 卡根目录的 `M1PLUS.BIN`，无需为选档升级主固件。M 档、无镜头、普通照片取景时，点顶部 `PEAK` 左侧的对焦模式，蓝框出现后拨轮可双向循环 `MF → AFS → AFC → MF`。无镜头没有可驱动的对焦马达。未验证重启或重新装镜头后的选项保持情况。

- [拨轮逻辑](../src/mta/lut_page.c)仅在镜头在位标志为零时允许无镜头选 AF。保留模式许可表、延时拍摄的 AF-C 限制及半按、录像、写卡等保护。装镜头时沿用动态许可判断，不伪造镜头在位。
- V55 仍以完整的 **ISP v1.3** 为构建输入，未改变其色彩入口。`--lensless-focus` 不加则为 V54。测试版沿用 `--stall-trial`，可能无法从卡死状态自行恢复。V55 测试模块 833,764 字节，SHA-256 `7D1B6D336725AE2164AA37FA6965B74FE683C8F20159C3E6E7AAAE42FE4E40EC`。调试服务启用时 `/lut` 的 `hud` 为 55。
- [RTOS 测试](../tests/f3_focus_drill.py)在 v1.3、v1.4 上核对六次正反向拨轮、原厂设置任务以及两种 AF 模式半按、松手后的读数。[HUD 测试](../tests/test_lut_page.py)另核对三种标签的绘制、忙碌状态与镜头在位的限制。仅离线验证。

```powershell
python tools/build_lut_page.py --fit input/徕卡M9.json --out out/v55 --fast-peaking --stall-trial --isp-f3 out/full13/firmware.bin --lensless-focus
python tests/f3_focus_drill.py --upstream . --image out/full13/firmware.bin --module out/v55/build/M1PLUS.BIN
```

## ISP v1.5 B：半按与取景帧同步实验

**只用于离线验证，不是已消除横纹的稳定版。** 完整四段包 11,704,832 字节，SHA-256 `756D813CE8BCFB845BDB5AB1513813A17B837B35C80E9AC969A00817B6ABD005`。仅改主固件，保留 @番茄君 的 ISP 参数、v1.3 增益与曲线处理、v1.4 缓存保护，不重编 V54/V55。早期未限制无效快门值的 A 版已弃用，打包器不接受它。

普通单张半按不一定重启 RAW。v1.4 在这条路径只执行 `0x2dc26c(0)`。v1.5 在 `0x36e390` 调用 SetAE 算完曝光后、`0x36e428` 调用提交函数前，由[半按分支](../src/firmware/isp_live_half.S)补上与松手流程相同的 `0x2dc26c(1)`，再由原流程恢复。解压后相对 v1.4 仅改变 `0x36e3a0` 一条指令并使用 `0x924e88` 起的 424 字节空白区。原条件调用、高速 RAW 分支不变。非照片取景、忙碌、录像、放大、模式不匹配、测光快门不在 80 至 60000000 微秒、取景事件不满足或已松手时，不触发新增同步。

[半按对照](../tests/test_isp_half.py)恢复模拟器默认跳过的取景和 AE/AF 流程，驱动合成帧中断。裸机三个缓存相位共 39 次常规拨盘测试的提交值与 v1.4 相同；模拟延迟 1 次、3 次帧完成事件，也观察到新分支等到下一次完成后才提交。原厂等待没有固定超时，永久缺帧有挂起风险。模拟器没有真实传感器、标定、ISP DMA 或显示扫描，不能验证实机画质、锁焦速度或横纹是否消失。

装 V54/V55 的自由测光对照**没有全部通过**。STANDARD 下有一次高速 A 档快门差异，外置 LUT 下有一次 M 回 P 差异。后者在进入新分支之前测光输入就已不同。模拟器跳过了依赖标定的 `0x37000c`，已知同步会改变后续采样时间，不能排除实机影响。`--meter-bv` 仅在模拟器向两处原厂读数入口提供相同的场景输入（每 EV 为 1024），不改计算输出。`--first-only` 保留第二次独立测光，用于区别高速分支。诊断记录与正常结果分开保存，发现有效曝光差异时保存 JSON 并返回非零。不能用诊断记录替代打包前的裸机测试。

以下命令在具备原工程工具链、模拟器与完整基线镜像的工作目录执行。`out/main15` 和 `out/full15` 须为新目录。脚本不访问相机。

```powershell
python tools/build_isp_gain.py --upstream . --v1 input/v1/firmware.bin --out out/main15 --v15
python tests/test_isp_gain.py --upstream . --v1 input/v1/firmware.bin --out out/main15
python tests/test_isp_raw.py --upstream . --v13 out/full13/firmware.bin --v14 out/full14/firmware.bin --out out/main15
python tests/test_isp_half.py --upstream . --v14 out/full14/firmware.bin --out out/main15
python tools/pack_isp_f3.py --upstream . --source out/main15 --out out/full15
python tests/test_isp_gain.py --upstream . --v1 input/v1/firmware.bin --out out/full15 --full
python tests/test_isp_raw.py --upstream . --v13 out/full13/firmware.bin --v14 out/full14/firmware.bin --out out/full15 --full
python tests/test_isp_half.py --upstream . --v14 out/full14/firmware.bin --out out/full15 --full
python tests/f3_update_drill.py --upstream . --installed out/full14/firmware.bin --out out/full15 --full
```

模块对照在完整包的半按命令后加 `--module out/v55/build/M1PLUS.BIN`，旁边须有相应 `symbols.json`。外置组再加 `--bank input/M1LUT.BIN`。固定输入对照分别加 `--meter-bv 2378`（标准）和 `--meter-bv 6144`（外置）。`--repeat-p` 保持 P 档，连续 12 次半按松手，第 13 次半按后全按拍照。模拟断电可使 MAIN 无法解码，正常回退依赖能工作的 MAIN。没有独立恢复条件时不建议刷写。

## ISP v1.4：半按取景缓存实验

**仅离线实验，未证实横纹根因，不建议刷机。** 相对 v1.3，解压后只改 MAIN 的两个分支和 364 字节空白。保留 @番茄君 的参数和已有增益、CEQ 修正，不依赖 V55。四段包 11,704,832 字节，SHA-256 `E299792EC342BC483DC52C91406A9D98FFAD9256A74E38E9FFA9F7AB4B7E4B6C`。

[取景缓存保护](../src/firmware/isp_live_raw.S)匹配通道 0 的普通照片取景描述符及已知三槽表。`0x28fe58` 在局部副本里把误带入的 YUV 首地址换为第三个 RAW 地址；`0x290694` 将下一槽与上限合成一次写入，超出 0 至 2 时回到 0。其他描述符走原逻辑。模拟器不能确认硬件是否读取第四个位置、是否采到中间值，也无法生成真实横纹。

```powershell
python tools/build_isp_gain.py --upstream . --v1 input/v1/firmware.bin --out out/main14 --v14
python tests/test_isp_gain.py --upstream . --v1 input/v1/firmware.bin --out out/main14
python tests/test_isp_raw.py --upstream . --v13 out/full13/firmware.bin --out out/main14
python tools/pack_isp_f3.py --upstream . --source out/main14 --out out/full14
python tests/test_isp_raw.py --upstream . --v13 out/full13/firmware.bin --out out/full14 --full
python tests/test_isp_gain.py --upstream . --v1 input/v1/firmware.bin --out out/full14 --full
python tests/f3_update_drill.py --upstream . --installed out/full13/firmware.bin --out out/full14 --full
```

## ISP v1.3 与 V54（离线实验版）

V54 关闭的是 **M1PLUS 启动时把新色彩管线还原为原厂的逻辑**，不是关闭 @番茄君 的管线，也不是关闭 LUT。标准、无调色时应走 v1.3 自身的矩阵、Gamma、CEQ 和降噪。原来的 `M1LUT.BIN` 不需要转换；模块负责映射胶片和 HSL，不再重复实现主固件的取景增益、低增益降噪替换和曲线预写。

| 文件 | 字节 | SHA-256 |
| --- | ---: | --- |
| 3.2-f3 ISP v1.3 完整 `firmware.bin` | 11,704,832 | `00E12A3C58A0FD3708497DB86499A96DBFFD51315EB3F39BC201015859D8A6E7` |
| V54 `trial/M1PLUS.BIN` | 833,764 | `D31923F7070DC6F26B702CCF7C2F945903FDABE2EBA1862FB1FC3749A1C1C6F0` |

- [取景增益](../src/firmware/isp_live_gain.S)：全配置及半按松手的局部回调各用一次取景增益快照。合并三个寄存器各自的高低字段写入，不保证三个字同时提交。不改变拍照增益的来源。
- [取景 CEQ](../src/firmware/isp_live_ceq.S)：在启用的表之间切换时先逆序提升色相节点，更新曲线载荷后再启用；禁用时不读取未初始化的曲线数据。两处修正都在 MAIN 内，不依赖 SD 模块。
- [模块入口](../src/mta/ext32plus.c)在安装 v149 之前[核对 18 条指令和两个色表端点](../src/mta/lut_isp_v1.c)。不符则退出，不会退回原厂色彩。构建时校验整包，开机检查并非整包哈希。模拟器中原始 f3、v1、v1.1、v1.2 均未安装 V54；v1.3 加载后 `/lut` 应有 `hud:54` 和 `isp:1`。

在合并好的上游工作副本执行下列离线步骤。`input` 为自行准备的资料，`out` 下的构建目标需为新目录。`--stall-trial` 沿用参考模块跳过两处卡死重启判断的行为；不加该选项将得到另一份模块，不能套用上表校验值。

```powershell
python tools/build_isp_gain.py --upstream . --v1 input/v1/firmware.bin --out out/main13
python tests/test_isp_gain.py --upstream . --v1 input/v1/firmware.bin --out out/main13
python tools/pack_isp_f3.py --upstream . --source out/main13 --out out/full13
python tests/test_isp_gain.py --upstream . --v1 input/v1/firmware.bin --out out/full13 --full
python tools/build_lut_page.py --fit input/徕卡M9.json --out out/v54 --fast-peaking --stall-trial --isp-f3 out/full13/firmware.bin
python tests/test_lut_v38.py --image out/full13/firmware.bin --v37 input/v37 --out out/v54 --bank input/M1LUT.BIN
```

`--bank` 需一条非中性的转换工具记录。v1.3 不允许与 `--stock-on-isp-f3` 或 `--isp-sync` 混用。[配套测试](../tests/test_lut_v38.py)覆盖 24 组标准配置与裸主固件的对照、26 个外置槽、110 种切换、拍摄与反向回放，以及半按和松手途中注入的增益变化。模拟器只验证指令、寄存器写入和模拟外围设备，不证明横纹已在真机上消失。

**没有验证独立恢复途径前，不建议刷写。** 模拟正常升级和回退成功，但第 2、30、58 笔写入后分别模拟断电，均导致 MAIN 无法解码。出现升级错误应保持供电，不要在同一次开机中重试或拔电池。

## 历史主固件与 SD 模块

| 部分 | 作用 |
| --- | --- |
| [3.2-f3 MAIN](../src/firmware/isp_f3.c) | 实现 @番茄君 的双光源色彩矩阵、24 节点 CEQ、主 Gamma 暗部曲线、暗部色彩阈值和分档 2D 降噪。主 Gamma 只替换前 256 点，后 1792 点沿用原表。 |
| [V41 适配层](../src/mta/lut_isp_v1.c) | 把既有 LUT 相对旧标准的变化映射到新节点，再合成七色 HSL、整体饱和度和强度。复用旧 M9 Gamma 的空间，不改外置文件格式。 |
| [取景与调色](../src/mta/lut_page.c) | 保留标准、8 款内置胶片、M9 和最多 26 个外置 LUT 的独立调整。拍摄写卡期间推迟更新，只应用最后一次选择。 |

以下为历史 ISP v1 验证记录。传入旧 ISP v1 完整包时，单独使用 `--isp-f3` 仍构建 V45。旧[原色 LUT](FEATURES.md#原色-lut) 兼容模块会在运行内存恢复原有色彩和降噪入口，不改变已安装的主固件；不要与 v1.3 混用。

## 离线复现

将本仓库的 `src`、`tools`、`tests` 按同名路径合并到 [yim1-m1-repro](https://github.com/XiaoyiM1-reverse/yim1-m1-repro) 的独立工作副本。沿用上游工具链和资源布局，使用未开启 `-O` 的 Python。所有输入由使用者自行准备，校验不符时请停止，不要跳过检查。

| 参考文件 | SHA-256 |
| --- | --- |
| 3.2-f3 原始底包 `work/32plus_orig/firmware.bin` | `C3FBFC8875E734E68C2E18688A6DD17DDFE3687257BF85C9C72DA93AC5A2D84A` |
| @番茄君 的规范原文件 | `ABDA137A8E99CFE15C08ECB6A4B56CD60749C78329F53BCA3FF56B427BD34D07` |
| ISP v1 完整四段镜像，11,704,832 字节 | `EA24C1F97A845F4D9AB1653B86BA766CEC9E4E0C541863928DCF1EBB957D0E6C` |
| V40 `--fast-peaking --stall-trial` 测试模块，833,764 字节 | `5CA20BB6DC64807C9D9933B5A7150B0C3F9576190C10D331E794C1C1045D797A` |
| V41 `--fast-peaking --stall-trial` 测试模块，833,764 字节 | `EACE72955FFAB0D8ED3610593FCD43AB88B307C0A81EEE42AB3D72A092835129` |

1. [主固件构建](../tools/build_isp_f3.py) 从本地规范原文件和[已校验的历史 V37 模块](../README.md#v37-取景调色)生成仅含 MAIN 的仿真镜像。`--spec` 指向原文件，`--v37` 指向模块文件，`--out` 指向新目录。请保留生成的 `build/manifest.json`。
2. [完整包校验与组装](../tools/pack_isp_f3.py) 的 `--upstream` 指向工作副本，`--source` 指向上一步的输出目录，`--out` 必须是尚不存在的新目录。脚本另需本地 `official/firmware_3.2-cn.bin`，核对未改动的 ND1、IPL、PTBL。输出仅用于离线验证，不要放在相机存储卡上。
3. 若已有上表的完整镜像，可直接按[模块构建说明](FEATURES.md#v41-专用测试模块)使用 `--isp-f3`，镜像只读。参考构建额外启用了 `--stall-trial`，会跳过两处卡死重启判断，**不代表死锁已解决**。默认构建保留保护，校验值不同。

## 验证记录与限制

- [主固件测试](../tests/test_isp_f3.py)：解压后的差异限定在 6 处 ARM 指令和 ISP 区域。无模块及两种历史 V37 模块共检查 108 组取景、拍照及视频配置、189 组非目标场景；另检查 120 组白平衡输入。
- [升级模拟](../tests/f3_update_drill.py)和[相机模拟](../tests/f3_camera_drill.py)：正常升级及回退可完成，但分别在第 2、30、58 次写入后模拟断电，三次均无法正常冷启动。**升级不是原子操作，模拟回退依赖仍可运行的 MAIN，不能作为安全刷机保证。**
- [V40 ARM 回归](../tests/test_lut_v38.py)：26 个外置 LUT、110 种有序切换、拍照后恢复、写卡繁忙及过期请求均通过。44 组取景与拍照对照中，主 Gamma、矩阵、亮度权重和曲线一致，暗部色彩处理 `C_SAT_C` 仍有差异。另有 74 项取景、峰值、测光、刷新及亮度工具测试通过。
- V41 在已匹配 ISP v1 的运行内存中调整降噪调用，保留原条件。24 组 ARM 对照中，只有低增益（内部值不超过 200）的取景通道 0 改用原厂降噪，外设写入只改变 `0x30210020` 的位 6。另测 9 次非零栈取景重启、半按期间到达的排队请求和松手恢复。此处核对的是初始化时的写入，不是以后所有时刻的开关状态。模拟器用延时替代了真实镜头对焦和测光。
- [回放索引](../src/mta/lut_history.c)：在模拟 SD 卡上分别拍摄两张使用不同外置 LUT 的照片，第二张省略界面全按事件。清空最近记录后倒序回放，原生 JPEG 读取和索引查询均匹配。另用合成亮线测试 `af`，实拍方法见[半按横纹复测](FEATURES.md#半按横纹复测)。
- **尚未确认**：偶发横纹和成片相对取景偏暗是否消失。模拟器不模拟传感器实拍及屏幕扫描。实拍请按[取景与 JPEG 对照](FEATURES.md#取景与-jpeg-对照)采集同一次快门的 `/lut` 与原图，用 [m1_compare_light.py](../tools/m1_compare_light.py) 离线分析。不要公开含设备信息的原始日志或带位置数据的照片。
