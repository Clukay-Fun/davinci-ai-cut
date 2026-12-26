# 任务 B · 三个候选 Skills 的静态审查与复用决策

2026-12-26 · 供 Tu 审查 · 只读研究，未安装 Skill，未执行上游脚本、示例、网页脚本或部署命令，未向第三方传输本地素材。所有复用建议均待立项。本报告不替代任务 C 的 Resolve Free 实测。

## 结论

**先选知识条目，保留原始出处，移除上游命令和自动触发条件。** 以 Agent Video Editor 的口播与复核清单为底稿，Qiyas 提供逐段创意和审片问题，Alex 补充 Resolve 操作前后的检查。三个仓库都没有交付经本机验证的 Resolve Free 控制通道。复用这些文字知识无需 Studio、MCP、付费 API、新模型或新运行时。

| 审查范围 | 原样引入 | 引入后适配 | 与其他 Skill 整合 | 仅作为知识参考 | 不采用 |
|---|---:|---:|---:|---:|---:|
| Alex | 0 | 2 | 2 | 3 | 0 |
| Qiyas | 0 | 2 | 5 | 14 | 16 |
| Agent Video Editor | 0 | 1 | 0 | 0 | 0 |
| 45 个上游 Skill 合计 | 0 | 5 | 7 | 17 | 16 |

[复用矩阵](skills-reuse-matrix.csv) 逐项列出领域、裁决、理由、风险、版本、原文件、SHA-256、固定提交链接、配套文件与脚本依赖。末尾另列 4 项“需要自研补充”的职责，未计入上游数量。“引入后适配”仅建议今后节选并改写为项目内知识条目。“整合”只取互补部分，避免多个 Skill 同时给出重复或矛盾的指令。

## 快照与复核方法

三库在审查时均可公开读取，GitHub 元数据标记为非派生仓库、未归档。校验了远端 main、提交记录、标签、发布记录和完整 Git 树。此处的真实性指账号名下确有相应公开内容。未独立验证作者身份、资历、应用效果或后续维护承诺。日期均按最近推送的 UTC 日期列示。

