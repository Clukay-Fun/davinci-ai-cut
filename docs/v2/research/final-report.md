# DaVinci AI Cut · V1.0 收尾与 V2.0 预研集中报告

> **预研结论与后续验收分开记录。** [最新 B 版验收](../acceptance.md)共 5 项通过、2 项待复听、0 项确认失败。下文时间、Git 状态、导出与测试均属于原预研。仓库仅存脱敏文本，工程、媒体和截图见[本地证据清单](evidence/local-only.md)。

**供 Tu 最终审查。** 建议保留 Resolve Free，先按“在已准备的副本里启动一次 Lua 脚本，完成后检查预览”确定下一步边界。**原生动态字幕和基础调色均完成保存、重开、修订、重渲染的实测。** 完整工程生命周期仍需分步操作。本轮没有启动正式开发或修改 V1 的算法，原规划的产品验收仍为 0/12。

## 先看实物

| 版本 | 工程与预览 | 看什么 |
|---|---|---|
| A | `V2_A.drp`（仅本地） · `V2_A.mp4`（仅本地） · 抽帧（仅本地 `A-full.jpg`） | 金色金额，饱和度 1.045，校准音增益 −14 dB |
| B（建议复验） | `V2_B.drp`（仅本地） · `V2_B.mp4`（仅本地） · 抽帧（仅本地 `B-full.jpg`） | 薄荷绿金额、弹入更明显，饱和度 0.96，图卡位置调整，校准音 −20 dB |
| 交付重开 | 另名导入 B 后的预览（仅本地 `PackageProof.mp4`） · [原生状态](resolve/calls.md#package-read-log) | 检查 DRP 在另一工程中能否继续使用 |
| 一次触发 | `SinglePass_324.mp4`（仅本地） · [脚本](resolve/onepass.lua) · [回读](resolve/calls.md#single-read-log) | 复用 B 字幕和 A 双节点 DRX 重建短时间线。与 B 的再导入是两次不同实验 |

四个预览均实际解码为 1080×1920、30/1 fps、324 帧，视频长 10.800 秒。**含持续的 997 Hz 试音，请先降低播放音量。** 播放纯口播时在工程中静音 A2。工程和截图仅供本地验收，禁止直接发布。

## A　V1.0 实际清理

- 项目 workspace 的分配量从 160,364 降至 104,852 KiB，**实际减少 56,844,288 字节，约 54.21 MiB**。这是项目目录变化，不能等同于整机本轮净释放。仓库外的新研究包另占约 202 MiB，含真实媒体副本、项目、渲染和证据。
- 338 个普通文件变为 319 个普通文件和 9 个历史封面相对软链接。删除 9 个冗余合成 WAV、1 个重复 JSON、1 个空目录。9 张旧封面指向最终验收的相同 PNG，旧入口只读，避免编辑时影响最终版。保留全部 302 种不同内容。未删唯一历史 FCPXML、SRT、回归证据和用途未确定的文件。
- 56/56 项历史指纹一致，含 13 条通过旧入口读取。15/15 封面路径、88 个原报告链接、19 份归并副本的恢复演练均通过。重新核对原片、验收 XML 与 SRT 的 SHA-256 未变。没有重跑 ASR。
- [清理与回归报告](V1-cleanup-report.md) · [338 项处置、重复组、待确认原因和恢复映射](V1-cleanup-inventory.csv) · [历史指纹](evidence/v1/historical-checks.csv)

| 清理后的命令 | [原始结果](evidence/v1/checks.md#tests-txt) |
|---|---|
| `uv run --locked --no-sync pytest -p no:cacheprovider -ra` | `276 passed, 1 skipped in 11.60s`，跳过默认关闭的真实模型集成 |
| `uv run --locked --no-sync ruff check --no-cache .` | `All checks passed!` |
| `uv run --locked --no-sync ruff format --check --no-cache .` | `70 files already formatted` |
| `git diff --check HEAD`、`git diff --cached --check`、`git diff --exit-code HEAD` | 退出 0，无跟踪文件变化 |

## B　专业知识的复用范围

[完整静态审查](skills-audit.md) 和 [逐项矩阵](skills-reuse-matrix.csv) 覆盖 11 个领域、45 个上游 Skill 和 4 个最小自研职责。三个仓库根许可均为 MIT。共盘点 329 个文件，读取 200 个文本及核验一个 ZIP。128 个音频仅查元数据和授权线索，未下载试听，也未确认可用于成片。最终建议 **0 项原样安装，5 项适配，7 项整合，17 项参考，16 项不采用**。未安装第三方 Skills 或执行其脚本。

| 固定版本 | 建议 |
|---|---|
| [Alex · 984c321](https://github.com/Forward-Future/alexs-davinci-editing-skills/tree/984c321a45debcd7c207953dc3169d6992d14b15) | 取操作前后核对、媒体保护、图卡分轨和对白处理清单。其说明不提供 Resolve 连接能力。 |
| [Qiyas · 828c376](https://github.com/qiyascc/ai-skills/tree/828c3760da3185e5d21b177af1df1dc9bf7b8a03) | 节选导演提问、节奏和调色审片。剔除固定风格、可能破坏口播的脚本、外部传输和无关交易功能。 |
| [Agent Video Editor · 8e32c0a](https://github.com/kmilo93sd/agent-video-editor/tree/8e32c0aff64c445ef1e2b87bc04408a34d68c973) | 作为口播信息组织、文字层级与审片的知识底稿。排除上游执行栈和权利未清的媒体。 |

## C　Free 到底能做到哪一步

[48 项能力矩阵](resolve-capability-matrix.csv) · [逐项脚本与回读索引](resolve/README.md) · [实测步骤、接口与失败证据](resolve-technical-report.md) · [版本与官方依据](evidence/official-sources.md) · [独立音画复核](evidence/av/verification.md)

| 边界 | 本机结果 |
|---|---|
| 触发与外部控制 | 26 项 B、5 项 C、4 项 E、13 项 U。无 A 或 D。已打开测试副本、媒体入池后，从“工作区 → 脚本”触发一次，即可导入短 XML、接合成、上 DRX、改构图、加图卡与试音轨、保存并启动渲染。本机实际通过 macOS 辅助功能代点。外部 Python、Lua 直连分别为 None、nil。不能承诺无人值守。 |
| 动态字幕 | 8 个可编辑 Text+。首行按 8 个时间点显字，“30万元”按 4 个时间点变色，金额峰值字号 0.093 → 0.101。重开后改色并再次出片。两版各 5/5 显示窗口匹配 SRT。未验证单节点任意选字、每字 OCR、全片逐字或任意字体的适配。 |
| 原生调色 | 两节点可回读，CDL 可修订，DRX 可恢复可编辑图，窗口可局部提亮。导出中前 13 帧抽测区域无均值变化，第三段 RGB 均值变化可测。新建圆形窗口要配合 GUI。LUT 经临时登记可设、可开关，连续强度、直接写色轮、自动 PowerGrade 未证。 |
| 声音 | 用户确认改用受控信号。A2 增益相差 6 dB，导出主频实测相差 6.04 dB。样本峰值 −9.86 / −10.09 dBFS。44 个有效口播窗的相关峰为零偏移，首帧近静音的 4 窗不判。AAC 尾部与视频长度不同，见音画复核。**实际配乐、主观听审、自动闪避与人声效果未验收。** |
| 保存和重开 | A 项目重启前后抽查状态摘要相同。修改后另存 B，再把 B.drp 导入独立副本并重渲染。324 帧平均 SSIM 0.998638，最低 0.994128。工程可改，两个渲染不保证逐像素相同。 |
| 人工补充与阻塞 | 需要核对副本、打开工程、启动脚本、复查渲染及人工审美。同步关开自身工程触发过一次 Signal 11，改分阶段重开。普通跟踪从 106 帧启动后因特征不足中止，不能把局部窗口视为已实现动态贴脸或自然美化。首次字幕渲染曾无字，必须检验实际画面。 |

厂商 [21.1 功能表第 4 页](https://documents.blackmagicdesign.com/SupportNotes/DaVinci_Resolve_Studio_21_Features.pdf#page=4) 将 Scripting API 列为 Studio，不能据此否定本机 21.2.2 的内部 Lua 实测。[IntelliTrack](https://documents.blackmagicdesign.com/SupportNotes/DaVinci_Resolve_Studio_21_Features.pdf#page=7)、[Beauty、Face Refinement](https://documents.blackmagicdesign.com/SupportNotes/DaVinci_Resolve_Studio_21_Features.pdf#page=8) 和 [Voice Isolation](https://documents.blackmagicdesign.com/SupportNotes/DaVinci_Resolve_Studio_21_Features.pdf#page=9) 也列为 Studio。未购买、升级或声称 Studio 已实测。其余未知项保持 U。

## D　架构建议与下一步决策

采用 **Skills → Director → Resolve Control → Review**。Skills 提供有出处的专业知识。模型按内容选择表现形式并提出 Edit Plan。控制层校验文案、帧映射、媒体身份、权限和副本，只允许经实测的原生操作。独立审片按实际预览和对象回读提出定点修改，建议最多两轮。09–16 作为能力范围保留。先验证菜单入口、可逆的字幕调整和失败恢复，再判断其余范围与人工成本。[四层方案和依赖顺序](V2-architecture-proposal.md) · [A 到 B 的 Edit Plan 示例](evidence/edit-plan.example.json)。示例可解析，尚无生产执行器。

## 原预研提供的复验步骤（本地）

1. 先对照 金额 A（仅本地 `A-amount.jpg`）、金额 B（仅本地 `B-amount.jpg`）和 图卡（仅本地 `A-card.jpg`）。再以低音量检查 B 预览，注意试音。确认文字出现顺序、间距、遮挡、图卡可读性与色彩自然度。
2. Resolve 项目管理器把 V2_B.drp **另名导入**，避免覆盖既有工程。打开 `V2_324`，不要选 Baseline。DRP 不含媒体，保留[本地工程文件清单](evidence/local-only.md)中的 20261216.mov、card.png 和 calibration.wav，如离线只重连这些研究副本。字体为 Source Han Serif SC Bold。
3. 在第 79、83、88、93 帧查看金额高亮（仅本地 `textplus-B.png`），第 115 帧检查首条消失，第 120 帧下一条出现。检查第 122–215 帧图卡进出及第 323 帧末条。进入第三片段的 Fusion 查看 VCAmount（仅本地 `fusion-B.png`）及 VCAmountBase 的缩放键，在 Color（仅本地 `color-B.png`）旁路 Lab Tone B 和 Window Soft Lift 对照肤色。
4. 静音 A2 听 A1 剪口，再低音量短暂启用 A2 确认分轨。**本次不做真实音乐通过判定。** 若要验证可改性，只在另名副本修改 VCAmount 填色或节点饱和度，另存、经项目管理器分步重开并渲染到空目录。不要批量运行研究脚本。临时脚本和 LUT 已撤下。
5. 请 Tu 判断一次菜单启动与工程重开的人工成本是否可接受，用户判断字幕、图卡和调色是否适合继续。未通过项保留复验记录，当前不推进正式开发。

## 状态、耗时与校验

[最后 Git 与资产记录](evidence/v1/checks.md#final-state-txt) 显示本地和远端只有 `main`，均为 `8661b77bb382f8fd73fb624ad88bcc3c567f0649`，领先/落后 0/0，工作区干净。无历史开发分支需要删除，无提交、推送、合并或新 PR。Resolve 已退出，保留 `V2_Lab_1226` 与 `V2_PackageCheck_1226` 供复验。未外传用户媒体。

本轮从 2026-12-26 23:25:26 到 2026-12-27 00:08:49（本机 UTC+8 的首个工作记录至交付封存），共约 43 分 23 秒。Goal 计时器稍后建立，未用它替代完整工作时长。研究文件在仓库外。仅在原始本地研究目录中，运行 `python3 -B verify-research.py` 复查本机原片和基线、研究文件 SHA-256（仅本地 `research.sha256`）、导出格式、重开状态、证据路径及链接。核验脚本使用 Python 3.12 与 ffprobe，不启动 Resolve。

本轮在预研交付处停止。用户后续记录见[样片验收](../acceptance.md)。
