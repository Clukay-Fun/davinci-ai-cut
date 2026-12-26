# davinci-ai-cut

以用户文案为准的口播粗剪命令行工具，面向 DaVinci Resolve 免费版（仅通过 FCPXML、SRT 等文件导入对接，不依赖外部脚本接口和 Studio 功能）。

## 当前进度

当前进度：**3/8 模块已完成并冻结**，下一模块为 `fcpxml_builder`（待按 Workflow V2.0 进入阶段 A）。按照 [AGENTS.md](AGENTS.md) 约定顺序推进，做到哪个模块建哪个目录：

1. `video_probe`：**已完成并冻结**（CLI 子命令 `probe`）
2. `video_transcribe`：**已完成并冻结（PR #3 已合入，后续升级素材身份契约 `schema_version = "1.1"`）**（CLI 子命令 `transcribe`；使用单一引擎 SenseVoice INT8 + Python `sherpa-onnx==2.0.1` CPU 本地离线推理；输出版本化 `transcript.json`，含素材文件 SHA-256 与字节大小指纹、原生 token 时间点、声学语音区域、覆盖审计与音频 PTS 时间映射审计）
3. `silence_report`：**已完成并冻结（PR #4 已合入）**（CLI 子命令 `silence-report`；基于 16kHz 声学分析与 `schema 1.1` 转录结果检测停顿及疑似换气，输出 `silence_report` `schema_version = "1.0"` JSON，仅产出裁切时间区间）
4. `fcpxml_builder`：未开始（**下一模块**；合并前须完成 DaVinci Resolve 免费版导入与时间线人工验收；计划参考 `protectCaptionSpeechRanges` 用转写时间戳保护语音区间，并同时输出按剪切后时间线重算的 `.srt`）
5. `subtitle_align`：未开始（合并前须完成原文字幕对齐与实际字幕效果人工验收；计划参考 `core/transcribe.ts` 与 `core/align.ts` 算法并同步迁移对应测试用例）
6. `cover_extract`：未开始（计划参考 `core/daily-cover.ts` 候选帧清晰度/动作量打分算法并同步迁移对应测试用例）
7. `reference_analyze`：未开始（计划参考 `compare` 中的场景切点检测与响度包络相关算法并同步迁移对应测试用例）
8. `video_review`：未开始（合并前须完成真实成片检查与结果可用性人工验收；放弃工程几何断言，仅借鉴安全区比例、挡脸阈值与抽帧查重影经验）

迁移约定：每次迁移算法时同步迁移对应测试用例；不迁移网页工作台和渲染管线。

## 开发流程（Workflow V2.0）

本项目采用三阶段协作流程：

- **阶段 A（需求与技术方案）**：确定模块目标、接口契约、技术方案与验收标准。
- **阶段 B（开发与本地验收）**：一次性完成实现、测试、真实素材验证、文档更新并创建 PR。
- **阶段 C（最终审查与合并）**：完成 PR 审查、必要人工验收后授权合并并清理分支。

角色分工：Gemini 主导开发，Tu 负责方案决策、最终审查与合并授权，Astra 按需参与复杂问题独立审查。模块 4（`fcpxml_builder`）、模块 5（`subtitle_align`）、模块 8（`video_review`）在合并前须通过人工验收。详细开发规范、冻结策略及缺陷分级标准以 [AGENTS.md](AGENTS.md) 为准。

## 环境要求

