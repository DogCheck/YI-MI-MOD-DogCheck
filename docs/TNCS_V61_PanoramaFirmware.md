# 小蚁 M1 3.2-f3 TNCS V61 | 全景主固件实验版

**全景修复不依赖更换 M1PLUS。** 仓库发布修改源码和离线报告，不含原厂镜像。以下刷写说明适用于自行构建且校验一致的完整镜像。已经安装相同 SHA-256 全景版的机身无需重刷。

基于 V61 VideoRC，保留 @番茄君 的 TNCS 色彩、连拍白平衡、取景与测光优化、C 档镜头限制解除及原有照片比例。不新增录像模式。高码率配置的目标为 4K30 100 Mbps、1080p60 60 Mbps、1080p30 和 1080p24 各 30 Mbps；这不是实拍平均码率的承诺。

## 先看风险

目前仅做了离线测试。**没有独立恢复手段时不建议刷写。** 分别从 3.2-f3、V61 VideoRC 开始，在第 2、30、58 次写入后模拟断电，6 次都导致主程序无法启动。正常回退要求相机仍能启动，不能用于断电救砖。

- 仅供已确认兼容 3.2-f3 的小蚁 M1 测试。先备份照片、视频和设置，保存原有可启动版本，检查电池满电、卡读写正常，并核对卡上的文件哈希。
- 完整镜像含 MAIN、ND1、IPL、PTBL。只有具备独立恢复条件时才考虑把单独的 `firmware.bin` 放入卡根目录，通过机身升级入口操作。不要把 ZIP、说明或报告作为升级文件，也不要同时替换模块。
- 升级中禁止断电、拔卡或取电池。若写入报错，保持供电并记录错误，**不要在同一次开机内重试或拔电池**，否则可能损坏启动区。

## 修改范围

模拟中，旧全景文件的主图为 7440 × 1280，快速回放却会选中 1440 × 1080 的 4:3 副图。主图显示区域与副图比例不一致。本版仅对全景保存调用链使用原机的单图 MPF 路径，保留主 JPEG 和 160 × 120 的 EXIF 缩略图，不再附加这张副图。旧文件在 v149 快速回放时，若尺寸过大或副图比例不符则改读主图，首次打开可能稍慢。

不改写已拍 JPG，不更改全景拼接算法。如果在电脑上打开 JPEG 主图本身也有乱码，本修复不能恢复已经损坏的像素。需要对照原始文件继续排查。

## 建议核对

先在电脑上按 100% 检查有问题的全景原图。测试时保留原模块，分别检查同一张旧片、新拍的横向和竖向全景以及普通照片，比较首次回放、左右翻页、信息页、放大和电脑查看的结果。记录扫拍方向及异常出现在哪一步，保留未转码的 JPG。

## 本地构建和复测

沿用 [V60 构建环境](TNCS_V60_MOVIE.md) 和个人提供的参考文件，在合并本项目源码的上游工程根目录执行。先生成 VideoRC 对照镜像，再生成全景版。

~~~powershell
$options = @('--upstream', '.', '--refs', 'input/refs', '--spec', 'input/Xiaoyi_M1_ISP_Color_NR_Repro_Spec.md.pdf', '--header', 'input/M1 31cn Isp Color Nr.c', '--awb-spec', 'input/Xiaoyi_M1_3Layer_AWB_Repro_Spec.md.pdf', '--f3', '--af', '--ui-sync', '--movie', '--v61', '--fhd', '--burst-awb', '--fast-meter', '--c-any-lens', '--uhd100', '--video-rc')
python tools/build_tncs.py @options --out out/v61-rc
python tools/build_tncs.py @options --panorama --out out/v61-pano
python tests/test_tncs_panorama.py --upstream . --out out/v61-pano --prior out/v61-rc/M1-TNCS-32f3.V61-VideoRC.OFFLINE.bin
Get-FileHash out/v61-pano/M1-TNCS-32f3.V61-Panorama.OFFLINE.bin -Algorithm SHA256
~~~

默认跑 16 组无模块场景。追加 `--module input/M1PLUS.BIN` 可用 V60 R5 测试 2 组兼容场景和旧片快速回放。测试输出写入构建目录，仓库中的参考结果在 [v61/reports](v61/reports/)。

## 离线验证

- `reports/manifest.json`：与 VideoRC 对照，解包后仅改变两个调用点 `0xfa1b4`、`0x2832e4` 和新增的 208 字节 ARM 代码。构建选项是在 `--video-rc` 后加 `--panorama`。交付时只把构建镜像改名为 `firmware.bin`。
- `reports/panorama.json`：不加载模块时，FAT32 和 exFAT 各测两档尺寸、四个方向，共 16 组；另有 2 组原模块兼容测试。检查主图数据和缩略图与对照版一致、首次回放、翻页、信息页和 200% 放大。另测 14 种回放样本、6 项调用链保护和 4 种旧双图尺寸。模拟器执行封装和选图逻辑，不模拟光学成像、实际拼接或硬件 JPEG 像素。
- `reports/regression.json`：52 项白平衡、138 项对照、192 项 ISP 检查和两种卡格式的模拟拍照。3.2-f3 及 V61 VideoRC 双向升级和回退共 8 条正常路径，均完成 59 次写入和完整回读；另有上述断电失败记录。
- `reports/burst.json`、`c_lens.json`、`meter.json`、`monitor_ui.json`：连拍白平衡、C 档镜头状态、测光及开机与重绘回归。模拟通过不等于排除了真机卡死或横纹。
- `reports/video_rc.json`、`fhd.json`、`profiles.json`：5 组各 5 个编码器配置，每个配置 32 次帧请求，另有 80 项边界检查，以及容量估算和合成音视频的 MP4 封装回读。报告中出现的模块哈希标识兼容测试环境，不是安装依赖。

`firmware.bin`：11,704,832 字节，SHA-256：`2424ad25536583a2ec1b5497502ce6a38b47acc53fa4c9da64618358acb3bf16`。
