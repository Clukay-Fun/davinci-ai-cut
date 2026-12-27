# 阶段 B 集成清单

2026-12-27 · Tu 已完成重点集成审查 · [本片人工 4/4，正式产品 0/12](acceptance.md) · [12 项判据](../phase-a/acceptance.md)

Tu 已批准[第 02 项参考样片风格迁移](../phase-a/acceptance.md#02-参考样片风格迁移)，替换[原清单中的自主设计判据](https://github.com/Clukay-Fun/davinci-ai-cut/blob/9188250fec76a6bccda201a45d2d84d4e2d415b5/docs/v2/phase-b/integration.md#新片验证准备)。本次只修订规范，等待文档复审及新片实证。

## 依赖与范围

下列 11 个 PR 在 GitHub 上均开放、未合并，仅 #18 为 Draft。从 #10 起，每行 Base 指向上一行 Head，已核对分支、提交及祖先关系。表中 #20 固定到 Tu 专项复审的源码提交，后续基准归档和本次规范变更均只更新文档及清单。未授权合并或更改 main。

| PR | Base | 分支及核对提交 | 模块 | 已有证据和待查项 |
|---|---|---|---|---|
| [#9](https://github.com/Clukay-Fun/davinci-ai-cut/pull/9) | main | `docs/v2-phase-b` [8770d404c](https://github.com/Clukay-Fun/davinci-ai-cut/commit/8770d404cb881c9edc5986c845a7689c5087c7b0) | 阶段 B 规则 | [实施与隔离](README.md)已入分支，核对四层职责和许可范围 |
| [#10](https://github.com/Clukay-Fun/davinci-ai-cut/pull/10) | #9 | `feat/edit_orchestrator` [3cd857b93](https://github.com/Clukay-Fun/davinci-ai-cut/commit/3cd857b93f75905cb6b3c6e39c13698f06b376a0) | 16-A 安全控制 | [原生写入、渲染及恢复](16-a.md)开发侧通过，复核工程身份、串行锁和幂等 |
| [#11](https://github.com/Clukay-Fun/davinci-ai-cut/pull/11) | #10 | `feat/subtitle_style` [ba8aa41bf](https://github.com/Clukay-Fun/davinci-ai-cut/commit/ba8aa41bfe11752b2c7a9d2ec9d1b5f151fc5d61) | 12 原生字幕 | [Text+、重开改色](12.md)已实测，本片动态通过，新稿混排与同步待验 |
| [#12](https://github.com/Clukay-Fun/davinci-ai-cut/pull/12) | #11 | `feat/color_grade` [48bba1ec3](https://github.com/Clukay-Fun/davinci-ai-cut/commit/48bba1ec3ca312c6b978dcee402b538f732c72bf) | 09 调色 | [逐段 CDL 和旁路](09.md)已实测，待新光线下独立调整 |
| [#13](https://github.com/Clukay-Fun/davinci-ai-cut/pull/13) | #12 | `feat/smart_reframe` [489be25fe](https://github.com/Clukay-Fun/davinci-ai-cut/commit/489be25fe5a89c41db7811c385cbe93d8fb38783) | 11 构图 | [推近、复位与字幕联调](11.md)已实测，待移动主体和新机位 |
| [#14](https://github.com/Clukay-Fun/davinci-ai-cut/pull/14) | #13 | `feat/portrait_enhance` [380b8c653](https://github.com/Clukay-Fun/davinci-ai-cut/commit/380b8c6531dea0bb59c0e414f1d9b1a1ed6750bd) | 10 人像 | [三项分层与重开](10.md)已实测，本片肤色通过，待动态遮挡 |
| [#15](https://github.com/Clukay-Fun/davinci-ai-cut/pull/15) | #14 | `feat/visual_insert` [14762a358](https://github.com/Clukay-Fun/davinci-ai-cut/commit/14762a35800b9f8f6c48836904ffb3f1fc94690a) | 13 图卡与插图 | [原文标题、替换和省略](13.md)已实测，待新片必要性和授权 |
| [#16](https://github.com/Clukay-Fun/davinci-ai-cut/pull/16) | #15 | `feat/motion_effects` [e4432bbad](https://github.com/Clukay-Fun/davinci-ai-cut/commit/e4432bbad60ac6274f48ba3162dd39a44bdeb60a) | 14 动效 | [转场、余量和片尾](14.md)已实测，待新片连续观感及旁路 |
| [#17](https://github.com/Clukay-Fun/davinci-ai-cut/pull/17) | #16 | `feat/audio_mix` [a78b02e14](https://github.com/Clukay-Fun/davinci-ai-cut/commit/a78b02e14c7b721761948b75bd292528631ce254) | 15 混音 | [校准音双预览与分轨重渲](15.md)已实测，待授权音乐和听审 |
| [#18](https://github.com/Clukay-Fun/davinci-ai-cut/pull/18) | #17 | `feat/edit_orchestrator_unattended` [4c58540b1](https://github.com/Clukay-Fun/davinci-ai-cut/commit/4c58540b122262d905cd64427995d4fd65e089f9) | 16-B 后台任务 | [调度、审片与修订](16-b.md)已有历史片交付。**Draft**，缺新片关闭聊天实证 |
| [#20](https://github.com/Clukay-Fun/davinci-ai-cut/pull/20) | #18 | `feat/visual_direction` [0be4692f2](https://github.com/Clukay-Fun/davinci-ai-cut/commit/0be4692f2e481a96725f1c998bffccad0506fc6e) | 参考样片模式 | [本片通过并冻结](reference-calibration.md)，Tu 已专项复审，待异源迁移 |

**排除 [#19](https://github.com/Clukay-Fun/davinci-ai-cut/pull/19)**。已关闭、未合并。#20 直接以 #18 为基线。历史含 `c407616`、`38f6342`，[`54537e7`](https://github.com/Clukay-Fun/davinci-ai-cut/commit/54537e7a38e54ca30e53bf89f0aa40fcaa5ecbf1) 已移除审阅中心。最终树无页面、包、测试、命令或交付登记。保留 [AI 独立审片](../../../src/davinci_ai_cut/edit_orchestrator/review.py)、自动质检和[定点修订](../../../src/davinci_ai_cut/edit_orchestrator/revision.py)。不要单独集成 #19 或用其中间提交作为交付树。

## 组合代码树

- [main 至复审版本的净差异](https://github.com/Clukay-Fun/davinci-ai-cut/compare/9c364cb126107e0a3d48cf3d50f9f081d72b9442...0be4692f2e481a96725f1c998bffccad0506fc6e)覆盖 26 个提交、123 个文件，其中 `src` 69 个、测试 24 个。归档前源码目录 `src` 的 Git 树为 `0a6ae23cd64787d9defa4682ca1ba0aee5f436e6`。审查时先看各层相对直接上游的变化，再看合计差异，避免重复计数。
- 旧源码仅 [cli.py](../../../src/davinci_ai_cut/cli.py) 注册 V2 入口并更新说明。V1 模块 01–08、common、既有测试、依赖和锁文件未变。重点查 [输入与主流绑定](../../../src/davinci_ai_cut/edit_orchestrator/intake.py)、[模型权限](../../../src/davinci_ai_cut/edit_orchestrator/model.py)、[任务恢复](../../../src/davinci_ai_cut/edit_orchestrator/worker.py)、[组合执行](../../../src/davinci_ai_cut/edit_orchestrator/sequence.py)和 [DRP 时序](../../../src/davinci_ai_cut/edit_orchestrator/drp_timing.py)。
- 本机组合树全量 pytest 467 通过、1 跳过（真实 ASR 默认关闭），Ruff 检查和格式通过。复用已验证的 Resolve Free 21.2.2 [重开证据](reference-calibration.md#偏帧保护)。交付与重开解码一致。第 940 帧仍缺唯一源帧证明，其他归档版本另验。
- [Tu 组合审查](https://github.com/Clukay-Fun/davinci-ai-cut/pull/20#pullrequestreview-6520492405)核对到归档提交 `9188250`，相对 main 为 27 个提交、124 个净变更文件。集成结构与重点代码通过审查，未做逐行审计。按 [16-B 专项意见](https://github.com/Clukay-Fun/davinci-ai-cut/pull/18#pullrequestreview-6520492564)保留 Draft。待新片实证和合并授权，当前不合并。父分支如有变动，须复核后继差异和组合回归。

## 新片验证准备

以下材料尚未提供。保留缺项，禁止用历史片、转写反推的原文或校准音顶替。

1. **新口播与独立原文**。提供原片和拍摄前定稿的本机路径，说明对应关系。覆盖多剪口、金额、中英混排、真实改口或漏读。新片与参考片应覆盖不同原文、素材、人物及拍摄条件，记录光线、机位和时长差异。另备正脸、移动、转头、遮挡和重新露面的连续画面，可与新口播合用。
2. **授权素材**。提供本地配乐、需验证的音效和插图，以及来源、允许使用的范围。按[音源](15.md)与[图源](13.md)登记。无授权不使用，不从参考片拆取。

| 复核顺序 | 新任务须留的证据 |
|---|---|
| 接管前 | 核对用户明确指定的样片、来源和 Style Profile。连同新原片、独立原文、许可清单，由[正式入口](16-b.md#启动与查询)提交至全新目录。Mac 运行、登录、解锁，核对必要权限、网络、字体、模型及版本，不预建当期工程 |
| 接管至交付 | 记录任务 ID、接管与实际关闭发起聊天的时间。核实独立调用导演及审片、自动建工程、渲染、最多两轮修订、回退与交付。记录等待、恢复、降级及接力次数。正常任务须为零，提交进程退出不能代替关闭聊天 |
| 第 02 项迁移 | 按[七项条件](../phase-a/acceptance.md#02-参考样片风格迁移)逐条留证。比对 Style Profile、当期导演计划和实际成片，记录局部判断、无法复刻或不宜采用的原因。核对新事实、当期字幕时间、素材许可与新人物肤色，不得照搬参考片。用户对照新片确认风格、准确性、自然度，另查原生工程可编辑性 |
| 画面与声音 | 对照新片原文、主流、剪口和原声。分别查三项人像静态、动态和重开。比较纯口播和授权混音的增益、闪避、峰值、同步与用户听感 |
| 交付后 | 核对两版 MP4、可编辑 DRP、关联素材、字体、Profile 与简报。另名副本修改文字、调色、构图、图层、剪口及分轨音量后重渲，核对邻接和未改区间、输入指纹。保存独立审片、修订和最终人工判定 |

新片按[正式矩阵](acceptance.md#正式产品验收)逐项登记。第 02 项当前待验，`reference-02/precision` 人工 4/4 仅为视觉基准。其余 11 项继续按原标准独立判定。
