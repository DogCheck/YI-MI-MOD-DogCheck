# YI-MI-MOD-DogCheck

小蚁 M1 的社区修改项目，面向 3.2-f3 和 3.2+ v149 增强模块。代码仓库提供增量源码、构建工具和离线测试，打包好的文件在 [Releases](https://github.com/DogCheck/YI-MI-MOD-DogCheck/releases)。

## V42 完整包（实验版）

**[下载完整 ZIP](https://github.com/DogCheck/YI-MI-MOD-DogCheck/releases/download/v42-isp1/YI-M1-DogCheck-V42-ISP1-Full-2026-12-29.zip)** · [文件用途、安装前检查与校验值](docs/V42_ISP1_RELEASE.md) · [发布页](https://github.com/DogCheck/YI-MI-MOD-DogCheck/releases/tag/v42-isp1)

包含 V42 拍摄页模块、基于 **@番茄君** 方案移植的 ISP v1 完整主固件、Windows LUT 转换工具，以及中文安装和 LUT 导入教程。V42 改善顶栏触控和对齐，支持回放查看自定义 LUT 名称、多页 LUT、七色 HSL 和峰值对焦。

> **不要把整个 ZIP 解压到相机卡上。** 已装本项目 ISP v1 的相机只需备份并替换 `M1PLUS.BIN`，不用重刷。普通 3.2-f3 请保留 [V37](#v37-取景调色)。`firmware.bin` 是实验性主固件，升级中断可能导致无法开机。只想转换 LUT 的用户无需刷机。

ZIP 的 SHA-256：`F52F868C40D99B6C3DDC6A1A777CD206428E3B1A7F4F9EE6C468C93BC3029B6F`

## V40 与 ISP v1（实验版）

以下是 V40 的历史说明，V42 的适配条件和检查方法见[完整包说明](docs/V42_ISP1_RELEASE.md)。

**新 ISP 色彩管线与降噪方案作者：@番茄君。** 本项目将其 3.1-cn 方案移植到 3.2-f3 主固件，并在 SD 卡模块中适配胶片、外置 LUT 和七色 HSL。[方案出处、构建输入与验证记录](docs/ISP_V1.md)

| 相机当前的主固件 | 对应的 SD 卡模块 |
| --- | --- |
| 普通 3.2-f3，未安装 ISP v1 | [V37](#v37-取景调色)，无需更换主固件 |
| 已安装本项目 3.2-f3 ISP v1 完整版 | [V40 测试模块](docs/FEATURES.md#v40-专用测试模块)，原有 `M1LUT.BIN` 和转换工具可继续使用 |

**两种主固件的版本字符串相同。** 不确定版本时请保留现有模块。V40 不是普通 3.2-f3 的直接升级包，也不能靠替换 `M1PLUS.BIN` 安装新色彩管线。

V40 调整了切换胶片时的颜色参数写入顺序，并增加[取景与 JPEG 亮度对照](docs/FEATURES.md#取景与-jpeg-对照)。**偶发横纹及成片偏暗仍待实拍验证。** 模拟器只能检查参数与调用顺序，不能证明屏幕与 JPEG 看起来一致。

## 取景与胶片

- [取景界面](src/mta/lut_page.c)：点选参数后使用波轮调整，支持多页 LUT、七色分区调色、整体饱和度、滤镜强度、DATE 和 LIVE 控制。
- [1/8000 快门](src/mta/shutter.c)：扩展手动快门档位，并修复取景 UI 和自动曝光无法显示或到达高速档的问题。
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

感谢 **@番茄君** 制作新 ISP 色彩管线并提供《小蚁 M1（3.1-cn / IMX269）ISP 色彩与降噪方案可复现技术规范》。色彩矩阵、CEQ24、主 Gamma、暗部色彩与 2D 降噪方案均来自该规范。

感谢 [XiaoyiM1-reverse/yim1-m1-repro](https://github.com/XiaoyiM1-reverse/yim1-m1-repro) 的复现工作、增强模块、工具链和技术文档。原始固件修改资料作者为李叶（小红书 @奶狗酸奶）。本项目是独立的社区修改，不是官方发布。

上游 MIT 声明见 [LICENSE](LICENSE)。原作者和第三方材料另有许可说明，详见 [LICENSES.md](LICENSES.md)。
