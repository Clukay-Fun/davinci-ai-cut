# 参考样片视觉校准与复验

[首轮记录](reference-style.md)保留。第二轮 `reference-02/precision` 是首个通过用户人工验收的复刻基准。2026-12-27 用户看完纯口播版，确认标题字体和版式、字幕排版与动态、人物美白与肤色、完整视听均通过，无补充修改意见。详见[本片验收记录](acceptance.md#首个通过人工验收的复刻基准)。[正式产品验收](acceptance.md#正式产品验收)仍为 0/12。

## 冻结范围

本次保留原始交付目录和下文开发数据。冻结标题、字幕、构图、调色和人像参数，后续只读对照。新片使用独立任务、工程和目录，按新原片和文案重新计算。接受本片观感不改变原字库未知、六条安全区提醒、截断检查覆盖 18/20 及第 940 帧未判的记录。

本机另存同盘只读副本 `workspace/v2/baselines/reference-02-precision/`，含 286 份原有文件及新增的 `acceptance.json`。保留[交付文件](#交付与回归)、关联媒体、参考 MP4 和 SRT、V1 输入、Style Profile 1.1、校准标注、Edit Plan、对照图、测量、重开渲染和核验记录。副本仅供核验，内部路径仍指向原位置。交付生成时的 `delivery.json`、`execution.json` 及其待验字段未改写。

从仓库根目录核验归档。先对照清单本身的 SHA-256，再核验 287 项。媒体、工程与本机记录不入 Git。

```sh
cd workspace/v2/baselines/reference-02-precision
printf '%s  SHA256SUMS\n' 7ca4974e559035e6e85086bb282020f63cf81592d08cbdc8a41ceb88835aff34 | shasum -a 256 -c - &&
  shasum -a 256 -c SHA256SUMS
```

## 从样片到原生工程

1. 用用户指定的参考 MP4、同稿 SRT、V1 模块 7/8 的报告建立标准。原片、参考片、成片是三个不同身份。参考片 1187 帧，剪后 1263 帧，均为竖版 1080×1920、30 fps。按全片秒数硬对齐会把不同口型、字号阶段甚至不同句子放在一起。
2. [本机比字](../../../scripts/match_reference_fonts.swift)分别读取标题及字幕完全显示时的文字框，排除缺字与字体回退，用 CoreText 实际绘制相同汉字和数字。按逐字紧框 48×48 灰度掩码的平均 Dice 排序，同时保留字面宽高、笔画覆盖、全角中心距及每个字的结果。Resolve 内部 Lua 用 `resolve:Fusion().FontManager:GetFontList()` 读取家族和字重，执行时再次检查。没有下载、安装或分发字体。
3. [画面配准](../../../scripts/register_reference.py)在前中后三个锚点用固定背景找缩放及位移。每句在有限窗口内分别搜索原片和新片，仅两者经剪口映射回同一帧、最佳和次佳可分时统计。墙面、西装按参考坐标取样，额头、左右颊按人脸框估算。原片与各版独立配对，比较时保留每一对帧号。脸框并非皮肤分割，纹理量也受转码和缩放影响。
4. [Style Profile 1.1](../../../src/davinci_ai_cut/reference_style/profile.py)在 1.0 九类标注基础上增加 [calibration](../../../src/davinci_ai_cut/reference_style/calibration.py)。typography 分别保存标题、字幕、行距和偏移。source_sha256 绑定原片，registered 保存构图、RGB CDL 和三项人像参数。title_cues 只有在同源同稿、整句摘要匹配且没有待核标记时才可引用。改稿或异源不能沿用标题及参考词时点，换录音仍按当期 token 驱动。更换原片也不套用该机位或肤色的校准。
5. [字幕测量](../../../src/davinci_ai_cut/reference_style/cue_fit.py)用 OCR 框和已校对文本建字格，通过黄核的可见交集确定当前词组及跨行词。仅同句、证据可靠时将归一化进度映射到当期句框。首组从当期句首开始。句界、正文、审计和剪口不变，缺时点仍回到静态或待核。样片的词组时点是视觉数据，不能反推出真实发音时点。
6. [字幕写入](../../../src/davinci_ai_cut/subtitle_style/captions.lua)分别控制白字和黄字 Text+，分阶段回读。试渲发现 2/7 等分数作为 Write On 边界时，参数可正确回读，导出却可能多显下一个字，第一句金额还曾拆开。旧试渲只有 6/20 句完整匹配高亮分组。现在同一中间分界退入当前字格 0.05 个字宽，正文 End 与强调层 Start/End 共用，保留首尾 0、1 和所有时间点。旧计划按原值重建。以解码帧验证。
7. 固定 Transform 先作用于视频，跟踪框做同一变换。人物不做非等比形变。各段独立 Color 节点调白平衡和中间调。Fusion 的 light 只在额头、双颊及下巴用软遮罩作分通道提亮，tone 在局部以 Color 模式混合，soften 低比例混入柔化。三者均有独立 Mix 和 Gate，轨迹异常时省略，超出原生动作容量时整体撤销该类校正并记录。字幕与 Theme 独立于人像。
8. 标注仍需核对样片、圈选原字、选择与试渲结果一致的字重及颜色参数。当前方案对单机位、清晰的白字黄词和可核实的同源画面有效。没有训练模型或自动识别商业字体的能力。新的片源必须重新配准，不能靠本次参数证明通用复刻。

## 复现方法

所有输出目录使用新路径。先按[参考分析命令](reference-style.md#使用与边界)提供 1.1 标注，使用上一版成片测量同一原片的构图，再按新任务运行。可用 `from davinci_ai_cut.reference_style.profile import CALIBRATED` 查看标注契约。比字的 regions.json 对标题和字幕各列出文字、左上角像素矩形和目标字色，示例见脚本头部。可选字体清单采用 `{"fonts":"Family:Regular,Bold|Other:Black"}`，省略时仅作 macOS 候选排序。实际复验需查 Resolve 字重及原生输出。

```sh
swift scripts/match_reference_fonts.swift --frame "$REF_FRAME" --stream "$REF_STREAM" \
  "$REFERENCE" "$REGIONS" "$FONT_CHECK" "$INVENTORY" \
  --compare "$OUTPUT_FRAME" 0 "$CUT/after.mp4" "$OUTPUT_REGIONS"
uv run python scripts/register_reference.py --reference-review "$CHECKS" \
  --cut "$CUT" --output "$PAIRS" --wall 150 645 --suit 726 1051 --cues 1 3 5 14 16 17 19
uv run python scripts/verify_reference_cues.py "$CUT" "$WORDS" \
  --reference-report "$CHECKS" --style-profile "$PROFILE" --srt "$REFERENCE_SRT" --cues 1 5 13 17 19
uv run python scripts/verify_reopen_frames.py "$CUT" "$RESTORED_MP4" \
  --detail --roi 0.14 0.33 0.72 0.225 --output "$CLOCK_REPORT"
```

坐标和句号为本次复现参数。注册脚本分别提供同句 90% 与同源对照，字幕报告另存 75% 帧对。相同句进度不能证明同源，同源也不保证字幕已显示完整。黄核统计独立于 OCR 文字，实渲比字要求两边可见内容与分行相同。边缘记录为填色外 1–16 px 的绿色通道中位数，受背景、编码和相邻行影响。无法唯一还原原工程的描边透明度、阴影半径或运动曲线。

## 实渲对照

本次使用 Resolve Free 21.2.2。参考片 SHA-256 为 `b82585f1298c3da57a9e539abe14966cb9c7ed8284fb3e599052675eb033ec48`。以下帧号从零起算，区间右开。主要对照取参考 86 帧、新版 112 帧，均对应原片第 383 帧。两边首句均完整显示并高亮结尾三字。保留整帧、标题与字幕 2 倍裁片及逐字结果。对照图和视频只在本机保存。

### 字形与版式

macOS 枚举 647 个 PostScript 名称，Resolve 枚举 392 个字体家族，两个数量的统计单位不同。分别对标题、字幕筛出两端可用且整句不缺字的 96 个字面候选。下表左列为 CoreText 单字初筛，右列为两段视频解码后的同字比较。Dice 是归一化后笔画区域的交叠程度，不代表字体身份或整片还原率。

| 对象 | 初筛候选及 Dice | Resolve 实渲与参考比较 |
|---|---|---|
| 标题 | Kaiti SC Black 0.739、Kaiti TC Black 0.738、Kaiti SC Bold 0.707、Kaiti TC Bold 0.706、Weibei SC Bold 0.698 | Kaiti SC Black，21 字平均 0.774，单字宽高平均绝对误差 4.05 / 1.76 px。学、3、了、外差异较明显 |
| 字幕 | Source Han Sans SC Regular 0.865、Normal 0.850、Medium 0.836 | Source Han Sans SC Medium，15 字平均 0.923，宽高平均绝对误差 0.33 / 0.27 px。试渲 Regular 在另一对同源帧的笔画覆盖仅 31.4%，参考 36.9%，据此改用 Medium |

| 量测项（1080×1920） | 样片 | 新版 |
|---|---:|---:|
| 标题字面高度中位数 | 55 px | 56 px |
| 标题第一、二行墨迹宽度 | 925 / 392 px | 920 / 396 px |
| 标题首行占宽 | 85.65% | 85.19% |
| 标题两行全角中心距 | 67 / 66.5 px | 66.5 / 66.5 px |
| 标题笔画覆盖 | 44.24% | 44.07% |
| 字幕字面高度中位数 | 64 px | 64 px |
| 字幕第一行墨迹宽度 | 约 840 px | 约 841 px |
| 字幕两行全角中心距 | 76 / 76 px | 76.5 / 76 px |
| 字幕笔画覆盖 | 36.44% | 37.81% |

同稿同案例引用已核实的原句，按事件和结果分成两行独立 Text+，由 Theme 轨道覆盖 [0,1263)。标题通栏为黑色，中心距底 85.78%，高度 13.8%，不透明度为 0.64。字行居中，行心相隔 80 px。字幕每行居中，中心距底约 39%，行心相隔 75.28 px，参考 OCR 最大行宽为 80.13%。分行按逐句证据决定，保留原句内的词组边界，不以固定字数强制均分。

| Text+ 原生参数 | 标题 | 字幕 |
|---|---|---|
| Size / Spacing | 0.106 / 1.013 | 0.120 / 1.036 |
| 填色 | #FFDF00，同色加粗 0.014 | #FFFFFF，词组 #FFFF00 |
| 黑色描边宽度 / 不透明度 | 0.068 / 1 | 0.025 / 0.97 |
| 黑色阴影柔度 / X / Y / 不透明度 | 5 / 0.030 / −0.054 / 1 | 4.8 / 0.036 / −0.050 / 1 |

相邻同源帧 85 / 111 的填色中位 RGB，标题黄 250/221/0 → 249/221/2，字幕白 253/253/252 → 251/252/253，强调黄 250/252/1 → 249/252/6。暗边约为标题 3 px、字幕 1–2 px，右下方更深。参考标题阴影更弥散，向上边缘约 12 px 才回到背景，新版约 5 px。参考成片无法唯一确定原字库或混合参数，没有宣称等同原字体。对照图比单看 Text+ 数值更有意义。

### 字幕节奏

- 旧版 11/20 句双行，样片及本版均为第 1、5、15、16、18、19 句共 6/20。20/20 句原生分行与参考一致。首句金额完整留在第一行，第二行的三字词整体强调。
- 全 20 句的 122 个黄色词组均在解码画面检出，顺序和分组匹配。相对按当前句长投影、首组置零的计划，起始最大偏差 0 帧。相对未修正的参考可见进度，最大偏差 3 帧，未还原逐帧淡入曲线。全片未改写发音或挪动句界。
- 第 17 句按四组揭示，起点为句内第 0、3、6、12 帧。第 17、19 句完整文字连续可读范围经逐帧 OCR 交叉检查。旧版 3、2 帧，新版分别在 [985,1004)、[1164,1198) 可见 19、34 帧（0.63、1.13 秒）。参考完整文字可见约 20、33 帧，按末词黄色核心计为 19、32 帧。两种量测口径分开。
- 全句抽帧 OCR 精确还原为 18/20。第 13 句末字识别有误，第 19 句采样时仍在展开。另查 702、711、727 和 1164、1176、1197 帧，能看到结尾。V1 截断检查仍按 18/20 记。字幕、人脸、安全区、遮脸各有 20/20 句抽样。第 1、5、14、15、16、19 句超出保守安全区，保留六条提醒，未据此缩字或强行换行。

### 构图、调色及人像

同一原片五段在 Fusion 统一等比缩放 1.0905，横向右移 0.02153 个画幅（约 23.25 px），纵向不移。重新拟合新版至参考的剩余缩放为 0.999，横纵残差 0 / 0.25 px。这是固定背景配准结果，不能用来推断每帧五官位置完全相同。

各段 Color 首节点的 RGB CDL 为 slope [1.008,1.013,1.048]、offset [0.005,0.005,0.005]、power [0.85,0.846,0.847]、饱和度 1。可单独旁路。Fusion 中局部提亮、肤色均匀、轻柔化分别为 0.445、0.46、0.275。各自的 Skin…Mix 可单独调整或将 Blend 归零。没有脸型变换。基于本机 Vision 约 5 Hz 人脸框，在 [19,644)、[659,1254) 各有 105、100 个采样，边界淡变 4 帧，其余区间未补造人脸数据。这条视频无法证明运动遮挡和重新露面时的稳定性。

旧版、新版分别找到 20/20 对同源帧，两版间 18 个样本也恰好取在同一原片帧。第 1、19 句的取样帧略有不同。以下为各区配对 RGB 绝对误差的中位统计，单位为 8 位码值。两侧按画面方向命名。

| 区域 | 旧版误差 | 新版误差 | 参考 RGB 中位数 | 新版 RGB 中位数 |
|---|---:|---:|---|---|
| 墙面 | 11.35 | 0.52 | 224/224/222 | 224/224/224 |
| 西装 | 16.81 | 0.90 | 124/126/130 | 124/126/131 |
| 额头 | 17.97 | 4.63 | 244/201/174 | 246.5/195/168 |
| 左颊 | 20.39 | 2.32 | 212/174/157 | 210.5/172.5/154.75 |
| 右颊 | 21.45 | 2.25 | 211/162.5/137 | 210/160/136.25 |

额头仍偏暖，局部明暗和纹理也有差异。绿色通道二阶差分指标在额头为 1.67 → 1.98，在西装为 10.20 → 16.39。新版偏锐，不能把区域均值接近等同于肤质自然或动态效果已通过。

## 交付与回归

正式运行 ID 为 `8a7bcfb36940b65ac2d93def1f2016d7`。以下均相对本机 `workspace/v2/reference-02/`。以 `precision/delivery.json` 和 `precision/delivery.txt` 为准。早期的 `native01` 和 `delivery` 是保留的试验记录。Git 仅含方法、代码、测试与脱敏汇总。

| 内容 | 本机位置 | SHA-256 |
|---|---|---|
| 纯口播 42.100 秒 | `precision/cut-0-0/after.mp4` | `4b6a11293ddfbb9d0aea24c27a41cc35e060fcf3300b33aa3a5e177c4438e4a6` |
| 原生工程，打开 Preview | `precision/cut-0-0/backup.drp` | `bedd38970ba2251898bc9870c7cfc13bef81bdf507cdac2d806bfb0e0dfebb02` |
| 样片规范 | `precision/style-profile.json` | `8c433f079fdd5147ed7078703b1e098046448cc32ab734bf1f5ecb90186ed0ed` |

- 保留整个 `precision/cut-0-0/`，含 `media/20261216.mov`、`media/timeline.fcpxml` 和透明载体 `theme-alpha.mov`。跨机器需另有相同字体。没有授权配乐，未交付混音版。没有从参考片搬运音轨、插图、封面或片尾标识。
- `evidence/pair.png`、`evidence/title-2x.png`、`evidence/words-2x.png` 为左参考、右新版。字体清单、候选图及逐字 JSON 在 `evidence/fonts/`，原始取样框在 `evidence/regions.json`。
- `registration/{before2,precision}/registration.json` 记录旧版和新版配准。新版同源整图为 `registration/precision/matched-*.png`，脸部放大为 `face-*.png`。同进度字幕、局部放大和逐词时点在 `cues/precision/`。另查 `hold-frames.png`、`ocr-hold-*.json`、`evidence/rescan.png`。
- 用 `original.sha256` 复核原片、样片、样片 SRT、封面和旧 MP4、DRP，六项未变。两版冻结输入指纹、五段时间映射、20 句的正文和起止帧一致。解码 PCM 各 2,022,336 采样，SHA-256 均为 `9fb62620d349831c88ddfdb1828d5d325fc1febfe864175418b72fab5d0c27b1`。没有重新识别。

### 偏帧保护

初次试渲在 DRP 时间审计被拦截。本次全片校准让第一个片段也有了 Fusion 合成，Resolve 同时省略两个零起点。仅在片段 In、MEDIA_START_FRAME 和合成 GlobalRange 起点均为零，且 GlobalIn、ClipTimeStart 同时缺省时认作零。单项缺失、非零来源、终点不符及原有错帧样本保持拒绝。最终 DRP 已核对 5 段、5 个合成。帧校验仅对原片与粗剪对照应用计划绑定的构图及近似 CDL，不改时间、不重新拟合候选帧、不放宽判据。

实机另名导入 `backup.drp`，在项目管理器选择 `DAC_8a7bcfb36940b65ac2d93def1f2016d7_restore`。回读对象，未经剪辑或效果修改重渲染到新目录。原输出与副本 MP4 的文件哈希不同，解码 1263 帧 YUV420P 整流 SHA-256 同为 `5d2b79e8f7884c3f0b3106175ff547553bca71eba1e7649dd0e97a0d8f37009f`。三份音轨（粗剪、交付、恢复）的 PCM 一致。所有显示时间戳符合时间线。交付与恢复间的差异检查不依赖近邻匹配。证据见 `restore-8a7bcfb36940b65ac2d93def1f2016d7/evidence.json` 和 `yuv3.log`。

另做原片取帧检查。首次尝试的 `reopen-audit.json` 无法判定。诊断滤镜以固定 255 截断 10 位源画面，实测同帧诊断灰度最大值仅 64，而粗剪为 243。已改按通道位深取上限，增加 10 位高光回归。再次计算字幕差分，与原实渲证据完全一致。保留首次失败记录。

原片对照用相同门槛、±2 帧范围，分区报告。各行数字为交付和副本各自的结果。所有可靠点均为零偏移，没有命中已剪除区间。首尾各只有一帧的片段不能做同段邻帧比较，仍须独立对原片检查。

| 本机报告 | 归一化区域 x / y / w / h | 原位 | 未判 | 单区结论 |
|---|---|---:|---:|---|
| `reopen-audit-10bit.json` | 0.14 / 0.33 / 0.72 / 0.225 | 1213 | 50 | insufficient，首帧差距不足 |
| `reopen-audit-head.json` | 0.25 / 0.25 / 0.50 / 0.28 | 1205 | 58 | insufficient，首帧差距不足 |
| `reopen-audit-hands.json` | 0.10 / 0.68 / 0.80 / 0.22 | 1233 | 30 | insufficient，首帧运动不足 |
| `reopen-audit-features.json` | 0.32 / 0.34 / 0.36 / 0.16 | 1218 | 45 | sampled_aligned，五段均有证据 |

四区均用 `--detail`，合看 1262/1263 帧有可区分的原位匹配。第 13 帧为原片 284，第 653 帧为 928。第 0 帧在眼口区以 447 个运动像素匹配到原片 0。粗剪在原检查区为 1263/1263 原位。

第 940 帧（31.333 秒，原片预期 1215）仍无法独立确认。另按 96×80 对嘴部、抬手处作同阈值局部检查，最优与次优误差分别为 2.89 / 3.48、3.42 / 4.34，差距均小于 1.5，保留未判。见 `supplement-940.json`。交付版与重开版该帧一致，未观察到此前连续提前一帧的问题。不能宣称逐帧全部匹配原片。

### 自动化与人工边界

| 检查 | 本轮结果 |
|---|---|
| `uv run --frozen --no-sync pytest -q -rs tests/test_reference* tests/test_register_reference.py tests/test_reopen_frames.py tests/test_theme_band.py tests/test_subtitle_style.py tests/test_visual_direction.py` | 74 passed in 10.35s |
| `uv run --frozen --no-sync pytest -q -rs` | 467 passed, 1 skipped in 33.27s。跳过默认关闭的真实 ASR 集成 |
| `uv run --frozen --no-sync ruff check` 和 `uv run --frozen --no-sync ruff format --check` | All checks passed! 187 files already formatted |
| `swiftc -typecheck scripts/match_reference_fonts.swift` | 通过 |

试验期保留了不合法的导演字段被拒、首次 DRP 审计被拦、分组试渲不匹配等记录。最终任务经本机 worker 交付，独立模型看抽帧后建议保留。模型没有连续观看、复听或核实原字体。样片标注和选字需要人工判断，测试中有保存本次独立工程及通过管理器打开副本等操作，不能计作独立无人接力验证。

Tu 已完成 `0be4692` 专项复审。后续按[集成清单](integration.md)准备新口播、独立拍摄原文、异源迁移、运动遮挡、授权配乐和关闭聊天后的无人值守验证。整链审查及合并授权另行处理。
