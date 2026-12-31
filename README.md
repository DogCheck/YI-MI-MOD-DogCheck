# YI-MI-MOD-DogCheck

小蚁 M1 的社区修改项目，基于 3.2-f3 和 3.2+ v149。我们改了拍摄界面、曝光预览、快门和峰值对焦，做了 Windows LUT 转换工具，并把 **@番茄君** 的色彩、降噪和自动白平衡方案从 3.1-cn 移植到了 3.2-f3。

**[我们做了什么](docs/PROJECT_HISTORY.md) · [拍摄与调色操作](docs/FEATURES.md) · [外置 LUT 格式](docs/LUT_FORMAT.md) · [历次成品发布](https://github.com/DogCheck/YI-MI-MOD-DogCheck/releases)**

## V60 R5 · M1PLUS 拍摄、回放与设置

**[操作、构建与验证记录](docs/V60_R5.md)** · [设置第一页](docs/v60/r5/settings-1.png) · [设置第二页](docs/v60/r5/settings-2.png)

- 设置共两页，沿用原菜单的上下拖动与回弹，只在右侧显示滑块。软件峰值、实时预览和半按对焦灯常亮在第二页。
- 取景页用灯泡切换辅助灯，选中参数变为橘黄色。右下角扳手可调数码变焦、相册样式和屏幕亮度。LUT 第二页在徕卡 M9 后加入原厂高反差黑白。
- 单张回放上滑可多选最多 10 张 JPEG 进行安卓互传。扩展功能新增 HDMI 分辨率选择。

**R5 是 SD 模块，不是主固件。** 已用 TNCS V59、V60 模拟启动，已有 TNCS V59 无需为这些功能重刷。真机传输、外屏和稳定性仍需验证。公开源码、测试和模拟截图，不含完整 BIN，见[第三方内容说明](LICENSES.md)。

## V60 TNCS 主固件：低 ISO 录像横纹排查

针对 V59 在 ISO 400 以下录制的视频中出现横纹的反馈，V60 让录像保留各视频规格的原厂降噪参数，避免拍照设置覆盖它们。保留 @番茄君 的 TNCS 色彩和白平衡，无需更换现有 TNCS 模块或重新转换 LUT。

**384 组录像配置离线测试通过，横纹是否消失仍待真机原片验证。** 本次提供[修改说明和复测方法](docs/TNCS_V60_MOVIE.md)、[固件源码](src/firmware/tncs_movie.S)和[模拟记录](docs/v60/movie_arm.json)，不含刷机镜像。

## V59 TNCS + V59 R2 模块（离线测试版）

本次发布修改源码、测试和模拟截图，不含可直接刷入的镜像或 SD 模块。参见 [第三方内容说明](LICENSES.md)。V42 是旧版 ISP，不能混用。

- [V59 主固件](docs/TNCS_V59.md)：保留 V58 自动对焦横纹修复，同步取景与拍照白平衡，修复模拟器可复现的一种照片页首次绘制卡死。尚不能确认所有实机卡死均已解决。
- [V59 R2 模块](docs/V59_R2.md)：新增半按辅助灯开关、六种画幅及自定义键盘，调整 HDMI 取景、无触点镜头 Auto ISO、储存卡长按确认和回放 LUT 名称。已有 TNCS V59 主固件无需因 R2 重刷。

## V58 AF：半按快门横纹修复

本次公开的是 **V58 主固件的修改源码、构建方法和离线验证记录**。V58 修正照片自动对焦时临时切换取景增益的方式，保留 V57 的 TNCS 色彩和白平衡。**配套模块仍为 V57**，没有单独的 V58 `M1PLUS.BIN`，原有 `M1LUT.BIN` 也不需要重做。

| 想了解 | 从这里开始 |
| --- | --- |
| 半按为什么会出现横纹，改了哪四处 | [V58 实现、实测与复现步骤](docs/TNCS_V58_AF.md) |
| 如何接入色彩管线，为什么出现成片偏紫、模块不加载 | [V57 色彩与白平衡](docs/TNCS_V57.md) · [早期 ISP v1 实验](docs/ISP_V1.md) |
| 哪些地址变了，哪些不能改 | [3.1-cn 到 3.2-f3 的 34 处地址对照](docs/TNCS_ADDRESSES.md) · [构建清单](docs/v58/manifest.json) |

> **实机反馈**：测试机在 AF-S / AF-C 半按时不再出现此前的横纹，取景流畅。仍有偶发整机卡死，原因未确认。这不是稳定版或刷机安全保证。下面的 V42 下载使用旧版 ISP，不能与 TNCS 混装。

## V42 历史完整包（ISP v1 实验版）

**[下载完整 ZIP](https://github.com/DogCheck/YI-MI-MOD-DogCheck/releases/download/v42-isp1/YI-M1-DogCheck-V42-ISP1-Full-2026-12-29.zip)** · [文件用途、安装前检查与校验值](docs/V42_ISP1_RELEASE.md) · [发布页](https://github.com/DogCheck/YI-MI-MOD-DogCheck/releases/tag/v42-isp1)

包含 V42 拍摄页模块、基于 **@番茄君** 方案移植的 ISP v1 完整主固件、Windows LUT 转换工具，以及中文安装和 LUT 导入教程。V42 改善顶栏触控和对齐，支持回放查看自定义 LUT 名称、多页 LUT、七色 HSL 和峰值对焦。

> **不要把整个 ZIP 解压到相机卡上。** 已装本项目 ISP v1 的相机只需备份并替换 `M1PLUS.BIN`，不用重刷。普通 3.2-f3 请保留 [V37](#v37-取景调色)。`firmware.bin` 是实验性主固件，升级中断可能导致无法开机。只想转换 LUT 的用户无需刷机。

ZIP 的 SHA-256：`F52F868C40D99B6C3DDC6A1A777CD206428E3B1A7F4F9EE6C468C93BC3029B6F`

## V47 原色 LUT 兼容版（实验版）

V47 修正了 V46 兼容版在取景已经启动、快门尚未归零等情况下可能连界面和菜单一起跳过的问题。沿用 V37 的 LUT、M9 和 HSL 实现，保留新版取景界面、回放索引和实时预览开关。[版本选择、构建和回退](docs/FEATURES.md#原色-lut)。不支持官方 3.2-cn。

以下是 V41 至 V47 的历史说明，不适用于 TNCS。V42 的适配条件和检查方法见[完整包说明](docs/V42_ISP1_RELEASE.md)。

**新 ISP 色彩管线与降噪方案作者：@番茄君。** 本项目将其 3.1-cn 方案移植到 3.2-f3 主固件，并在 SD 卡模块中适配胶片、外置 LUT 和七色 HSL。[方案出处、构建输入与验证记录](docs/ISP_V1.md)

| 相机当前的主固件 | 对应的 SD 卡模块 |
| --- | --- |
| 普通 3.2-f3，未安装 ISP v1 | V46 普通版或 V47 兼容版，使用原色管线 |
| 已安装本项目 3.2-f3 ISP v1 完整版 | V47 兼容版在内存中恢复原色和原降噪；继续用新管线则选 V45 |

**两种主固件的版本字符串相同。** 不确定版本时请保留现有模块。V45 不是普通 3.2-f3 的直接升级包，也不能靠替换 `M1PLUS.BIN` 安装新色彩管线。

V45 在「设置 → 基础设置 → 第 2 页」加入「实时预览」。每次开机默认开启，关闭后使用原机取景亮度目标。开启时会进一步校正 P、A、M 档的小幅亮度偏差，不改变拍照曝光。另在切换滤镜时增加快门和写卡状态检查，并保留本次开机最近一次疑似横纹记录。

V44 将实时曝光预览扩展到 M 档，P、A、M 档支持固定及自动 ISO，在普通取景测光仍工作时保留半按预览。只改取景目标，不改变拍照曝光。真机亮度一致性仍需实拍验证。

V42 扩大取景顶栏的触摸范围，轻微滑动仍选中按下的按钮，并居中对齐挡位字母和顶栏参数。

V41 按实际曝光记录回放用的滤镜名称，半按时暂缓取景调色，增加[半按横纹复测](docs/FEATURES.md#半按横纹复测)，并保留[取景与 JPEG 亮度对照](docs/FEATURES.md#取景与-jpeg-对照)。**偶发横纹及预览与成片的亮度差仍待实拍验证。** 模拟器只能检查参数与调用顺序，不能证明屏幕与 JPEG 看起来一致。

## 取景与胶片

- [取景界面](src/mta/lut_page.c)：点选参数后使用波轮调整，支持多页 LUT、七色分区调色、整体饱和度、滤镜强度、DATE 和 LIVE 控制。
- [快门与测光](src/mta/shutter.c)：从早期 1/8000 标签与波轮修复扩展到 1/12500 秒实验档位。控制值不等于实测曝光时间，也不是闪光高速同步，见[历史对照](docs/FEATURES.md#18000-快门与-ui-修复)。
- [软件峰值](src/mta/soft_peak.c)：手动对焦辅助，支持颜色和灵敏度调整。构图线和测光标记见 [photo_guides.c](src/mta/photo_guides.c)。
- [Windows LUT 工具](tools/m1lut_native/M1LutTool.cs)：拖入 `.cube` 或已有 `M1LUT.BIN`，生成或追加色表。更新前请另存备份。

详细操作和实现边界见 [新 UI、多页 LUT 与峰值对焦](docs/FEATURES.md)。第三方工具作者可参考 [M1LUT.BIN 格式说明](docs/LUT_FORMAT.md)。

## V37 取景调色

在 Auto、P、A、S、M 照片取景页，点击右侧调色盘打开中文 HSL 面板。标准、8 款内置胶片和徕卡 M9 无需外置 `M1LUT.BIN`。要切换胶片，收起面板后点左上角胶片名，再拨波轮。调色期间 DATE/LIVE 自动收起。每款胶片和外置 LUT 单独保留本次开机的参数，不改写色表。[调节范围和构建方式](docs/FEATURES.md#滤镜调色v37)。

V37 测试版通过了 71 项离线测试。另用 ARM 仿真检查了 10 种非外置模式的取景与拍照成像参数、原有胶片编号和重置行为。尚未确认真机触控、成片色彩与长期稳定性。

下表为历史 V37 构建的 `M1PLUS.BIN` 参考值，也是 [ISP v1 构建工具](tools/build_isp_f3.py) 认可的两个输入。两者均使用 `--fast-peaking`。默认版保留卡死重启保护；测试版只用于排查问题，不代表已修复卡死。当前源码不加 `--isp-f3` 可构建普通 3.2-f3 版，但生成文件不一定与历史版本逐字节相同。

| V37 构建 | SHA-256 |
| --- | --- |
| 默认版 | `1981F217099FCA9CB1D7CA154970FF31E0BB41A0FD0646A86E447E31F6FA8761` |
| 测试版（额外加 `--stall-trial`） | `0803E25A77C2F5120C8013DA2C6B72B5ABA7FBF6FA126D444B12FB89E2229DF1` |

安装前先备份 SD 卡上的 `M1PLUS.BIN` 和 `M1LUT.BIN`，只替换卡根目录的 `M1PLUS.BIN`。不要刷写 `firmware.bin`。正常重启后，可通过 `/lut` 确认 `hud` 为 `37`，`stall_trial` 为 `0`（默认版）或 `1`（测试版）。

## V33 测试说明

V33 保留 V32 的采样日志，只跳过 `stands, switch at ON` 对应的两条自动重启判断。它没有消除死锁的根因。若相机无响应，可能需要手动恢复。请勿在写卡时断电。

1. 在本地准备下方上游项目的副本、兼容的固件和自行生成的字体资源。按同名相对路径合并本仓库的源码。构建工具仍使用 `项目/work/yim1-m1-repro` 与 `项目/outputs` 的目录布局。
2. [V33 脚本](tools/build_v33_stall_trial.py) 需要已验证的 `outputs/lut_hud_v32/trial/M1PLUS.BIN` 和 Python Unicorn。运行 `python tools/build_v33_stall_trial.py`，输入不匹配会终止。普通构建并不自动生成该版本。
3. 核对输出 SHA-256：`0A66B20E767A06C3067B0DF5C70B6B3CC18E18B122418019CD99E2C1F0DB6BBB`。备份旧模块后，只替换 SD 卡根目录的 `M1PLUS.BIN`，正常重启。不要刷写 `firmware.bin`。回退时恢复原模块。
4. 连接相机热点后运行 `python tools/m1_crash_log.py` 采集日志。日志可能包含设备信息，请勿直接公开。

转换工具编译需要 `tools/build_m1lut_native.py` 指定的本地 `samples.npz` 和图标。源码树不随附原厂文件、字形、预计算样本、商业 LUT、完整模块、内嵌样本的 EXE 或实机日志。

## 参考与致谢

感谢 **@番茄君** 制作 ISP 色彩、降噪和自动白平衡方案，提供最终版《小蚁 M1（3.1-cn / IMX269）ISP 色彩与降噪方案可复现技术规范》和完整 Gamma 补充表。DogCheck 负责 3.2-f3 接入、增益单位适配、AF 修正及与 SD 模块的配合。[输入文件与来源](docs/TNCS_V58_AF.md#参考与输入)

感谢 [XiaoyiM1-reverse/yim1-m1-repro](https://github.com/XiaoyiM1-reverse/yim1-m1-repro) 的复现工作、增强模块、工具链、模拟器和 [3.1base 地址研究](https://github.com/XiaoyiM1-reverse/yim1-m1-repro/tree/3.1base)。原始固件修改资料作者为李叶（小红书 @奶狗酸奶）。本项目是独立的社区修改，不是官方发布。

上游 MIT 声明见 [LICENSE](LICENSE)。原作者和第三方材料另有许可说明，详见 [LICENSES.md](LICENSES.md)。
