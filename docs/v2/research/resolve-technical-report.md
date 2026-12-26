# Resolve Free 21.2.2 原生精剪实验

> **审查入口**　[最新人工复验](../acceptance.md) · [逐项代码与接口回读](resolve/README.md) · [仅本地原件](evidence/local-only.md)。以下步骤记录当时的试验过程。脚本包含对试验工程的写入操作，归档副本仅供阅读。

**结论**　建议把下一步限定在“打开独立工程后，一次触发原生脚本”。字幕、基础调色、画面变换、图卡、双轨增益和本地渲染均有实物。完整链路还要分步开关工程。外部脚本直连失败，跟踪提前停止。未验证无人值守、任意字符选区、人物美化和音乐听感。

[48 项分级与逐项证据](resolve-capability-matrix.csv)　·　原生工程 B（仅本地 `V2_B.drp`）　·　预览 B（仅本地 `V2_B.mp4`）　·　只读复查（仅本地 `verify-research.py`）　·　[架构草案](V2-architecture-proposal.md)

## 1　判定口径

本机为 Apple M2、macOS 27.2.1，Free 应用版本 21.2.2。[Lua 读回](resolve/calls.md#connect-log) 为 DaVinci Resolve 21.2.2.9。详见[厂商资料及本机文档定位](evidence/official-sources.md)和[接口签名及文件指纹](resolve/calls.md#local-api-txt)。官方 [21.1 桌面对照表](https://documents.blackmagicdesign.com/SupportNotes/DaVinci_Resolve_Studio_21_Features.pdf#page=4) 标明 Scripting API 受 Studio 限制。此表与安装版本有差异，所以报告把官方版别、内部可调用对象、外部直连、GUI 代触发、实际成像和保存重开分开列示。

矩阵的路线 A 至 D 与结果等级独立。A 级指全自动且原生可编辑并实证通过。B 级要求先有正确的前台工程，启动一次后由脚本完成所列操作。实测用辅助功能代点菜单或代输入 Console，按不用该权限时的触发要求评级。C 级指还需人工补充。D 级为仅能外部渲染降级，E 级为当前环境不支持，U 为缺证。**B 26 项、C 5 项、E 4 项、U 13 项**，未将任何操作评为全自动 A 或只能烘焙的 D。每行只证明该行列出的操作，有的仅到对象创建和回读，持久性另列。不能相加为产品通过率。

| 路线 | 实测调用、回读 | 启动条件、重复性和工程影响 |
|---|---|---|
| A 内部脚本 | 工作区 → 控制台 → Lua。`resolve`、`fusion` 为 userdata，`bmd` 为 table，`io/dofile/debug` 为 nil。另从工作区 → 脚本启动 Lua，时间线第 101 帧标记可读并已清除。[菜单](resolve/calls.md#scripts-menu-log) · [标记](resolve/calls.md#oncolor-log) | Console 多次运行。临时 Utility 文件启动后识别，未证明热加载。Python 文件未在同一菜单获得执行证据。内部脚本生成原生对象，可以保存。 |
| B 原生文件 | FCPXML + 媒体池、.setting、.comp、DRX 和 DRP 均有实际导入。LUT 需要登记。见下文及[单次执行脚本](resolve/onepass.lua)。 | 需要已核对的输入和一次启动。工程原生，模板可拆改。DRX 替换图，DRP 不含原片。不同工程与单次重建都做了回读，未作长期稳定性测试。 |
| C macOS GUI | [Swift AX](resolve/methods.md#probe-ui-swift) 查前台 Resolve、中文菜单、窗口和控件。AXPress 触发菜单。Console 先设值并完整回读，才由 [keys.swift](resolve/methods.md#keys-swift) 送回车。[AppleScript](resolve/calls.md#applescript-version-log) 只取到版本。 | 本机已有辅助功能和截图条件。焦点、窗口最小化、中文菜单、布局与页面选中状态都能影响结果。出现不可读或焦点错误时需停，人工回到目标页。AX 仅作桥接，外部程序未拿到原生对象句柄。 |
| D 外部接口及 Studio | [Python 3.12 两次](resolve/calls.md#external-log) 及 [3.14](resolve/calls.md#python314-log) 的 `scriptapp("Resolve")` 返回 None。[随附 fuscript](resolve/calls.md#external-lua-log) 调 `bmd.scriptapp` 返回 nil。 | 未开启服务、降低安全偏好、购买或试用 Studio。升级后也需重验接口，不能推断色轮、任意字符选区或跟踪都会开放。 |

实际 GUI 由主流程串行操作。独立检查仅处理本地文件。没有运行不受信任的第三方脚本。控制台与工作区的脚本环境不同，不假定任意文件读写权限。

## 2　输入、时间验证与 FCPXML

[生成实验输入的脚本](resolve/methods.md#make-inputs-py) 先核对[三个原始 SHA-256](resolve/calls.md#originals-txt)。采用与 20261216 原片逐字节一致的研究副本。只截短 FCPXML 的副本，保留前两段和第三段前 311 帧，取原验收字幕前五条，不重做 ASR、口播删减或时间线对齐。完整原版作为 `Baseline`，本轮只验 `V2_324`。测试设置为 1080×1920、30/1、双声道 48 kHz、起点 0，区间右端不含。

[第一次尝试](resolve/calls.md#import-log) 在空工程直接令 `importSourceClips=true`，两版返回 nil。没有足够证据归咎于中文路径。改用 [conform.lua](resolve/conform.lua) 先 `ImportMedia` 到隔离的根媒体池，再执行 `ImportTimelineFromFile`，关闭自动找源，限定 `sourceClipsFolders` 并保持项目设置。原工程文件不改。[实际导入](resolve/calls.md#conform-log) 原版终点 1263，短版 324。未以短版结果证明整片尾部无误差。使用同名媒体前必须先核验内容，不能只比文件名。

| 剪后帧 | 原片帧 | 回读 |
|---|---|---|
| [0,1) | [0,1) | V1 与 A1 长度 1 帧 |
| [1,13) | [88,100) | 两轨同长 12 帧 |
| [13,324) | [284,595) | 两轨同长 311 帧 |

[轨道与合成读数](resolve/calls.md#check-log) 显示第三段 GlobalStart = −284，实际 RenderStart = 0、RenderEnd = 310。已有原片帧先按 `剪后帧 = 原片帧 − 284 + 13` 映射。已有 SRT 直接取最近的剪后帧。两者进入合成时只减 13 一次。不要再套 GlobalStart。首句首帧是时间线 18、合成 5。见 [token 依据](evidence/fusion-notes.md)。

## 3　Text+ 与 Fusion

[字幕节点生成逻辑](resolve/textdemo.lua) 的数据表分别描述文本、字号、字体、布局、配色、token 起点与时段。脚本新建图，连接 MediaIn → Emphasis → 底板合成 → 各文字合成 → MediaOut。通过 `AddTool`、`SetAttrs`、`BezierSpline`、`SetKeyFrames` 写入，通过 `FindTool`、`GetInput` 和 `GetKeyFrames` 回读。[首轮节点记录](resolve/calls.md#textbuild-log) · Fusion 页面（仅本地 `fusion-B.png`） · Text+ 页面（仅本地 `textplus-B.png`） · 可重新导入的 B 合成（仅本地 `V2_B.comp`）

- 共 8 个 TextPlus。Source Han Serif SC Bold，正文 0.071，描边和阴影两个着色开关读到 1。中文单行、双行均有样例。未对描边或阴影分别做开关差分，未证明任意字体、行长与平台安全框均适用。
- 首行 8 个字按第 18、25、30、38、47、59、65、70 帧递增显示。金额“30万元”沿用验收文本，对应口播“三十万元”。底字与彩色层共享位置和缩放曲线，彩色层在 79、83、88、93 帧推进 `End`。后缀“生活费”随第二行底字一同出现，其他四条整句显示。未改变字句。首版试片金额与后缀留白较宽，[refine.lua](resolve/refine.lua) 将两层金额中心移到 (0.401, 0.223)，后缀移到 (0.631, 0.223)。最终间距仍请人工复核。
- 以相对 LH/RH 手柄控制缩放过冲和回落，底板用 RectangleMask.Width 与 Merge.Blend 同时改宽度与透明度。初次图卡手柄不合预期，按相对值[修正](resolve/calls.md#refine-log)。金额颜色从 A 金色改为 B 薄荷绿，局部第 71 帧字号峰值 0.093 → 0.101，稳定值 0.084。两版逐字截图 A（仅本地 `A-amount.jpg`） · B（仅本地 `B-amount.jpg`）。仅证明逐阶变色和底板渐变，字面自身连续渐变仍待验证。
- [独立格式试验](resolve/calls.md#formattest-log) 在 FormatTests 导入 .comp 能找到金额，.setting 的 LoadSettings 回读“样式回读”、0.062、0.75。空合成计数[由 0 变 1](resolve/calls.md#comp-empty-log)。StyledTextCLS 可挂接，SetSelection/GetSelection 探测不到。单节点任意选区着色为 U。现有分层办法仍可修改字符和字号。
- **失败样例**　作业状态 Complete 时，首次输出第 105 帧（仅本地 `testnative-f105.jpg`）没有字幕，节点查询却有结果。显式装入合成、进入 Fusion 页、轻微修改并保存后，重试同帧（仅本地 `proof-f105.jpg`）可见。多个条件改变，单一原因未定。[诊断日志](resolve/calls.md#diagnose-log) · [作业历史](resolve/calls.md#renders-log)。两段中间试片只留代表帧和[摘要](resolve/calls.md#intermediate-video-sha256)。交付以解码验证为准。

[独立导出复核](evidence/av/verification.md) 用字形区域交集检查，A、B 各五条实际显现区间均为 [18,115)、[120,148)、[158,209)、[209,243)、[250,324)，与 SRT 同帧。末条验至第 323 帧。画面两处剪入点均对上，分别 317/324 帧以预期源帧相关性最高，余下 7 帧最接近前一帧但差异极小。该信号不足以判丢帧，也不能证明所有文字完整、无误或没有遮脸。

**对模型自主设计的判断**　本次直接生成参数和节点拓扑，重开后按节点修改，另走导入复用，证明可以摆脱单一固定模板。没有测试通用 JSON 执行器、任意文案自动布局或跨项目自主审美。

## 4　构图、图卡及转场

[画面基础属性](resolve/calls.md#grade-log) 为左右各裁 4、Pan 6、Tilt 12、双轴 Zoom 1.045。在文字底板之前加 [Transform](resolve/motion.lua)，合成缩放 1 → 1.043 → 1，导出实测综合约 1.044 → 1.091 → 1.044。没有把字幕跟着人物放大。

图卡（仅本地 `card.png`）用 [Swift](resolve/methods.md#card-swift) 在本地生成透明 PNG，用于检验插图流程。媒体可换，卡内文字需替换素材。`AppendToTimeline` 在 V2 第 122 帧插入，虽传 endFrame 94，[实际返回](resolve/calls.md#layers-log) 150 帧，轨道占用至 272。原生 Cross Dissolve 位于 122,129)，作为独立条目返回。实际应用必须按类型与素材确认图卡，避免把转场当成素材。Fusion [图卡合成（仅本地 `Info.comp`）让其缩放和淡入淡出，[校正后](resolve/calls.md#refine-log) 第 215 帧 Blend 已归零，透明尾部仍占轨。逐帧检查（仅本地 `A-card.jpg`）支持进出效果，未分离交叉叠化与 Fusion 淡入的各自贡献。B 将图卡 Tilt 调为 −20。

## 5　Color 专项

| 操作 | 证据与结果 | 判断 |
|---|---|---|
| 图结构 | [Graph 探针](resolve/probe.lua) 的 AddSerialNode / AddNode 为 nil。经 AX 选“调色 → 节点 → 添加带有圆形窗口的串行节点”，[1 节点](resolve/calls.md#node-before-log) 变为 [2 节点](resolve/calls.md#node-after-log)。[Window Soft Lift](resolve/calls.md#window-log) 可读取名称、工具、CDL。 | 从头建指定种类节点需 GUI 配合。已有节点可脚本编辑，已有双节点可以 DRX 重建。 |
| 基础调色 | `SetCDL` 同时传 NodeIndex、RGB 三元字符串 Slope、Offset、Power 和数值 Saturation。部分字段[失败](resolve/calls.md#extras-log)，完整字段[成功](resolve/calls.md#refine-log)。第三段 B 的 Slope 为 1.010/1.008/1.014、Offset 各 0.003、Power 各 1.035、饱和度 0.96。A（仅本地 `color-A.png`） · B（仅本地 `color-B.png`） | 通道平衡、亮暗关系可以近似调节。不能换算为已精确设好曝光档位、白平衡色温、对比度旋钮或曲线。色轮试探没有可靠回读。 |
| DRX | [GrabStill 与 ExportStills](resolve/gradeexport.lua) 导出 单节点（仅本地 `V2Native_1.3.1.drx`）和 双节点（仅本地 `LabWindow_1.3.1.drx`）。ApplyGradeFromDRX 后重新 GetNodeGraph，再改名和参数。单次重建也能[读回双节点](resolve/calls.md#single-read-log)。 | 替换节点图前先备份。DRX 负责交换结构，后续仍能独立编辑。 |
| PowerGrade | [共享相册枚举](resolve/calls.md#comp-empty-log) 可见一册，[无静帧](resolve/calls.md#audio-automation-log)。 | 未写共享库，自动应用 U。 |
| LUT | 本地生成 17³ 试验 cube（仅本地 `LabWarm.cube`）。未注册的绝对路径[失败](resolve/calls.md#still-log)。暂存到 Resolve 的 LUT 专属子目录 V2_Lab_1226 后，RefreshLUTList、SetLUT 相对路径、GetLUT、节点开关[成功](resolve/calls.md#lut-log)。 | SetKeyOutputGain、SetLUTStrength、SetLUTMix 均未取得函数。未验证连续强度。已用 DRX 替换、撤下本次临时登记并刷新，最终抽查节点未引用试验 LUT。 |
| 局部和跟踪 | 第二节点带窗口和小幅提亮。另在重导副本做传统跟踪（仅本地 `tracker.png`）。[引擎日志](resolve/calls.md#track-stop-txt) 记录计划从 106 帧跟踪至 323 帧，随即因特征不足停止。[回读](resolve/calls.md#trackread-log) 停在 00:00:03:22，工具已有跟踪项。 | 不能推定有效跟踪至 112 帧，更不能认定全段贴脸。自动肤色优化、纹理保护、自然人像美化均未通过。 |

[逐帧测量](evidence/av/verification.md) 在不含字幕和图卡的中央区域，前 13 帧 A/B 平均 RGB 差均为 0，第三段 B−A 为 −6.08、−1.39、+2.36（8 位）。这和回读的改色方向一致，未作各参数独立归因或审美裁决。以上均使用 Resolve 原生 Color，FFmpeg 仅取证。

## 6　Fairlight 与音频

按用户选择，使用受控测试音代替本轮配乐实验。A1 保留原片口播，A2 为本地生成的 48 kHz 双声道 997 Hz 正弦，峰值约 −20 dBFS，首尾有短渐变。**预览含持续试音，播放前调低音量。** 审看口播时在工程中单独静音 A2。试音不可作为成片交付。

| 观测 | A | B |
|---|---:|---:|
| 第二轨片段 AudioVolume | −14 dB | −20 dB |
| 997 Hz 峰值 | −34.04 dBFS | −40.08 dBFS |
| 合成样本峰值 | −9.86 dBFS | −10.09 dBFS |
| 视频窗口 RMS | −26.92 dBFS | −27.25 dBFS |

[测量程序](evidence/av/methods.md#audio-py) · [原始读数](resolve/calls.md#audio-log) · [48 个对照窗口](evidence/av/correlations.csv)。有效的 44 个窗口对齐峰值均在 0 样本，最低相关 0.99827。第一段一帧近静音，另 4 窗无法判断。AAC 标记 10.880 秒，实际解码 10.836 秒，视频 10.800 秒。多出的 1,728 样本约 −115 dBFS，不能据容器尾长判定全程偏移。未做主观听审、真峰值、综合 LUFS 或真实音乐验证。

A1 第三段 [AddEffect](resolve/extras.lua) 后 Fairlight EQ 启用，Dialogue Processor 加入后主动旁路，两项重开仍可读。Voice Isolation 设置失败，官方列为 Studio。FormatTests 中 [音频转场对象](resolve/calls.md#audio-automation-log) 返回 12 帧，未添加到交付时间线。软件有 Fairlight 自动化菜单，未证明脚本能写入任意音量键、闪避或实现可接受的人声处理。

## 7　保存、重开、修订与交付复验

1. 使用 `SaveProject` 和 `ExportProject` 生成 A 工程（仅本地 `V2_A.drp`），渲染 A 预览（仅本地 `V2_A.mp4`）。[读回脚本](resolve/read.lua) 保存轨道、节点、文本、关键帧、效果开关和增益。
2. **重要失败**　在同一内部 Console 调用同步 CloseProject 再 LoadProject，本机有一次 Signal 11。[事故时间线](resolve/calls.md#reopen-failure-txt) 显示已保存、解锁、重新加载后崩溃，尚不能断定独立原因。危险序列仅以 .txt 留档，不再执行。改为重新启动应用，经工程管理器单独打开独立项目，然后在新会话重新取对象。[关前](resolve/calls.md#beforeclose-log) 与 [重开](resolve/calls.md#after-reopen-log) 两份选定状态的 SHA-256 均为 `7095e6f05b0785965df1f6645b49ecaf9948f297de849077d23348da169204e7`。这不是工程文件整体哈希。
3. [修订脚本](resolve/revise.lua) 重开后修改金额颜色和两层动画峰值、主调色节点标签与 CDL、图卡位置、第二音轨增益。[参数回读](resolve/calls.md#revise-log) 后保存并[导出 B](resolve/calls.md#snapshot-log)，用 [B 渲染脚本](resolve/V2_B.lua) 在 Resolve 内输出 MP4。[A/B 作业均完成](resolve/calls.md#renders-log)。
4. 通过 [ImportProject](resolve/calls.md#handoff-log) 将 B 工程（仅本地 `V2_B.drp`）另名导入 `V2_PackageCheck_1226`，从管理器（仅本地 `reimport.png`）打开后再次渲染（仅本地 `PackageProof.mp4`）。[B 状态](resolve/calls.md#b-state-log) 与 [副本状态](resolve/calls.md#package-read-log) 除前两行项目名及测试时间线数量信息外，所列字段一致。副本随后增加了 FormatTests 与 SinglePass_324。比较 B 与重导版的[逐帧 SSIM](resolve/package-ssim.txt)，324 帧平均 0.998638、最低 0.994128。数值接近，未证明像素完全相等，也不代表声音等价。仅 B 的 DRP 做了独立再导入。A 验的是已保存项目在应用重启后打开。
5. 将 [onepass.lua](resolve/onepass.lua) 暂置工作区脚本菜单。已开副本及 V2_324、素材已入池，使用一次 `AXPress` 触发，随后独立导入短时间线、加载 B 字幕合成及图卡、应用双节点 DRX、设置构图、A2 增益及原生转场、保存并开始渲染。另行[查询](resolve/calls.md#single-status-log)显示完成。运行窗口（仅本地 `onepass-window.png`） · [状态](resolve/calls.md#single-read-log) · 105 帧（仅本地 `SinglePass_324-f105.jpg`） · 174 帧（仅本地 `SinglePass_324-f174.jpg`） · 试片（仅本地 `SinglePass_324.mp4`）。该试片用 A 版双节点 DRX 与 B 版字幕，不用来证明完整 B 的无损复制。`onepass.log` 是录制帧数的系统日志节选，不能单独证明步骤执行。
6. 退出前已回到 V2_324 并[保存与核对媒体路径](resolve/calls.md#final-check-log)。Resolve 已退出。保留 `V2_Lab_1226` 和 `V2_PackageCheck_1226` 两个试验项目，仅供复核。试验脚本菜单文件和临时 LUT 登记已撤下，研究目录保留源码和 LUT 资产。

## 8　安全复现

**优先不写入复核。** 仅在原始本地研究目录下运行 `python3 -B verify-research.py`。完整音画测量见[复核说明](evidence/av/verification.md)，重跑会刷新分析文件，宜复制目录后再做。工程复核按[集中报告](final-report.md)另名导入。不要删除或搬走 resolve 目录，.drp 依赖同目录的 `20261216.mov`（仅本地）、`card.png`（仅本地）和 `calibration.wav`（仅本地）。字体也需要本机可用。

**仅在一次性新副本中复跑脚本。** 本地研究目录是按实验发生顺序留存的片段，含固定项目名、绝对路径和会写同名文件的脚本，不能当安装包或批处理器运行。建议复制 onepass.lua 到全新空验证目录，连同 V2_324.fcpxml、V2_B.comp、Info.comp、LabWindow_1.3.1.drx。将脚本副本的 folder 改为带末尾斜线的新目录，修改项目名断言以匹配新导入的唯一测试副本，保留所有保护。确认项目原片、图卡、校准音路径与 SHA，短时间线为当前项，项目与目录都没有同名 SinglePass_324 输出。未满足就停。

- 菜单入口为 `<UTILITY>/`，仅放审查过的试验 Lua 副本，取一个新文件名，必要时重新启动软件。另名导入 B 后在工作区 → 脚本触发一次。完成后核对轨道、作业及两帧，不以菜单点击成功作为结论。撤下自己新增的菜单文件。试验脚本会对目标工程保存，禁止对正式工程运行。
- Console 路线可直接在工作区控制台 Lua 页运行 [connect.lua](resolve/connect.lua) 的只读探测。AX 实验的 [call.sh](resolve/methods.md#call-sh) 依赖 GUI 焦点、英文语言标识 Lua 和中文菜单，辅助程序由 `swiftc probe-ui.swift -o gui`、`swiftc keys.swift -o keys` 在临时副本编译。它将简单的 Lua 片段拼成单行并产生同名日志，只适合已检查的实验片段。脚本输出不应写回证据归档。
- 外部只读连接复现需启动 Resolve，使用本机 `.venv/bin/python -B` 调用 [external.py](resolve/methods.md#external-py)。Lua 用 `<FUSION_LIB>/fuscript` 加 `-l lua` 和 [external-lua.lua](resolve/external-lua.lua)。外部客户端连不上时停止该路径，不修改安全偏好。

以上是技术验证。未引入正式控制层、模型服务或新依赖，不对其他语言、显示布局、系统版本及跨机恢复作保证。