| 上游与根许可 | 锁定的 main SHA | 版本与活跃度 | 文件 / Skill |
|---|---|---|---:|
| [Forward-Future / Alex](https://github.com/Forward-Future/alexs-davinci-editing-skills/blob/984c321a45debcd7c207953dc3169d6992d14b15/README.md) · [MIT](https://github.com/Forward-Future/alexs-davinci-editing-skills/blob/984c321a45debcd7c207953dc3169d6992d14b15/LICENSE) | `984c321a45debcd7c207953dc3169d6992d14b15` | 10 月 29 日，2 次提交。当前 Astack_V1，旧标签及发布 v1.0.0 指向 `fc9b3b1` | 14 / 7 |
| [qiyascc / ai-skills](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/README.md) · [MIT](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/LICENSE) | `828c3760da3185e5d21b177af1df1dc9bf7b8a03` | 11 月 21 日，15 次提交集中在三天内，未见标签或发布版 | 103 / 37 |
| [kmilo93sd / agent-video-editor](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/README.md) · [MIT](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/LICENSE) | `8e32c0aff64c445ef1e2b87bc04408a34d68c973` | 10 月 4 日，4 次提交集中在同日。Skill 与插件自报 2.0.0，未见标签或发布版 | 212 / 1 |

[仓库表](evidence/skills/repositories.csv) 和 [逐文件清单](evidence/skills/files.csv) 覆盖全部 329 个 Git 文件，保留路径、模式、长度、Git blob ID、审查范围与固定链接。200 个文本文件共 23,396 行，含全部 45 份 SKILL.md、29 份参考资料、59 个脚本或模板、35 个图形片段及说明、配置、许可、资产索引。对读取的文本和 1 个 ZIP 校验了字节数及 Git 对象 ID，另算 SHA-256。128 个音频仅核对目录、Git 元数据与授权线索，未下载、试听或声称内容已核验。

[脚本逐件记录](evidence/skills/script-review.csv) 涵盖 42 个 Python 文件的静态语法树和导入项、17 个 MJS 文件的文本与导入项。脚本中命中进程调用 28 份，网络或外部加载 11 份，凭证或环境变量 6 份，删除 8 份，写入或覆盖 43 份，动态导入或执行 7 份。分类重叠。[静态行号索引](evidence/skills/static-lines.csv) 同时覆盖文档、网页和数据，包含注释及字符串。命中用于定位复审，不能证明行为已发生，未命中也不能证明安全。以下判断以相应代码和上下文为准。

## 一、Alex 的 Resolve 操作清单

[变更记录](https://github.com/Forward-Future/alexs-davinci-editing-skills/blob/984c321a45debcd7c207953dc3169d6992d14b15/CHANGELOG.md) 明确新版七项替换旧版四项及旧参考资料。原始归档 SHA-256 为 `0f2734fce88c79c7ceeec5e6cbbfbe0d73a264a922de17268816ae31dde3f608`，与仓库声明一致。[归档逐项比对](evidence/skills/archive.csv) 中 7 份技能及 1 份说明均与展开文件字节相同。每项仅四条操作建议，无脚本、素材、预设、MCP 服务或连接实现。上游明确未验证全新环境编辑。

- **适配** [edit-davinci-video](https://github.com/Forward-Future/alexs-davinci-editing-skills/blob/984c321a45debcd7c207953dc3169d6992d14b15/skills/edit-davinci-video/SKILL.md) 的同步、已有标记、独立轨道、画面覆盖与保存检查，以及 [clean-davinci-dialogue](https://github.com/Forward-Future/alexs-davinci-editing-skills/blob/984c321a45debcd7c207953dc3169d6992d14b15/skills/clean-davinci-dialogue/SKILL.md) 的干声副本、可旁路处理、真人试听和峰值复核。复用已有波形与词时序。Fairlight 中每个效果及其控制入口须分别实测，不能推定某个降噪效果在 Free 可用。
- **整合** smooth-davinci-audio-cuts 与 render-davinci-video。先检查剪口两侧可用余量，避免带回被删音节。两帧淡化仅作候选。导出前后分别检查分数帧率、音轨、时长、细节和隐私。
- **仅参考** 初剪、采访、录屏。禁止重做 V1 口误删改。多机位逐剪口换角度、录屏 Crop 全零只适合各自场景。未经请求不改快捷键、正式工程或发布文件。

## 二、Qiyas 的导演、视觉和质检工具

37 项中有 25 项与视频、图像或房产展示相关，8 项涉及广告业务，4 项涉及金融交易。随附 41 个 Python 文件、2 个 MJS 文件。文本中的应用菜单、操作提示与脚本能力分开判断。不同脚本分别涉及 Python、FFmpeg、FFprobe、NumPy、Pillow、OpenCV、可选 OCR 或转写，另有 Node 和 Canvas 渲染链，详见逐项矩阵。视频知识本身没有必须开通的 MCP 或 Studio 服务。

**值得保留的部分。** 适配 [reels-edit-director](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/reels-edit-director/SKILL.md#L14-L38) 的段落目的、诊断、版式和计划骨架。7 份引用文档及 2 份示例用于提出选择理由。平台规格、授权指引、字体与安全区数值使用前需按目标平台核验。[应用菜单建议](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/reels-edit-director/references/app-recipes.md#L44-L51) 只为人工定位提供线索。适配 autonomous-director 的局部修改与前后对比。整合 master-editor 的分阶段观察、rule-of-six-judge 的叙事和视线问题、grade-critic 的色彩观察、motion-story-director 的运动分段与 reels-music-picker 的情绪和混音思路。音乐候选及来源举例不构成授权。

**直接影响编辑结果的风险**

- [beat_sheet.py](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/reels-edit-director/scripts/beat_sheet.py#L17-L63) 按词速估时，[text_timing.py](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/reels-edit-director/scripts/text_timing.py#L13-L26) 依赖英文式分词。[localize.py](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/reel-localizer/scripts/localize.py#L49-L133) 可另行转写、按空格处理、重分时间和烧录 ASS。原文与时间码生成链不采用上述逻辑。
- [beatsnap.py](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/beat-snap-reeditor/scripts/beatsnap.py#L75-L101) 含变速、裁尾、定格，渲染仅将第二路输入的音乐作为音轨，可能丢失全部口播。整项不采用。J/L 剪辑和动作匹配也只用于观察现有剪口。
- [critic.py](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/grade-critic/scripts/critic.py#L54-L75) 按 YCrCb 和亮度阈值取样，仅在占画面约 1% 至 35% 时计算角度。背景可入样，无法由此确认脸部、肤色目标或美化效果。film-lab 的 LUT 不承担光晕等空间效果。多机位校色须先知道输入色管。
- [director.py](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/autonomous-director/scripts/director.py#L62-L108) 中缺少 Tesseract 可仅记警告，最终仍可能 PASS。黑帧与冻结阈值也无法辨别设计意图。保留逐项覆盖和未验证状态，逐字动画检查稳定区间，听感单独验收。

**执行与权限风险。** [selects.py](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/selects-builder/scripts/selects.py#L30-L69) 等脚本有模型下载或可选 ASR 路径，且 [清理逻辑](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/selects-builder/scripts/selects.py#L171-L189) 会枚举并删除临时目录文件。[filmlab.py](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/film-lab/scripts/filmlab.py#L172-L223) 使用固定临时路径、覆盖写入及删除。[editroom.py](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/master-editor/scripts/editroom.py#L65-L78) 可调度同仓其他脚本。部分说明建议[绕过系统包保护](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/motion-sound-design/SKILL.md#L21)或[安装 npm 包、写入项目指令](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/motion-render-pro/SKILL.md#L24-L27)。全部排除。广告追踪可能处理客户资料，行情模块读取凭证并访问外部站点，[trading-desk](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/trading-desk/SKILL.md) 涉及 MCP 与 [真实经纪商账户操作](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/trading-desk/scripts/broker.py#L1005-L1019)。不加载这些描述、工具、权限或账户。共排除广告 8 项、金融 4 项、房产 2 项、taste-genome 和 beat-snap-reeditor。

## 三、Agent Video Editor 的口播知识与资产

[核心说明](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/SKILL.md#L13-L57) 对官方、研究、从业经验和作者经验分级，适合保留建议的来源类型。此类自报标签不能取代核验。优先适配 [口播配方](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/recipes/talking-head.md)、长转短时的语义边界和 [审片清单](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/review-checklist.md)。核心 8 份参考资料中，节奏、开头、文字图形、音频及 [调色顺序](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/references/color.md#L9-L30) 用于提出可选手段。工具和权利说明用于提醒查证，封面标题发布建议不主动触发。Vlog、播客仅在素材匹配时参考。舍弃固定推近频率、机械删填充词、照搬英文字符数和烧录字幕。9 项 eval 用例仅表示预期，未在本机运行。

**隔离所有执行模板。** 核心知识只需文本。录屏教程及其语音、HyperFrames 子流程涉及 Node 20+、FFmpeg、Playwright 和外部服务。以下均为静态可达行为，未触发。

- [语音模板](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/recipes/narrated-screen-tutorial/templates/gen-voice.mjs#L31-L67) 可读环境或凭证文件、加载脚本、将文案提交 ElevenLabs。[插图模板](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/recipes/narrated-screen-tutorial/templates/gen-illustrations.mjs#L28-L57) 可读取密钥、动态导入场景模块并将描述及风格提交 Gemini。均可能产生费用或外传文案。
- [录屏示例](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/recipes/narrated-screen-tutorial/templates/record.example.mjs#L18-L32) 可按环境地址访问页面并选择示例 CSV 上传，同时录制画面及 [递归清理临时目录](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/recipes/narrated-screen-tutorial/templates/record.example.mjs#L88-L93)。[缩略图拼版模板](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/recipes/narrated-screen-tutorial/templates/contact-sheet.mjs#L27-L29) 允许 FFmpeg 使用宽松的拼接路径且清理列表。[图形预览](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/graphics/preview.html#L7) 通过 CDN 引入脚本，不在本地加载预览。无需给这些模板文件、浏览器、网络或密钥访问权。

### 授权与逐项资产复核

三库根部均为 [MIT](https://opensource.org/license/mit)，署名分别为 2026 Alex (@The_Alex) and Forward Future、Qiyas CC、kmilo93sd。将来复制或改编实质性内容时，应随附相应版权及完整许可文本，保留来源、提交和更改记录。独立素材、字体、外部程序各自核权。[CC0](https://creativecommons.org/publicdomain/zero/1.0/) 也不保证第三方权利或平台识别结果。

- [图形表](evidence/skills/graphics-rights.csv) 逐项关联 26 个条目和 35 个文件，含 26 个 HTML、9 个 SVG。按 [图形许可](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/graphics/LICENSES.md) 片段由上游声明 CC0，预览和工具归 MIT，字体依赖运行环境，GSAP 另有许可。只参考信息层级、锚点及避用场景。另有 [59 条梗图格式说明](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/memes/catalog.json)，未取得相应视频、人物或音频的使用权。
- [音频表](evidence/skills/audio-rights.csv) 逐一关联 113 个 WAV、15 个 MP3 的目录声明与 Git 对象。[上游许可表](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/library/LICENSES.md#L1-L18) 标注 Kenney 58、OpenGameArt 38、自制 32。按目录来源字段计数为 59、38、31，因 [typing-clicks-3s](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/library/LICENSES.md#L124-L125) 是基于 Kenney 的组合音效。目录共 97 项引用 31 个不同外部来源页，其中 29 页可见 CC0 链接，涉及 60 项。Kenney 的 [Interface Sounds](https://kenney.nl/assets/interface-sounds) 和 [Music Jingles](https://kenney.nl/assets/music-jingles) 两页未独立核实，涉及 37 项。余下 31 项只核对上游自制声明。来源页可见许可线索的例子包括 [Kenney UI Audio](https://kenney.nl/assets/ui-audio) 与 [OpenGameArt 的条目](https://opengameart.org/content/chill-lofi-inspired-loop-edit)。
- [上游校验脚本](https://github.com/kmilo93sd/agent-video-editor/blob/8e32c0aff64c445ef1e2b87bc04408a34d68c973/skills/editing-videos/library/verify.mjs#L42-L48) 在许可表找到 ID、文件名或来源链接之一即可认可存在记录，无法证明二进制对应关系、样本权属或 Content ID 状态。本轮不引入任何随附声音、图形模板或梗图媒体。

## 十一领域的冲突处理

用户要求与 V1 素材身份、口播完整性和时间映射优先。执行范围由任务 C 的实测能力决定。多个 Skill 重复时按下表选一个知识入口，其余只补充证据或反例。审美选择允许不应用效果。例如 [motion-story-director](https://github.com/qiyascc/ai-skills/blob/828c3760da3185e5d21b177af1df1dc9bf7b8a03/skills/motion-story-director/SKILL.md#L41-L65) 针对纯动效片提出隐藏人脸、按固定密度安排事件、画面持续漂移的要求，套到真人口播会遮挡主体，并与 Alex 保持原有真实画面和 Agent 只在帮助理解时使用图形的建议冲突。

| 领域 | 首选知识与补充 | 取舍及验收边界 |
|---|---|---|
| 创意导演与整体风格 | reels-edit-director + editing-videos | 每段写明信息目的和取舍，不学习历史成片作为固定模板 |
| 剪辑节奏与镜头语言 | master-editor + rule-of-six-judge | 以情绪、叙事、视线解释现有剪口，不按节拍或留存预测改口播 |
| 调色 | editing-videos 的 color + grade-critic | 先核输入与曝光，再谈风格。对比原片与旁路，拒绝固定肤色或 LUT |
| 人像美化 | grade-critic 仅提示异常 | 三库均缺少可靠局部人像方案。无定位、跟踪及人工同意时保留原貌 |
| 智能裁切与构图 | edit-davinci-video + 录屏和采访例外 | 多帧检查眼线、头顶、文字和移动轨迹。放大倍数按素材决定 |
| 字幕、字体及视觉层级 | reels-edit-director + graphics-and-text | 原文与时间继承 V1，实测目标字体字形和动画稳定帧，分别检查溢出与遮挡 |
| 插图与信息可视化 | editing-videos + motion-story-director | 只解释真实信息，图源可追溯、分轨可改。图示与口播冲突时省略图示 |
| 动态图形、特效与转场 | motion-story-director | 保留关键动作、停留与缓动理由，拒绝强制持续运动、遮脸或外部烘焙 |
| 配乐及声音设计 | clean-davinci-dialogue + reels-music-picker | 授权音乐让位于口播。相邻剪口、副作用和听感独立复核，电平不能代听 |
| 达芬奇原生操作 | Alex 视觉及渲染清单 | 以已验证入口、回读、保存重开为依据，菜单提示只供人工定位 |
| 审片与质量评价 | autonomous-director + review-checklist | 复用 V1 质检，报告覆盖率、未检原因和主观反馈。问题须能回到帧或区间 |

## 自研职责

建议保留四个职责边界。首版只需导演和审片两个独立决策角色，控制与安全可采用确定性接口及简短使用说明，无需再写两套知识库。四项均未实现。

| 职责 | 必要性与最小输入输出 | 失败处理 |
|---|---|---|
| `davinci-ai-director` | 必要。读取用户目标、V1 证据、可用能力及按需选取的知识，输出含语义依据、帧区间、可选效果及省略理由的 Edit Plan | 缺依据则省略或标待确认。无工程写权限 |
| `davinci-tool-control` | 控制边界必要。将已授权动作、素材句柄和精确时间转换到经验证的原生入口，返回操作对象、参数回读及保存证据 | 不支持时返回人工步骤或跳过，禁止伪造执行成功 |
| `davinci-project-safety` | 强制校验必要。执行前后核对来源指纹、文案、双向时间、权限、目标副本和回退点 | 身份、时间或写入范围不符即阻断，仅在副本回退。不能仅靠提示词约束 |
| `davinci-review` | 独立复核必要。读预览、原文、计划和实际回读，按时间交付观察、覆盖、置信度、局部修改及复查证据 | 建议一至两轮上限。无新增证据、出现退化或超范围即停止，听审和审美争议留给人工 |

后续若获批准，优先把矩阵中 5 项适配对象和 7 项整合对象整理为带出处的短条目，区分技术约束、经验和审美备选。升级固定快照时先比对条目、许可、触发范围、外部调用及新增文件，再决定是否采纳。此次不安装或发布任何生产版 Skill。
