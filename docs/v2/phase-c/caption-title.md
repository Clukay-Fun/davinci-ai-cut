# 阶段 C · B 字幕局部修复与独立锁题

依据 [Tu 对 #22 的审查](https://github.com/Clukay-Fun/davinci-ai-cut/pull/22#pullrequestreview-6520883353)，基于 `740d363` 开发。沿用 [A 的应有清单与交付门禁](quality-gate.md)。当前 F01 新任务仍被阻断，产品验收 0/12。此处仅发布脱敏汇总。

## 输入、计划与回读

```sh
uv run --frozen --no-sync davinci-ai-cut v2 start \
  --inputs "$V1_INPUTS" --style-profile "$PROFILE" --title-file "$TITLE" \
  --allow-model "$NEW_JOB"
```

也可用 `--video`、`--script` 和本机模型取代 `--inputs`。正文提供拍摄文案作为校对参考，标题另件输入。示例为正式入口说明，模型权限及设备要求仍适用。

- 新任务用 `reference.2`。独立标题为不超过 4096 字节的一至两行 UTF-8 文件，允许 BOM 和一个末尾 LF/CRLF。仅去除文件封装，保留原字、数字、空格、标点和指定断行。禁止标题与正文指向同一文件。标题内容与角色、原始字节数、SHA-256 绑定。路径留在任务配置内。指定时强制标题存在，由本机按样片排版，导演不能替换文字。沿用 1080×1920 竖屏及已核实常驻标题样式的限制。无法安全排印时停止，不回落到自动改写。未指定时才允许按当期正文自动取材。旧自由偏好仍按 A 处理。
- 导演前分别比对正文和保留段口播中可比较的金额、日期、主体关系与否定。明确矛盾写入 `quality.json` 的 `title_intake` 阶段并阻断。规则仅覆盖可识别表达，未命中不证明事实正确。
- Edit Plan 2.9 的 `intent.protocol` 绑定清单摘要和无路径的标题来源。恢复及执行重建任务输入，交付复查最终选中版本。原有 `reference.1` 和 2.8 仍走原有路径，不升级旧工程。
- 每页至多两行，保护数值、单位和否定短语。普通分页字号下限取 `max(0.086, round(0.8 × 样式字号, 6))`。估宽不能证明像素安全。仅签名匹配的完整参考句可以复用对应视觉分组，当期时间仍取自当期口播。证据不足保留遗漏或停止，不捏造时间。
- 由清单与样式独立生成 `expected-pages.srt` 用于抽检，保留原 V1 SRT。原生字幕和独立标题轨使用可编辑 Text+。检查 Lua 回读的 `pageText`、`themeText`，按顺序和 UTF-8 字节长度解析内容边界。发布检查将对象与画面证据记入 `object-evidence.json`。计划关联与实帧确认分列，缺证不补分。H、U 阻断条件及修订上限不变。

## 保留口播优先

[Tu 对 #23 的 P1 审查](https://github.com/Clukay-Fun/davinci-ai-cut/pull/23#pullrequestreview-6521066532) 指出，旧版只从原稿对齐候选生成字幕，开场、插入语、改口和被隔离的否定句可能没有对象。旧版的候选恢复数不能衡量口播完整性。本次修订调整 V2 新任务的字幕来源和核验口径。V1 仍负责生成原始对齐、差异报告和可选 SRT。

1. 准入配置及 Edit Plan 2.9 的 `intent.protocol` 增加 `caption_source=retained_speech.1`，清单摘要绑定这次选择。已有 2.8 和无此字段的 2.9 任务仍按原协议重建、核对或恢复。
2. 导演运行前，`coverage.build_content` 和 `retained.freeze` 从整份转录按 TimelineMap 保留段逐次取词。原稿对齐为空也可以生成。每次出现都保留词元号、原始识别文字、原片和剪后坐标、段号、时间可靠性、原稿支持、差异及待听标记。`requirements.json` 的 `content.speech` 记录连续口播、未知区间、事实命中、跨段限定语、原稿对应位置和分句提示。RMS 只作声学边界和缺证提示。无可靠尾界、回退锚点和未覆盖有声区保留诊断。
3. `spoken.pages` 根据实际发音起点、同段下个锚点和可核的声学尾界分页。禁止跨删除区及插值造词。按语义、停顿、两行容量和字号下限选择分页。不可排印的保护词单独留缺，阻断交付，不吞掉相邻可读内容。旧样片视觉分组必须在完整词元、分段及文本签名匹配后才能复用。导演、原生编译、抽检和交付定位都使用口播页。普通口播页的 `span` 为原始词元编号半开区间，`origin` 为清单中的连续段编号，逐次身份以 `token_ids` 为准。历史配准页保留原有坐标。
4. 原稿仅供校对。保留稿外发音、改口和重复出现，整句未说的内容不补入。仅复用相同完整数词的已校验数字写法。有限同音或近音拼写建议依赖局部锚点及上下文，保留原识别、建议字和待听状态。普通替换采用口播候选。等义否定保留实际措辞，极性、条件、金额、日期及主体冲突继续拦截。剪口两侧的否定与动作仅关联复听，不复制用词或延长字幕。
5. `quality.evaluate` 将 A 的全部保留词元、未知区间和 F 的受保护口播作为主要依据。A 的 `associated` 是有对应页的词元，`matched` 是其中有参照支持且未挂起的子集，`unverified` 仍待复核，`unmatched` 表示缺页。`unpaired` 只说明与原稿未配对，可与已上页重叠。实帧关联另报 `observed.A.associated`。T 仅作原稿诊断，不参与放行。F 按当期口播规则逐次统计，和旧版原稿事实数不可直接比较。完整态 OCR 不能代替听审。缺页或身份不符为 H，未核语音、事实、锚点或实帧证据为 U，均阻断正常交付，模型的保留意见无权放行。

## F01 新工程诊断结果

用只读归档中的 V1 转录、剪口映射、分件标题、正文和样式规范，在独立新工程重放历史非标题选择。未重跑 ASR、导演或审片模型。由正式本机执行器完成粗剪对照、原生写入、实际渲染和备份。另行执行视频检查和离线门禁，审片状态为未执行。无正式交付、关聊测试或人工验收。

| 实测 | #23 首轮 `6b3fa6a` | 本轮口播模式 |
|---|---:|---:|
| 字幕页数 | 19 | 25，9 动态、16 静态 |
| 计划逐次关联的保留词元 | 170/217 | 217/217 |
| 尚未关联的保留词元 | 47 | 0 |
| 原稿未配对词元中已关联 | 0/43 | 43/43 |
| 首条字幕起点 | 5.10 秒 | 第 8 帧，约 0.267 秒 |
| 最低 Text+ 字号 | 0.120 | 0.120 |
| 原稿字位 T | 170/179 | 171/179，仅诊断 |
| 通过严格稳定画面核对 | 9/19 页 | 17/25 页 |
| 独立标题 | 逐字相符 | 逐字相符 |
| 门禁 | 阻断 | 阻断，证据不足 |

- 本轮 A 计划已关联 217 个词元，其中 118 个有参照支持且无挂起标记，99 个待复核。旧口径 167 是匹配数，和逐次对象关联数不同。新 F 的 34 次规则命中均待独立复听，可能包含同一事实中的多个词。本轮没有为事实设置自动确认或人工绕过入口。未发现无锚声学区间，仍不能排除 ASR 漏识。
- 原片片段与诊断版音频核听支持开场两笔金额、中段结果连接语和末尾否定表达。开场和插入语已生成字幕，稿中未说出的设问部分没有补入。短插句的方位词、衔接处语气词及三处辅助拼写候选仍需人工核听。结尾限定语和动作分属两个保留段，前页仅 11 帧，中间间隔 8 帧。后页单独观看有语义风险，保留连续复核阻断。未认定 ASR 或开发侧听取等同于用户确认。
- Resolve Free 渲染 1442 帧。原生应用、物化、渲染及备份四份回执的正文和标题逐字匹配。导出 DRP 中 41 个 Text+ 节点文字及媒体时间核对通过。标题两行各有 1442 帧区域证据。粗剪、本轮、上轮及冻结失败版的解码 PCM SHA-256 一致。另名重开和无修改重渲仍待验。
- 字幕 29 层完整态区间均检出画面变化，最短完整态 7 帧。逐页抽看 25 个代表帧均有可读字幕。安全区与人脸同帧检查各覆盖 25/25，截断检查覆盖 22/25。复看安全区提示及疑似截断的两个报警帧均可见完整文字。保留两项报警。严格独立画面核对仅证实 124/217 个词元的页面关联，其余 93 个分布于 8 页，仍缺稳定画面证据。未下调原门禁。
- SHA-256 复核 F01 392/392、B01 287/287。旧 2.8 与首轮 2.9 计划按原协议验证。B01 新路径只读重算 20/20 页时间与图层一致。历史成片未重渲。原片、原文、逐次清单、实测画面与工程仅在本机。提交 B 时尚未启动的[当期视觉迁移](visual-transfer.md)及[受限修订](repair-loop.md)现已有独立实机记录，未解决项见[收口清单](overview.md)。正式产品验收 0/12。

首轮 B 的 [实测记录及重开失败现场说明](https://github.com/Clukay-Fun/davinci-ai-cut/blob/6b3fa6aecfe94c26e0bd2130902f895b2900b293/docs/v2/phase-c/caption-title.md) 保留在原提交。

## 本 PR 改动与回归入口

| 目录 | 文件 |
|---|---|
| [edit_orchestrator](../../../src/davinci_ai_cut/edit_orchestrator) | `__main__.py`、`intake.py`、`locked_title.py`、`protocol.py`、`director.py`、`visual.py`、`sequence.py`、`driver.py`、`headline.lua`、`worker.py`、`review.py`、`coverage.py`、`quality.py`、`quality_evidence.py`、`retained.py`、`handoff.py` |
| [subtitle_style](../../../src/davinci_ai_cut/subtitle_style) | `local.py`、`spoken.py`、`breaks.py`、`captions.lua` |
| [tests](../../../tests) | `test_caption_title_protocol.py`、`test_local_captions.py`、`test_locked_title.py`、`test_page_coverage.py`、`test_retained_speech.py` |
| [docs/v2](..) | `phase-c/caption-title.md`、`manifest.sha256` |

```bash
uv run --frozen --no-sync pytest -q tests/test_{retained_speech,caption_title_protocol,local_captions,locked_title,page_coverage,quality_gate,quality_coverage,edit_orchestrator,unattended,reference_direction,visual_direction,subtitle_style}.py
uv run --frozen --no-sync pytest -q -rs
uv run --frozen --no-sync ruff check
uv run --frozen --no-sync ruff format --check
(cd docs/v2 && shasum -a 256 -c manifest.sha256)
git diff --cached --check
```

定向 246 通过。全量 631 通过、1 跳过，跳过项为默认关闭的真实 ASR 模型集成。Ruff 和格式通过。测试中的构造回执只验证控制流，真实工程核查范围见上。
