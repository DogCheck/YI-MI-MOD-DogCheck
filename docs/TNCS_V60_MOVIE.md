# 小蚁 M1 3.2-f3 TNCS V60 主固件测试版

针对 V59 低 ISO 录像时横纹写入 MP4 的反馈。仅改 `firmware.bin`，不更新 `M1PLUS.BIN`、`M1LUT.BIN` 或 LUT 转换工具。**仅完成离线验证，横纹是否消失须由真机录像确认。**

## 文件与风险

完整 `firmware.bin` 包含 MAIN、ND1、IPL 和 PTBL，11,704,832 字节。SHA-256：`bda053dfd1ea6b428f4598c5441ae44543cc0aaf8a1a1b181ec403d546a88ac6`。

升级前先备份素材。不要用有文件系统报错、读写异常的卡。未确认独立恢复途径前不建议刷机。升级需要可靠的卡和充足电量，过程中不要断电、拔卡或取出电池。写入失败时保持供电并记录报错，不要在同一次开机内再次升级，重复写入可能损坏启动区。模拟断电后 MAIN 无法启动；正常回退依赖能正常启动的机身。

## 修改依据

V59 的两条录像配置路径都进入 `kind=3`。原厂已经按视频规格提供完整的 36 项降噪参数，但 TNCS 又按拍照上下文 `+0x70` 的增益改写了部分字段。该内部值不能直接当成机身所选 ISO。模拟时观察到：

| 内部增益 | V59 的覆盖行为 |
| --- | --- |
| ≤ 200 | 停用降噪，`0x30210020` 的位 6 被清除 |
| 201 至 400 | 第 9、10 项清零，另改写索引 28 至 33（索引从 0 开始） |
| 401 至 3199 | 第 9、10 项清零 |
| ≥ 3200 | 保留原厂降噪参数 |

V60 在 `0x3D6CB8` 识别录像配置，仅对 `kind=3` 保留原厂视频降噪，复用原写入函数。不强制最低 ISO、不提高视频曝光、不增加常驻任务。对照 V59，解包后只改动一条调用和 `0x927938` 起 12 字节。保留 @番茄君 的 TNCS 色彩、V58 照片自动对焦修复、V59 白平衡同步和屏幕初始化修复。

## 构建与验证

构建前按 [V58 的输入与环境说明](TNCS_V58_AF.md)准备 3.2-f3 底包和参考文件，并准备 [V59 的白平衡规格](TNCS_V59.md)。使用新的输出目录，示例在合并源码后的上游工程根目录执行：

```powershell
python tools/build_tncs.py --upstream . --out out/v60 --refs input/refs --spec input/Xiaoyi_M1_ISP_Color_NR_Repro_Spec.md.pdf --header "input/M1 31cn Isp Color Nr.c" --f3 --af --ui-sync --awb-spec input/Xiaoyi_M1_3Layer_AWB_Repro_Spec.md.pdf --movie
python tests/test_tncs_movie.py --upstream . --out out/v60 --prior input/v59/firmware.bin --module input/M1PLUS.BIN
```

不带模块验证时去掉 `--module input/M1PLUS.BIN`。离线记录：[录像](v60/movie_arm.json) · [自动对焦](v60/af_arm.json) · [升级和回退](v60/regression.json)。录像报告中的 disabled、weakened 和 unchanged 统计的是 V59 的覆盖行为，并非 V60 的失败数。

- 对照组只在模拟内存中将 V59 的降噪调用还原为 3.2-f3 原指令，不替换其他色彩处理。
- 两条 AcqMov 录像启动分支、六组视频参数、16 组增益配对，无模块和加载现有 V60 模块各 192 例。检查了降噪块、最终使能位、寄存器写入顺序、返回值和色彩参数。模拟器不产生传感器或 MP4 图像。
- V59 与 V60 间模拟菜单、开机双向升级，每条正常路径均完成 59 次写入、回读和冷启动。另测 FAT32、exFAT 模拟卡启动和 24 组 JPEG+DNG 拍摄。
- 真机优先在日光下固定机位、快门、光圈、白平衡和视频规格，保持画面不过曝，按机身可选档位分别录 ISO 100、200、320、400、800。用电脑检查原始 MP4，尤其是平整墙面和暗部。再用出现问题时的光源复测。若仍有横纹，请保留原片，记录帧率、快门、ISO、格调、光源和是否使用模块。
