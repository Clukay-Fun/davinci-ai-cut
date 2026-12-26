# Resolve 证据索引

[实测报告](../resolve-technical-report.md) · [完整矩阵](../resolve-capability-matrix.csv) · [B 版人工验收](../../acceptance.md) · [本地原件](../evidence/local-only.md)

按矩阵编号查看真实脚本、控制台输出和导出测量。**归档脚本仅供审查，部分会保存工程、替换节点图或开始渲染。** 路径和字幕脱敏规则见[归档说明](../../README.md)。每个等级只适用于该行验证范围，B 级需要预先打开目标工程并触发脚本，C 级仍需人工补充，E 级表示当前环境不支持，U 级表示证据不足。

优先对照 [onepass.lua](onepass.lua) 与[单次执行结果](calls.md#single-read-log)，再比较 [A 重开前](calls.md#beforeclose-log)、[A 重开后](calls.md#after-reopen-log)、[修订代码](revise.lua)、[B 保存时](calls.md#b-state-log)和[B 另名导入后](calls.md#package-read-log)。同步关开自身工程发生过一次[崩溃](calls.md#reopen-failure-txt)，危险序列未收录为可执行脚本。

| 编号 | 能力 | 等级 | 归档证据 |
| --- | --- | --- | --- |
| 01 | 外部 Python 直连 | E | [external.py](methods.md#external-py) · [external.log](calls.md#external-log) · [python314.log](calls.md#python314-log) |
| 02 | 外部 Lua 直连 | E | [external-lua.lua](external-lua.lua) · [external-lua.log](calls.md#external-lua-log) |
| 03 | Fusion Console 内部 Lua | B | [connect.log](calls.md#connect-log) · [call.sh](methods.md#call-sh) |
| 04 | Workspace Lua 启动及标记 | B | [scripts-menu.log](calls.md#scripts-menu-log) · [menu-test.lua](menu-test.lua) · [markers.lua](markers.lua) · [oncolor.lua](oncolor.lua) · [markers.log](calls.md#markers-log) · [oncolor.log](calls.md#oncolor-log) |
| 05 | Workspace 内部 Python | U | [menu-python.py](methods.md#menu-python-py) · [scripts-menu.log](calls.md#scripts-menu-log) |
| 06 | AppleScript 编辑控制 | U | [applescript-version.log](calls.md#applescript-version-log) |
| 07 | macOS 辅助功能操作 | C | [probe-ui.swift](methods.md#probe-ui-swift) · [keys.swift](methods.md#keys-swift) · [call.sh](methods.md#call-sh) · [node-action.log](calls.md#node-action-log) |
| 08 | 一次菜单构建并出片 | B | [onepass.lua](onepass.lua) · [single-read.log](calls.md#single-read-log) · [single-status.log](calls.md#single-status-log) |
| 09 | 自动从 XML 路径找源 | U | [import.lua](import.lua) · [import.log](calls.md#import-log) |
| 10 | ① 预入池 FCPXML 导入 | B | [conform.lua](conform.lua) · [conform.log](calls.md#conform-log) · [check.log](calls.md#check-log) · [single-read.log](calls.md#single-read-log) |
| 11 | ② 创建和连接中文 Text+ | B | [textdemo.lua](textdemo.lua) · [textbuild.log](calls.md#textbuild-log) · [b-state.log](calls.md#b-state-log) · [check.lua](check.lua) |
| 12 | 字体字号填色、描边与阴影 | B | [textdemo.lua](textdemo.lua) · [beforeclose.log](calls.md#beforeclose-log) · [package-read.log](calls.md#package-read-log) |
| 13 | ③ 分层字符着色与关键词字号 | B | [revise.lua](revise.lua) · [revise.log](calls.md#revise-log) |
| 14 | 单节点 CLS 任意选字 | U | [formattest.lua](formattest.lua) · [formattest.log](calls.md#formattest-log) |
| 15 | ④ 逐字显现与变色 | B | [textbuild.log](calls.md#textbuild-log) · [after-reopen.log](calls.md#after-reopen-log) |
| 16 | 弹入、缓动与动态底板渐隐 | B | [textdemo.lua](textdemo.lua) · [textbuild.log](calls.md#textbuild-log) · [b-state.log](calls.md#b-state-log) |
| 17 | 文字自身连续渐变色或透明渐入 | U | [textdemo.lua](textdemo.lua) · [textbuild.log](calls.md#textbuild-log) |
| 18 | 时间与导出一致性 | B | [check.log](calls.md#check-log) · [fusion-notes.md](../evidence/fusion-notes.md) · [verification.md](../evidence/av/verification.md) · [captions.log](calls.md#captions-log) · [captions.py](../evidence/av/methods.md#captions-py) |
| 19 | Fusion .setting 参数载入 | B | [formattest.log](calls.md#formattest-log) |
| 20 | Fusion .comp 往返及复用 | B | [comp-empty.log](calls.md#comp-empty-log) · [formattest.log](calls.md#formattest-log) · [single-read.log](calls.md#single-read-log) · [onepass.lua](onepass.lua) |
| 21 | ⑤ 画面位置和裁切 | B | [grade.log](calls.md#grade-log) · [package-read.log](calls.md#package-read-log) · [grade.lua](grade.lua) |
| 22 | 动态推近及复位 | B | [motion.log](calls.md#motion-log) · [b-state.log](calls.md#b-state-log) · [verification.md](../evidence/av/verification.md) · [motion.lua](motion.lua) |
| 23 | ⑥ 插图进出 | B | [layers.log](calls.md#layers-log) · [refine.log](calls.md#refine-log) · [b-state.log](calls.md#b-state-log) · [layers.lua](layers.lua) · [picture.lua](picture.lua) · [refine.lua](refine.lua) |
| 24 | 原生转场 | B | [picture.log](calls.md#picture-log) · [b-state.log](calls.md#b-state-log) · [single-read.log](calls.md#single-read-log) · [picture.lua](picture.lua) |
| 25 | ⑦ 原生调色节点改名、读写、开关 | B | [grade.log](calls.md#grade-log) · [extras.log](calls.md#extras-log) · [refine.log](calls.md#refine-log) · [revise.log](calls.md#revise-log) · [package-read.log](calls.md#package-read-log) · [grade.lua](grade.lua) · [revise.lua](revise.lua) |
| 26 | 曝光、通道平衡和明暗对比近似 | B | [revise.lua](revise.lua) · [b-state.log](calls.md#b-state-log) · [verification.md](../evidence/av/verification.md) |
| 27 | 原生色轮、温度、对比度和曲线直接赋值 | U | [local-api.txt](calls.md#local-api-txt) · [wheelread.log](calls.md#wheelread-log) · [probe.lua](probe.lua) |
| 28 | 新建圆形窗口串行节点 | C | [probe.lua](probe.lua) · [probe.log](calls.md#probe-log) · [node-action.log](calls.md#node-action-log) · [node-before.log](calls.md#node-before-log) · [node-after.log](calls.md#node-after-log) · [window.log](calls.md#window-log) · [window.lua](window.lua) |
| 29 | 原生 DRX 导出、应用再改 | B | [still.log](calls.md#still-log) · [gradeexport.log](calls.md#gradeexport-log) · [extras.log](calls.md#extras-log) · [refine.log](calls.md#refine-log) · [lut.log](calls.md#lut-log) · [single-read.log](calls.md#single-read-log) · [gradeexport.lua](gradeexport.lua) · [lut.lua](lut.lua) |
| 30 | PowerGrade 自动复用 | U | [comp-empty.log](calls.md#comp-empty-log) · [audio-automation.log](calls.md#audio-automation-log) · [audio-automation.lua](audio-automation.lua) |
| 31 | 生成及应用 LUT | C | [make-inputs.py](methods.md#make-inputs-py) · [still.log](calls.md#still-log) · [lut.log](calls.md#lut-log) · [motion.log](calls.md#motion-log) · [lut.lua](lut.lua) |
| 32 | LUT 连续强度 | U | [lut.lua](lut.lua) · [lut.log](calls.md#lut-log) |
| 33 | 圆形窗口局部提亮 | B | [window.log](calls.md#window-log) · [b-state.log](calls.md#b-state-log) · [window.lua](window.lua) |
| 34 | 传统窗口跟踪 | C | [track-forward.log](calls.md#track-forward-log) · [trackread.log](calls.md#trackread-log) · [track-stop.txt](calls.md#track-stop-txt) · [trackread.lua](trackread.lua) |
| 35 | 自然人像美化与肤色优化 | U | [track-stop.txt](calls.md#track-stop-txt) · [window.log](calls.md#window-log) |
| 36 | Beauty、Face Refinement 与 IntelliTrack | E | [official-sources.md](../evidence/official-sources.md) |
| 37 | ⑧ 第二音轨、增益与混合 | B | [layers.log](calls.md#layers-log) · [revise.log](calls.md#revise-log) · [package-read.log](calls.md#package-read-log) · [audio.log](calls.md#audio-log) · [layers.lua](layers.lua) · [audio.py](../evidence/av/methods.md#audio-py) |
| 38 | ⑧ 实际配乐与听感 | U | [final-check.log](calls.md#final-check-log) · [verification.md](../evidence/av/verification.md) · [probes.json](../evidence/av/probes.json) |
| 39 | 音频交叉淡变 | B | [audio-automation.lua](audio-automation.lua) · [audio-automation.log](calls.md#audio-automation-log) |
| 40 | Fairlight 音量包络、自动闪避 | U | [comp-empty.lua](comp-empty.lua) · [comp-empty.log](calls.md#comp-empty-log) · [fairlight-menu.txt](calls.md#fairlight-menu-txt) |
| 41 | Fairlight EQ 和 Dialogue Processor | B | [extras.lua](extras.lua) · [extras.log](calls.md#extras-log) · [package-read.log](calls.md#package-read-log) |
| 42 | Voice Isolation | E | [extras.lua](extras.lua) · [extras.log](calls.md#extras-log) · [official-sources.md](../evidence/official-sources.md) |
| 43 | ⑨ 本地预览渲染 | B | [V2_B.lua](V2_B.lua) · [renders.log](calls.md#renders-log) · [single-status.log](calls.md#single-status-log) · [probes.json](../evidence/av/probes.json) · [single-status.lua](single-status.lua) |
| 44 | ⑩ 保存与导出 .drp | B | [motion.log](calls.md#motion-log) · [snapshot.log](calls.md#snapshot-log) · [handoff.log](calls.md#handoff-log) · [final-check.log](calls.md#final-check-log) · [snapshot.lua](snapshot.lua) · [handoff.lua](handoff.lua) |
| 45 | ⑩ 重开和工程重导 | C | [beforeclose.log](calls.md#beforeclose-log) · [after-reopen.log](calls.md#after-reopen-log) · [handoff.log](calls.md#handoff-log) · [package-read.log](calls.md#package-read-log) · [package-ssim.txt](package-ssim.txt) · [read.lua](read.lua) · [handoff.lua](handoff.lua) |
| 46 | 内部脚本同步关开自身工程 | U | [reopen-failure.txt](calls.md#reopen-failure-txt) |
| 47 | ⑪ 重开后改字幕、节点和效果 | B | [revise.lua](revise.lua) · [revise.log](calls.md#revise-log) · [snapshot.log](calls.md#snapshot-log) · [package-read.log](calls.md#package-read-log) · [verification.md](../evidence/av/verification.md) |
| 48 | 全链无桌面无人值守 | U | [external.log](calls.md#external-log) · [external-lua.log](calls.md#external-lua-log) · [single-status.log](calls.md#single-status-log) · [onepass.lua](onepass.lua) · [single-read.log](calls.md#single-read-log) |
