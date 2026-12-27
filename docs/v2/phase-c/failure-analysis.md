# F01 失败分析

[阶段 C 索引与本机证据编号](README.md) · [整改设计](remediation-plan.md) · [回归标准](regression-plan.md)

以下定位针对 [e4435ab](https://github.com/Clukay-Fun/davinci-ai-cut/commit/e4435abd3d35854337fbe974aa8590347c8c1cfa)。源码链接固定在本次文档分支所继承的代码树。文中模块路径均相对 [src/davinci_ai_cut](../../../src/davinci_ai_cut)。只核对现存数据和代码，没有改动任务、再识别或重渲染。

## 从交付结果倒查

| 比较项 | 已冻结 B01 | 失败样本 F01 | 结论 |
|---|---|---|---|
| 对齐与字幕 | 20 个计划对象，无行级警告 | 22 条对齐字幕，4 条合成 1 条，6 条单独保留，12 条整组省略 | 7 个计划对象、8 个文字层与原生回执数量吻合。遗漏发生在编译阶段。 |
| 正文字号 | 26 层的 Text+ Size 均为 0.120 | 开头 0.038407，约为基准的 32% | 原生参数比例不能直接当作像素高度比。实渲抽查与审片均发现过小。 |
| 标题 | 同源同稿绑定标题行 | 指定标题只进入偏好，实际两行取自其他正文片段 | 受限导演作了内容替换，标题写入链执行了该选择。 |
| 人物 | 有固定构图校准、5 项调色和 6 项人像动作 | 6 项调色，无固定构图校准、无人像动作 | 两片的动作数不能作为风格相似度。需独立核实提亮、均肤和柔化。 |
| 审片 | 历史人工确认限定该片 | 独立审片提出两项技术问题，修订选择保留 | 未执行补建或重渲，质量验收失败。 |

## P1-01 字幕完整性与排版

**E01–E04 记录了以下调用过程。**

1. [worker.run](../../../src/davinci_ai_cut/edit_orchestrator/worker.py#L290) → [intake.prepare](../../../src/davinci_ai_cut/edit_orchestrator/intake.py#L76) → V1 的转写、停顿、粗剪和对齐公开命令。[align_script](../../../src/davinci_ai_cut/subtitle_align/align.py#L125) 按匹配结果、停顿和保留段切组。已按稿校正的字仍有差异记录。字幕结束包含估计显示余量，不能当作精确发音终点。
2. [director.material](../../../src/davinci_ai_cut/edit_orchestrator/director.py#L157) 用所有差异的行号标记待核，未按风险或 `corrected_from_script` 区分。[director.translate](../../../src/davinci_ai_cut/edit_orchestrator/director.py#L207) 先构建字幕以核对布局和引用。正式执行由 [store.submit](../../../src/davinci_ai_cut/edit_orchestrator/store.py#L111) → [sequence.compose](../../../src/davinci_ai_cut/edit_orchestrator/sequence.py#L10) → [captions.design / layout](../../../src/davinci_ai_cut/subtitle_style/captions.py#L196) 再从输入编译。
3. `layout` 按原稿换行分组，任一有行号的差异都会让整行进入 [\_review_line](../../../src/davinci_ai_cut/subtitle_style/captions.py#L69)。同一行可能包含多个句子。跨保留段、首末证据不全、间隔超限等使整行返回空，调用方写入 `omitted` 后跳过。F01 两处普通同音差异已经按稿校正，另一处涉及否定表达。三行均跨保留段，合计 12 条对齐字幕没有进入计划。否定表达存在反义风险，不能直接恢复含义残缺的候选字幕。
4. 可保留的待核长行走整行静态显示，4 条被合成 39 字单行，未进入常规 [\_adapt](../../../src/davinci_ai_cut/subtitle_style/captions.py#L97) 换行适配。[\_rows](../../../src/davinci_ai_cut/subtitle_style/captions.py#L137) 按现有换行估宽压缩，计算值略高于 0.038 的拒绝线，故被放行。另有正常断句将双字动词切到两个字幕对象中。
5. [captions.lua](../../../src/davinci_ai_cut/subtitle_style/captions.lua#L233) 对计划内的图层、门控、文字及逐字状态回读。计划外的整段在执行时没有对象。无行号的额外口播只记为 `review_audio`，包含一段与指定标题相近的开场转写。该段是否也应作为对白需要复听，不据此重写独立原文。

**影响范围。** 含多句的段落、同音误识、真实改口、跨剪口长段和关键否定句都可能触发。现有证据能确认 V2 扩大了局部差异，无法只凭 ASR 断言说话人读错或音频被误剪。V1 的原始候选和差异记录均保留。

## P1-02 用户指定标题

**证据 E01、E03。** [configure_parser](../../../src/davinci_ai_cut/edit_orchestrator/__main__.py#L14) → [intake.options / snapshot](../../../src/davinci_ai_cut/edit_orchestrator/intake.py#L143) → `director.direct / material` → [visual.reference_layout / direct_art / compile_art / resolve_rows](../../../src/davinci_ai_cut/edit_orchestrator/visual.py#L88) → [cards.quote](../../../src/davinci_ai_cut/visual_insert/cards.py#L15) → `visual.apply` → [headline.lua](../../../src/davinci_ai_cut/edit_orchestrator/headline.lua#L159)。

提交时依据用户确认把首行与口播正文分开，但只通过 `preferences` 传递标题。`require_title` 只要求存在标题。不同稿件的标题片段须引用非争议字幕。两处金额各自有数值等价证据，却因同一行其他文字存在差异而被一并排除。导演另取正文词组，Lua 验证了计划里的字，未与独立标题核对。所有独立题目、未在正文逐字出现的题目和含局部争议的题目都受影响。

## P1-03 跨素材视觉及人像迁移

**证据 E01、E03。** [intake.reference](../../../src/davinci_ai_cut/edit_orchestrator/intake.py#L132) → [profile.load_profile](../../../src/davinci_ai_cut/reference_style/profile.py#L154) → [calibration.projection / bind](../../../src/davinci_ai_cut/reference_style/calibration.py#L79)。原片指纹不同会正确移除旧片构图、色彩和人像校准，异源异稿也不复用旧标题行及逐词进度。排印参数仍在。风险出现在此后的新片适配。

- [grade.measure / analyze](../../../src/davinci_ai_cut/color_grade/grade.py#L16) → `director.material` 提供缩略画面统计及有限样帧，缺少当期局部皮肤测量。导演选择轻度全局校色，返回空人像请求。没有触发跟踪失败分支。
- `director.translate` 只在有同源配准时调用 `calibration.bind`。[sequence.compose](../../../src/davinci_ai_cut/edit_orchestrator/sequence.py#L62) 才调用 [track.frames / locate](../../../src/davinci_ai_cut/smart_reframe/track.py#L13) 和 [plan.build / track](../../../src/davinci_ai_cut/portrait_enhance/plan.py#L16)。本片计划有 250 个非空脸框，与准入抽样分属不同坐标和时间范围。非空框不能证明遮挡或跟踪稳定。人物框宽中位数约 23.64%，基准投影约 25.89%。执行器还依赖已有字幕的首末编号确定人像区间，缺字幕会连带限制补建。
- `sequence.enrich` → [portraitLayer](../../../src/davinci_ai_cut/portrait_enhance/native.lua#L2) 的局部提亮参数与有无裁切关联。[sequence.readback / preview](../../../src/davinci_ai_cut/edit_orchestrator/sequence.py#L155) 对计划内效果进行组合检查。常规 2.8 交付没有逐层旁路实测。[compare_portrait](../../../src/davinci_ai_cut/portrait_enhance/check.py#L105) 的单效果对照以帧号为键，直接复用于重叠效果可能覆盖同帧其他层的证据。

因此，换原片时保留指纹隔离是必要的。现有程序未完成从当期测量到独立原生参数再到实渲验证的全过程。锁定机位限制随时间推拉，不能据此推断固定适配已经完成。

## P1-04 审片与修订

**证据 E03、E04。** [review.sample / inspect](../../../src/davinci_ai_cut/edit_orchestrator/review.py#L52) 先运行技术检查，给模型的材料有全文、参考参数、已生成对象和 13 张抽帧，缺少完整对齐时间表、未生成对象清单和技术覆盖报告。后者在模型返回后才并入记录。发现项必须引用可见帧和已有对象，缺失对象无法直接成为修订目标。22 条候选中，字幕定位及安全区仅检查 6 条，截断检查仅 3 条。覆盖不足与确认截断须分开记录。

[revision.propose / apply](../../../src/davinci_ai_cut/edit_orchestrator/revision.py#L68) 只允许单对象动作，禁止改待复核句和全局标题，重编后要求对象集合相同。[compare](../../../src/davinci_ai_cut/edit_orchestrator/revision.py#L189) 依赖时间区间以外的对照，无法直接处理全片标题。首轮建议修订字号和跨句断词，既有动作无法安全重排或补建。模型判断单独放大会产生布局和事实截断风险，实际返回 `keep`。未进行修改或第二次渲染。

## P1-05 交付判定

**证据 E02–E06。** [driver.advance](../../../src/davinci_ai_cut/edit_orchestrator/driver.py#L383) 核对已计划的原生状态、画面与备份。工程阶段 `verified` 仍记录重开未测。[review.blocked / finish](../../../src/davinci_ai_cut/edit_orchestrator/review.py#L176) 仅对模型的 `block` 或核心发现阻断。本片两项发现均归技术问题，选择保留后返回待人工复核。类似路径还包括提案异常、回退或轮次用尽。

[worker.run](../../../src/davinci_ai_cut/edit_orchestrator/worker.py#L290) → [handoff.execution_index / audit / write_brief](../../../src/davinci_ai_cut/edit_orchestrator/handoff.py#L48) → 发布交付。现有核对能发现指纹变化，无法识别“计划本身遗漏了必要对象”。摘要仅计 `degraded`，本片只统计缺音乐，另存于 `warnings` 的三组字幕省略未计入该数字。必须以独立于导演计划的原文与有效口播清单作为检查依据。
