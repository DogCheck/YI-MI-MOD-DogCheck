# YI-MI-MOD-DogCheck

小蚁 M1 的社区修改源码，面向 3.2-f3 和 3.2+ v149 增强模块。这里提供 DogCheck 的增量源码和测试，不是独立固件包。

## 取景与胶片

- [取景界面](src/mta/lut_page.c)：点选参数后使用波轮调整，支持多页 LUT、胶片强度、DATE 和 LIVE 控制。
- [1/8000 快门](src/mta/shutter.c)：扩展手动快门档位，并修复取景 UI 和自动曝光无法显示或到达高速档的问题。
- [软件峰值](src/mta/soft_peak.c)：手动对焦辅助，支持颜色和灵敏度调整。构图线和测光标记见 [photo_guides.c](src/mta/photo_guides.c)。
- [Windows LUT 工具](tools/m1lut_native/M1LutTool.cs)：拖入 `.cube` 或已有 `M1LUT.BIN`，生成或追加色表。更新前请另存备份。

详细操作和实现边界见 [新 UI、多页 LUT 与峰值对焦](docs/FEATURES.md)。第三方工具作者可参考 [M1LUT.BIN 格式说明](docs/LUT_FORMAT.md)。

## V33 测试说明

V33 保留 V32 的采样日志，只跳过 `stands, switch at ON` 对应的两条自动重启判断。它没有消除死锁的根因。若相机无响应，可能需要手动恢复。请勿在写卡时断电。

1. 在本地准备下方上游项目的副本、兼容的固件和自行生成的字体资源。按同名相对路径合并本仓库的源码。构建工具仍使用 `项目/work/yim1-m1-repro` 与 `项目/outputs` 的目录布局。
2. [V33 脚本](tools/build_v33_stall_trial.py) 需要已验证的 `outputs/lut_hud_v32/trial/M1PLUS.BIN` 和 Python Unicorn。运行 `python tools/build_v33_stall_trial.py`，输入不匹配会终止。普通构建并不自动生成该版本。
3. 核对输出 SHA-256：`0A66B20E767A06C3067B0DF5C70B6B3CC18E18B122418019CD99E2C1F0DB6BBB`。备份旧模块后，只替换 SD 卡根目录的 `M1PLUS.BIN`，正常重启。不要刷写 `firmware.bin`。回退时恢复原模块。
4. 连接相机热点后运行 `python tools/m1_crash_log.py` 采集日志。日志可能包含设备信息，请勿直接公开。

转换工具编译需要 `tools/build_m1lut_native.py` 指定的本地 `samples.npz` 和图标。此仓库不随附原厂文件、字形、预计算样本、商业 LUT、完整模块、内嵌样本的 EXE 或实机日志。

## 参考与致谢

感谢 [XiaoyiM1-reverse/yim1-m1-repro](https://github.com/XiaoyiM1-reverse/yim1-m1-repro) 的复现工作、增强模块、工具链和技术文档。原始固件修改资料作者为李叶（小红书 @奶狗酸奶）。本项目是独立的社区修改，不是官方发布。

上游 MIT 声明见 [LICENSE](LICENSE)。原作者和第三方材料另有许可说明，详见 [LICENSES.md](LICENSES.md)。
