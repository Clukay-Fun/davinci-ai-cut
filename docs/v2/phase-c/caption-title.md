# 阶段 C · B 字幕局部修复与独立锁题

依据 [Tu 对 #22 的审查](https://github.com/Clukay-Fun/davinci-ai-cut/pull/22#pullrequestreview-6520883353)，基于 `740d363` 开发。沿用 [A 的应有清单与交付门禁](quality-gate.md)。当前 F01 新任务仍被阻断，产品验收 0/12。此处仅发布脱敏汇总。

## 输入、计划与回读

```sh
uv run --frozen --no-sync davinci-ai-cut v2 start \
  --inputs "$V1_INPUTS" --style-profile "$PROFILE" --title-file "$TITLE" \
  --allow-model "$NEW_JOB"
```

也可用 `--video`、`--script` 和本机模型取代 `--inputs`。正文只含口播。示例为正式入口说明，模型权限及设备要求仍适用。

- 新任务用 `reference.2`。独立标题为不超过 4096 字节的一至两行 UTF-8 文件，允许 BOM 和一个末尾 LF/CRLF。仅去除文件封装，保留原字、数字、空格、标点和指定断行。禁止标题与正文指向同一文件。标题内容与角色、原始字节数、SHA-256 绑定。路径留在任务配置内。指定时强制标题存在，由本机按样片排版，导演不能替换文字。沿用 1080×1920 竖屏及已核实常驻标题样式的限制。无法安全排印时停止，不回落到自动改写。未指定时才允许按当期正文自动取材。旧自由偏好仍按 A 处理。
- 导演前分别比对正文和保留段口播中可比较的金额、日期、主体关系与否定。明确矛盾写入 `quality.json` 的 `title_intake` 阶段并阻断。规则仅覆盖可识别表达，未命中不证明事实正确。
- Edit Plan 2.9 的 `intent.protocol` 绑定清单摘要和无路径的标题来源。恢复及执行重建任务输入，交付复查最终选中版本。原有 `reference.1` 和 2.8 仍走原有路径，不升级旧工程。
- 字幕逐次绑定原文字位、保留段和 token。按分句隔离争议，可靠邻句保留动态，局部有可靠边界的普通争议可静态显示原字。只有有限同音组合、可靠相邻锚点及非事实语境等条件同时成立才可记为提醒。金额、日期、否定、主体关系冲突保留缺口和诊断。重复词按出现位置核对。不得跨删除区拼接，连续合页须满足同一保留段等条件，分页只能用已核实的发音边界。
- 每页至多两行，保护数值、单位和否定短语。普通分页字号下限取 `max(0.086, round(0.8 × 样式字号, 6))`。估宽不能证明像素安全。仅签名匹配的完整参考句可以复用对应视觉分组，当期时间仍取自当期口播。证据不足保留遗漏或停止，不捏造时间。
- 由清单与样式独立生成 `expected-pages.srt` 用于抽检，保留原 V1 SRT。原生字幕和独立标题轨使用可编辑 Text+。检查 Lua 回读的 `pageText`、`themeText`，按顺序和 UTF-8 字节长度解析内容边界。发布检查将对象与画面证据记入 `object-evidence.json`。计划关联与实帧确认分列，缺证不补分。H、U 阻断条件及修订上限不变。

## F01 只读输入与新工程实测

用独立标题分件、正文、冻结 V1 产物和样式规范建立新任务。复用历史导演的非标题选择，移除原模型标题，走本机确定性编译和实际原生执行。没有重新调用 ASR、导演或审片模型。离线调用门禁时将独立审片标为未执行。未发布交付清单，未做关聊或人工视听验收。

| 指标 | F01 原版按 A 回放 | B 新任务 |
|---|---:|---:|
| 22 条对齐候选中未关联条数 | 12 | 1 |
| 字幕对象 | 7 | 19 页，16 动态、3 静态 |
| 最小 Text+ 字号 | 约 0.0384 | 0.120 |
| 原文字位 T | 82/179 | 170/179 |
| 保留口播词元 A | 78/217 | 167/217 |
| 规则事实组 F | 3/27 | 16/27 |
| 稳定画面确认页数 | 3/7 | 9/19 |
| 实帧 T、A、F 的分子 | 15、15、0 | 54、52、0 |
| 指定标题 | 不一致 | 独立双行，逐字一致 |
| 人像 | 0 对象 | 仍为 0，未实施 C |
| 判定 | 阻断 | 阻断 |

- 11 条原遗漏恢复关联，两处相邻候选合页。剩余一处否定冲突继续隔离。口播仍有 4 个缺失、46 个待核，其中 43 个未配对。事实组仍有 9 个缺失、2 个待核。未减少分母。
- Resolve Free 实际渲染 1442 帧，原生写入、渲染、备份回执包含文字。导出 DRP 的预览时间线中，26 个正文、22 个强调及 2 个标题 Text+ 节点的序列化文字全部匹配。原生回读与文件解析分别核对。
- 抽样安全区、同帧人脸覆盖各 19/19，截断检查覆盖 13/19。有 1 处安全区提示，复核提示帧及后续完整态未见画面边缘截断。保留提示及 4 个完整停留偏短提醒。10 页缺稳定画面确证，不算通过。
- 已关闭当前测试工程。另名 DRP 副本校验一致，项目管理器导入时文件窗口超时，尚无恢复工程的身份回执和无修改重渲染证据。不以导出文件解析代替重开。
- F01 392/392、B01 287/287 归档 SHA-256 通过。两套旧 2.8 计划重新校验一致。B01 用新版字幕路径只读重算，20/20 页时间与图层保持一致，未重渲历史样片。
- 仍依赖 C 补齐异源人像适配和逐层成像证明。对象补建与扩展修订留在 D。本轮未改变两者。

## 改动与回归入口

| 目录 | 文件 |
|---|---|
| [edit_orchestrator](../../../src/davinci_ai_cut/edit_orchestrator) | `__main__.py`、`intake.py`、`locked_title.py`、`protocol.py`、`director.py`、`visual.py`、`sequence.py`、`driver.py`、`headline.lua`、`worker.py`、`review.py`、`coverage.py`、`quality.py`、`quality_evidence.py` |
| [subtitle_style](../../../src/davinci_ai_cut/subtitle_style) | `local.py`、`breaks.py`、`captions.lua` |
| [tests](../../../tests) | `test_caption_title_protocol.py`、`test_local_captions.py`、`test_locked_title.py`、`test_page_coverage.py` |
| [docs/v2](..) | `phase-c/caption-title.md`、`manifest.sha256` |

```bash
uv run --frozen --no-sync pytest -q tests/test_{caption_title_protocol,local_captions,locked_title,page_coverage,quality_gate,quality_coverage,edit_orchestrator,unattended,reference_direction,visual_direction,subtitle_style}.py
uv run --frozen --no-sync pytest -q -rs
uv run --frozen --no-sync ruff check
uv run --frozen --no-sync ruff format --check
(cd docs/v2 && shasum -a 256 -c manifest.sha256)
git diff --cached --check
```

定向 225 通过。全量 610 通过、1 跳过，跳过项为默认关闭的真实 ASR 模型集成。Ruff 和格式通过。测试中的构造回执只验证控制流，真实工程核查范围见上。