- macOS（Apple Silicon，开发机 M2）
- Python 3.12 与 [`uv`](https://docs.astral.sh/uv/)
- 系统已安装 `ffmpeg` / `ffprobe` 并在 `PATH` 中可用

## 安装与环境检查

```bash
uv sync
uv run python scripts/check_env.py
```

## 使用方法

### 查看帮助

```bash
uv run davinci-ai-cut --help
uv run davinci-ai-cut probe --help
uv run davinci-ai-cut transcribe --help
uv run davinci-ai-cut silence-report --help
```

### `video_probe`：探测视频元数据与疑似 VFR

```bash
# 默认输出 JSON 到 stdout，并开启数据包级深度 VFR 检测（扫描全部数据包、不解码）
uv run davinci-ai-cut probe /path/to/video.mp4

# 写入 JSON 文件（默认拒绝覆盖已有文件；如需覆盖加 --overwrite；始终禁止覆盖输入素材）
uv run davinci-ai-cut probe /path/to/video.mp4 --output workspace/probe.json

# 关闭深度 VFR 检测
uv run davinci-ai-cut probe /path/to/video.mp4 --no-deep-vfr

# 限制深度检测扫描的数据包数量
uv run davinci-ai-cut probe /path/to/video.mp4 --max-packets 300

# 单独运行模块
uv run python -m davinci_ai_cut.video_probe /path/to/video.mp4
```

输出字段说明：

- `duration` / `duration_source` / `container_duration`：视频时长（精确分数秒，保持既有提取优先级：`video_stream_duration_ts` → `video_stream_duration` → `format_duration`）、来源标识与容器总时长（缺失为 `null`）
- `video_stream_index` / `audio_stream_index`：选中主视频流与主音频流在容器中的全局 `stream index`（无音频为 `null`）。**相对 PR #1 的选流行为变更**：视频流排除 `attached_pic` 后优先选择 `disposition.default == 1`，音频流同样优先 `disposition.default == 1`，多条 `default` 时按流顺序确定性取第一条，无标记时回退第一条有效流；后续模块必须复用这两个全局流索引
- `width` / `height`：逻辑像素宽高（`ffprobe` 的 `width` / `height`，保持原语义不变）
- `coded_width` / `coded_height`：宏块对齐编码宽高（`ffprobe` 的 `coded_width` / `coded_height`；缺失时为 `null`）
- `pixel_format`：视频像素格式（`ffprobe` 的 `pix_fmt`，如 `yuv420p10le`；缺失时为 `null`）
- `rotation`：旋转角度（优先读取 `Display Matrix`，缺失时回退 `tags.rotate`；无旋转为 `0`）
- `display_width` / `display_height`：应用旋转角度后的显示宽高（暂未对非 `1:1` SAR 做缩放）
- `frame_rate`：规范帧率分数字符串（优先取 `avg_frame_rate`，无效时回退 `r_frame_rate`）
- `timeline_frame_rate`：根据主导帧间隔归类到标准时间线帧率的分数字符串（`24000/1001`、`24/1`、`25/1`、`30000/1001`、`30/1`、`50/1`、`60000/1001`、`60/1`）；无可靠帧间隔或无法归类时为 `null`
- `timeline_frame_rate_reason`：`timeline_frame_rate` 为 `null` 时的明确中文原因说明；有值时为 `null`
- `avg_frame_rate` / `r_frame_rate`：`ffprobe` 返回的两个原始值
- `video_codec` / `video_start_time`：主视频流编码与起始时间（精确分数秒）
- `has_audio` / `audio_codec` / `audio_sample_rate` / `audio_channels` / `audio_start_time`：主音频流信息（跳过 `attached_pic` 封面流；无音频或缺失为 `null`）
- `vfr_status`：`cfr` / `mild_jitter`（轻微抖动）/ `vfr`（明显可变帧率）/ `unknown`（PTS 缺失过多、数量不足或关闭深度检测无法判断）
- `suspected_vfr`：仅在 `vfr_status == "vfr"` 时为 `true`
- `scan_mode` / `scan_truncated`：深度扫描模式（`disabled` / `full` / `sampled`）及是否因 `max_packets` 发生真实截断；`sampled` 局部采样结果仅代表已分析区间，不代表整个视频
- `deep_vfr_checked` / `scanned_packets` / `vfr_reasons` / `pts_interval_stats`：深度扫描状态、判定原因明细与帧间隔分布（含 `time_base`、`valid_pts_count`、`analyzed_pts_count`、`dropped_tail_pts_count`、`min`/`median`/`max` 间隔、偏差、轻微/明显异常计数及 `distribution` 分箱，恒满足 `analyzed_pts_count + dropped_tail_pts_count == valid_pts_count`）；计算帧间隔前先按 PTS 排序；使用 `--max-packets N` 时多请求 1 个哨兵包（`N + 1`）判断真实截断，仅在确认截断且 `has_b_frames > 0` 时执行基于 `has_b_frames` 的保守启发式尾部剔除（不保证覆盖所有编码器及 GOP 结构）

### 时间基准契约

- `video_start_time` / `audio_start_time`：流起始时间坐标（精确分数秒，允许 `0` 或负值）。
- `duration` / `container_duration`：持续时间长度（精确分数秒）。
- `PTS interval`（`pts_interval_stats` 内各间隔）：相邻显示帧的时间差（精确分数秒）。
- `Whisper timestamp`：后续转写模块输出的相对实际转录输入音频的时间。
- `Timeline timestamp`：后续时间线模块生成的剪辑后时间线坐标。
- 当音频提取未引入额外时间偏移时，转录时间映射至视频相对时间的公式为：`video_relative_time = transcription_time + audio_start_time - video_start_time`。起始时间缺失（`null`）时不得擅自假定为零。

已知待办（Issue，暂未创建远端 Issue）：

- `has_b_frames` 尾部剔除属于保守启发式策略，非标编码器未正确填写 `has_b_frames` 或极深 GOP 重排场景下仍可能存在边界风险。

### `video_transcribe`：本地离线语音转录与时间映射审计

经阶段 2B 对照实验确认，本项目正式采用 **SenseVoice INT8 单一引擎、单一模型**（`sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17`，`sherpa-onnx==2.0.1`，Python CPU 默认 2 线程，`language="zh"`，关闭 ITN）。

选型依据（基于阶段 2B 有限中文样本实测，不代表所有场景准确率结论）：

- 本次中文样本中 SenseVoice 输出原生单字 token（`193/193`），更利于后续以原稿为准的逐字对齐。
- 本次实验配置下 MLX Whisper `word_timestamps=True` 在全部句间停顿处（原片 `14/14`、成片 `13/13`）存在明显吞并停顿静音现象。
- SenseVoice 在推理速度、内存与磁盘占用上具备实际优势（且无需引入 `torch`/`mlx` 等重型依赖）。
- 已知局限：SenseVoice 不提供原生 token 结束时间（`durations=[]`，输出 `native_end_time: null`），时间戳量化网格为 `60ms`，无标点；后续由 `silence_report` 与 `fcpxml_builder` 结合声学检测建立语音保护区间。

```bash
# 通过 --model-dir 显式指定模型目录（也可设置 DAVINCI_AI_CUT_SENSEVOICE_MODEL_DIR）
uv run davinci-ai-cut transcribe /path/to/video.mp4 \
  --model-dir /path/to/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17 \
  --language zh \
  --threads 2 \
  --output workspace/transcript.json

# 单独运行模块
uv run python -m davinci_ai_cut.video_transcribe /path/to/video.mp4 \
  --model-dir /path/to/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17 \
  --output workspace/transcript.json
```

关键约定与退出码：

- 第一版**仅支持含视频流的媒体文件**（纯音频返回错误，不伪造视频时间坐标）；直接调用 `probe_video` 实时探测，不提供 `--probe-json`。
- **退出码语义**（已重写 `argparse.error` 消除冲突）：
  - `0`：正常完成且时间映射与 ASR 时间戳均可安全用于自动剪辑（不代表已通过阶段 2D 人工验收）。
  - `1`：参数解析、输入、模型、外部工具、推理或输出路径冲突错误。
  - `2`：转录已完成并输出诊断 JSON，但时间映射不可靠、存在严重 ASR 时间戳异常、无可用语音区域或非零音频覆盖/ownership 审计未通过，禁止直接用于自动剪辑。
- **数据契约**（`schema_version = "1.1"`，序列化强制 `allow_nan=False`）：
  - `source` 新增必填素材身份指纹字段：`source_file_sha256`（64 位小写十六进制 SHA-256）与 `file_size_bytes`（非负整数，排除 `bool`）；处理前采集单次句柄快照并在读取阶段结束后复核并发修改/替换。历史 `schema 1.0` JSON 仍可只读读取、展示与人工检查，但缺少身份字段时会被 `require_usable_transcript` 与 `verify_source_identity` 拒绝进入自动剪辑流程并提示重新转录。`audio_wav_sha256` 暂不强制。
  - 所有规范化时间字段为精确分数秒字符串 `"分子/分母"`；ASR 浮点时间戳按微秒定标（`1/1000000` 秒）量化转换并同时保留原始浮点值（非有限值序列化为字符串），不宣称无舍入误差或提升模型原生 `60ms` 分辨率。
  - `usability` 严格区分 `time_mapping_mappable`、`asr_timestamps_usable`、`unusable_no_speech_region` 与 `unusable_incomplete_coverage`；`usable_for_auto_cut=true` **仅表示满足当前技术准入条件**，不保证 ASR 文本准确或无底噪幻觉。下游校验可调用 `require_mappable_transcript` 与 `require_usable_transcript`。
  - 顶层 `coverage` 提供基于整数采样半开区间的输入覆盖与 ownership 一致性审计摘要（含 `uncovered_nonzero_sample_count`、`ownership_mismatch_nonzero_sample_count`、`gap_fallback_chunk_count`、`fallback_token_count` 与轻量 `rms_diagnostics`）；`ChunkRecord` 暴露 `region_methods` / `is_fallback`，`TokenRecord` 暴露 `source_method` / `is_fallback_source`，下游无需解析中文 `warning`。上述来源标记仅表示分段/识别来源，**不是幻觉判定，也不是逐采样点的确定语音分类**，严禁据此自动删除 token。
  - 旧版缺少 `coverage` 字段（或 `coverage` 为 `null` / 格式错误 / 完整性字段不满足）的 JSON 仍可读取、展示和人工检查，但会被 `require_usable_transcript` 安全拒绝自动剪辑准入并提示重新执行转录。
  - 不可映射时仍保留有效 `wav_relative_time`，所有 `video_relative_time` 与 `video_offset` 为 `null`。
  - 分段采用 `chunk_max_ms=20000`（核心目标）、`chunk_pad_ms=300`、`hard_input_max_ms=22000`（含填充实际硬上限）；RMS 计算保留末尾不足 `20ms` 的不完整窗口（按实际样本数计算）；未检测到 RMS 区域时若音频含非零信号则生成完整音频兜底 ASR 区域（`full_audio_fallback_no_rms_region`，仍为空转录时标为 `unusable_no_speech_region`），严格全零静音亦标为 `unusable_no_speech_region`；在存在正常 RMS 分段时仍执行整数采样半开区间覆盖审计，任何未被正常 `chunk` 实际输入覆盖的非零间隙（含首段前、相邻段间、末段后及不足 `20ms` 尾段）均统一排序纳入补盲规划（`uncovered_nonzero_gap_fallback`），并强制校验 `ownership` 与各自 `chunk` 实际输入一致性。超长连续语音优先低能量谷底切分，否则受控强制切分且零样本丢失；顶层按相邻核心中点左闭右开归属窗整合，绝不按文本相同执行全局去重，不承诺完全消除所有偏移导致的边界重复或遗漏。
  - **下游约束（供后续 `silence_report`、`fcpxml_builder`、`subtitle_align` 遵循）**：
    - RMS 检出区域只是声学候选，不等于确定的真实语音边界；
    - 全音频兜底区域与补盲区域是不确定音频区域，**不得整体作为确定语音保护区间（禁止裁切区间）**；
    - ASR 输入覆盖完整不等于识别完整，无 token 也不等于没有真实语音；
    - 后续超过 `300ms`（严格区分 `> 300ms` 与 `== 300ms`）停顿及换气裁切必须结合声学信息、ASR 时间点及语音边缘保护。
  - **编辑列表（`elst`）支持边界与时间基准原则**：针对 `.mp4`/`.mov` 等 ISO BMFF 容器，使用标准库只读解析 `moov/mvhd`、`tkhd`、`hdlr`、`mdhd` 与 `elst`（替代仅靠 `ffprobe -v trace`，因 trace 不输出播放速率且会转换 `duration` 单位）。通过 `ffprobe stream.id == tkhd.track_id` 且 `handler == "soun"` 确认轨道归属；所有时间均用 `Fraction` 按各自时间基准（`segment_duration` 用 `movie_timescale`，`media_time` 用 `media_timescale`，`Skip Samples` 用 `sample_rate`，包 `pts` 用 `time_base`）统一换算为秒后闭合核验，不重复叠加空编辑段或 priming。
    - **允许线性映射**：无 `elst`；单段正常 `1.0` 速率有效 `elst`；以及严格验证闭合的简单双段 `elst`（第 0 段 `media_time=-1` 前导空编辑段与 `audio_start_time` 一致 + 第 1 段单一连续正常 `1.0` 速率有效媒体段，与 `Skip Samples`/首包 PTS/解码 WAV 时长闭合一致）。
    - **保守拒映（退出码 `2`）**：两个有效媒体段、中途或尾部空编辑段、3 段及以上复杂编辑列表、非 `1.0` 播放速率、轨道归属不明确、解析失败或截断、时间基准缺失、priming 不闭合、解码 WAV 时长与有效媒体段明显不一致。**不宣称支持所有 iPhone、MOV 或 MP4 编辑列表。**
  - **粗粒度 `time_base` 量化规则**：仅在无负向重叠、单次间隙 `<= 1 tick`、`pts_span - priming` 与 `wav_duration` 偏差 `<= 2 ticks` 且任意包累计偏移相对均匀线性斜率偏离 `<= 2 ticks` 时，才将 `duration` 向下取整量化噪声豁免为非物理漂移。
  - 源文件保护覆盖规范化路径、符号链接及硬链接/`samefile`，即使指定 `--overwrite` 也严禁覆盖输入素材。

### `silence_report`：停顿、疑似换气检测与安全裁切区间报告

基于阶段 3B.1/3B.2 已通过人工验收的 `B_balanced` 方案实现（16kHz 单声道声学多特征分析 + `10ms` 粗检 + 连续 `K=4` 采样细边界定位 + 通用四层语音保护拆分重验 + 疑似换气局部证据判定）。

```bash
# 统一 CLI 入口（不传 --output 则输出到 stdout）
uv run davinci-ai-cut silence-report /path/to/video.mp4 \
  --transcript workspace/transcript.json \
  --output workspace/silence_report.json

# 独立模块入口与可选阈值参数（以下均为默认值）
uv run python -m davinci_ai_cut.silence_report /path/to/video.mp4 \
  --transcript workspace/transcript.json \
  --min-pause-ms 300 \
  --window-ms 10 \
  --keep-head-ms 80 \
  --keep-tail-ms 80 \
  --edge-keep-ms 150 \
  --min-cut-ms 80 \
  --output workspace/silence_report.json
```

参数说明：

- `--min-pause-ms`（默认 `300`）：独立停顿最小候选阈值，**严格 `>` 判定**（`16kHz` 下 `4784` 采样 `299ms` 与 `4800` 采样 `300ms` 排除，`4816` 采样 `301ms` 入选）。经语音保护拆分后的独立停顿会重新校验该阈值；**扣完边缘保留量后不再二次要求 `> 300ms`**。
- `--window-ms`（默认 `10`）：非重叠声学粗检窗口长度（ms）；细边界采用连续 `K=4` 采样过门限（未命中保守回退至粗检边界）。
- `--keep-head-ms` / `--keep-tail-ms`（默认 `80` / `80`）：内部停顿两侧保留余量（ms）。
- `--edge-keep-ms`（默认 `150`）：素材首尾停顿靠语音侧保留余量（ms）。
- `--min-cut-ms`（默认 `80`）：最终建议裁切最小时长（`>=` 判定，ms）。
- `--output` / `--overwrite`：原子写入并双重禁止覆盖原始视频与输入 `transcript.json`。

退出码语义：

- `0`：正常生成可用报告（包括没有建议裁切区间的正常报告）。
- `1`：参数、文件、依赖、并发修改或执行错误。
- `2`：输入契约、时间映射、素材身份（大小/SHA-256）、覆盖审计、元数据一致性或声学可靠性不足；已尽可能输出零裁切结构化诊断 JSON，禁止自动剪辑。

输入与输出契约（独立 `schema_version = "1.0"`，`allow_nan=False`）：

- 强制校验 `transcript.json`（`schema 1.1`）身份字段、覆盖审计与时间映射，并对输入视频执行 `file_size_bytes` 快速短路与流式 SHA-256 核对。
- 输出包含 `schema_version`、`source`、`config_snapshot`、`time_mapping`、`acoustic_summary`、`acoustic_regions`、`speech_protection_ranges`、`pause_candidates`、`suggested_cut_ranges`、`uncertain_ranges`、`exclusions`、`summary`、`usability` 与 `warnings`。
- 严格采用整数采样半开区间与 `Fraction` 分数秒坐标（不可映射时视频时间为 `null`）；所有 `suggested_cut_ranges` 强制与保护区间、不确定区间及气声缓冲零重叠；不执行视频帧量化。
- 下游可调用 `require_usable_silence_report` 执行安全准入校验。

### 正式音频架构约束（Q03-01 结论）

- `16kHz` 单声道 WAV 仅用于 SenseVoice ASR 与声学分析，不得用作人工最终听感评估或成片音轨。
- 人工剪辑试听统一使用原生采样率、原生声道与无损 PCM。
- `silence_report` 只输出结构化裁切时间区间；后续 `fcpxml_builder` 必须引用原始音视频素材，严禁以分析 WAV 替换原始音轨。
- 未经批准不引入自动增益、降噪、EQ、变速或变调。

## 开发与检查

```bash
uv run pytest
uv run ruff check
uv run ruff format --check
```

## 目录结构

```text
src/davinci_ai_cut/
  cli.py           统一命令行入口
  common/          精确有理数时间换算与统一异常
  video_probe/     视频元数据与疑似 VFR 探测模块
  video_transcribe/ 本地 SenseVoice 离线语音转录、素材身份快照与时间映射审计模块
  silence_report/  停顿/疑似换气检测与安全裁切区间报告模块
tests/             单元与集成测试（动态生成临时样本，不提交素材）
scripts/           环境检查脚本
workspace/         本地素材与输出（已加入 .gitignore，不提交）
```

## License

MIT
