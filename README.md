# davinci-ai-cut

V1 是以用户文案为准的口播粗剪命令行工具，面向 DaVinci Resolve 免费版（仅通过 FCPXML、SRT 等文件导入对接，不依赖外部脚本接口和 Studio 功能）。

V2 已进入[阶段 B 开发](docs/v2/phase-b/README.md)，由 Astra 主导。[本机精剪入口与权限](docs/v2/phase-b/16-b.md)及[集中验收记录](docs/v2/phase-b/acceptance.md)覆盖本轮开发，尚未完成产品验收。本轮授权与下文默认分工的区别见 [V2 专项规则](AGENTS.md#v20-阶段-b-专项规则)。

## 模块状态

**8 个模块均已合入 `main`，默认冻结维护。** [PR #6](https://github.com/Clukay-Fun/davinci-ai-cut/pull/6) 合入了模块 4–8，合并提交为 [`01b1e19`](https://github.com/Clukay-Fun/davinci-ai-cut/commit/01b1e19da227e1d3c255b2d42c4d332243dbc78f)。

| 序号 | 模块 | CLI 子命令 | 主要输出 |
| --- | --- | --- | --- |
| 1 | `video_probe` | `probe` | 媒体信息、主音视频流和可变帧率（VFR）探测结果 |
| 2 | `video_transcribe` | `transcribe` | 本地 SenseVoice INT8 转录、SRT 和含素材指纹、覆盖与时间映射审计的 `transcript.json`（1.1） |
| 3 | `silence_report` | `silence-report` | 停顿、疑似换气和建议裁切区间的 JSON 报告（1.0） |
| 4 | `fcpxml_builder` | `fcpxml-builder` | 引用原片的 FCPXML、双向时间映射和可选的重映射字幕 |
| 5 | `subtitle_align` | `subtitle-align` | 按文案和剪后时间线生成的 SRT、差异报告 |
| 6 | `cover_extract` | `cover-extract` | 去重后的 PNG 封面候选和筛选报告 |
| 7 | `reference_analyze` | `reference-analyze` | 视觉变化、疑似换镜、音量包络及可用的字幕位置 |
| 8 | `video_review` | `video-review` | 字幕、挡脸、黑边、重复帧和疑似冻结等复核线索及检查覆盖率 |

### 已知限制与验收记录

- **自动粗剪**要求素材身份、转录覆盖和时间映射通过检查。导入 Resolve 后，按 `first_cue_frame` 核对首条字幕的落点。分行宽度是估算值，实际效果受字体、字号和描边影响。
- **封面候选**去重后可能少于请求数，表情自然度需人工判断。
- **参考分析**区分局部叠加变化与疑似换镜，换镜仍需回看确认。音量包络采用 RMS dBFS，未做 LUFS 加权，听感需另行核对。
- **成片检查**依赖配套 SRT 和本机 Swift、Vision 来抽查字幕和挡脸风险。超出安全区的文字仍可能完整可见。重复帧、疑似冻结和三帧混合分别报告，一般重影仍无法可靠排除。

**20261216 样本**已在 Resolve 免费版复验时间线导入、媒体关联、播放、末帧、字幕同步和竖屏排版。音频人工听审尚无通过记录。独立拍摄原文尚未提供，暂未验证该原文的对齐效果。

同日既有导出成片的字幕定位、人脸定位、安全区和同帧遮挡各覆盖 20/20 条，截断检查覆盖 19/20 条。第 13 条（19.600–22.200 秒）因 OCR 证据不足保留为 `inconclusive`。这些数字只表示该样本的抽查覆盖率。

## 开发流程（Workflow V2.0）

PR #6 的临时 Goal 模式已结束。后续工作恢复三阶段流程。

- **阶段 A（需求与技术方案）** 由 Tu 和用户确定范围、接口、方案与验收标准。
- **阶段 B（开发与本地验收）** 用户批准方案后，由 Gemini 主导实现、测试、真实素材验证、文档更新及 PR 交付。
- **阶段 C（最终审查与合并）** 由 Tu 主导审查，核对必要的人工验收并授权合并。

Astra 按需参与独立审查。模块 4、5、8 的相关变更仍须在合并前通过对应人工验收。迁移算法时同步迁移测试用例，不迁移网页工作台和渲染管线。详细规范见 [AGENTS.md](AGENTS.md)。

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
uv run davinci-ai-cut fcpxml-builder --help
uv run davinci-ai-cut subtitle-align --help
uv run davinci-ai-cut cover-extract --help
uv run davinci-ai-cut reference-analyze --help
uv run davinci-ai-cut video-review --help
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
- `wav_relative_time` 是相对实际转录输入音频的时间。
- `timeline_time` 是剪辑后的时间线坐标。
- 当音频提取未引入额外时间偏移时，转录时间映射至视频相对时间的公式为：`video_relative_time = transcription_time + audio_start_time - video_start_time`。起始时间缺失（`null`）时不得擅自假定为零。

已知待办（Issue，暂未创建远端 Issue）：

- `has_b_frames` 尾部剔除属于保守启发式策略，非标编码器未正确填写 `has_b_frames` 或极深 GOP 重排场景下仍可能存在边界风险。

### `video_transcribe`：本地离线语音转录与时间映射审计

经阶段 2B 对照实验确认，本项目正式采用 **SenseVoice INT8 单一引擎、单一模型**（`sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17`，`sherpa-onnx==2.0.1`，Python CPU 默认 2 线程，`language="zh"`，关闭 ITN）。

选型依据（基于阶段 2B 有限中文样本实测，不代表所有场景准确率结论）：

- 本次中文样本中 SenseVoice 输出原生单字 token（`193/193`），更利于后续以原稿为准的逐字对齐。
- 本次实验配置下 MLX Whisper `word_timestamps=True` 在全部句间停顿处（原片 `14/14`、成片 `13/13`）存在明显吞并停顿静音现象。
- SenseVoice 在推理速度、内存与磁盘占用上具备实际优势（且无需引入 `torch`/`mlx` 等重型依赖）。
- 已知局限：SenseVoice 不提供原生 token 结束时间（`durations=[]`，输出 `native_end_time: null`），时间戳量化网格为 `60ms`，无标点；由 `silence_report` 结合声学检测建立语音保护区间，`fcpxml_builder` 仅消费经审计的建议。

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
  - `0`：正常完成且时间映射与 ASR 时间戳均可安全用于自动剪辑（人工验收需另行确认）。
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

### 粗剪与字幕

已有同一原片的 `transcript.json`（1.1）和 `silence_report.json`（1.0）时，可直接从这里开始。文案用 UTF-8 纯文本，每行作为一条期望字幕。也可使用 SRT 的正文和分行，原有时间码不参与文案对齐。

```bash
uv run davinci-ai-cut fcpxml-builder workspace/source.mov \
  --silence-report workspace/silence_report.json \
  --output workspace/edit/rough.fcpxml \
  --map-output workspace/edit/timeline_map.json

uv run davinci-ai-cut subtitle-align workspace/source.mov \
  --script workspace/script.txt \
  --transcript workspace/transcript.json \
  --timeline-map workspace/edit/timeline_map.json \
  --output workspace/edit/aligned.srt \
  --report workspace/edit/alignment_report.json
```

**原片粗剪**使用模块 3 的准入函数，复查来源区间、保护时长、边缘留量、完整线性时间映射，以及原片大小、SHA-256、流索引、起点和时长。仅支持能确定一条视频轨和一条音频轨的原始媒体。全量扫描确定的 `cfr`、`mild_jitter` 可用。明显 VFR、未知或截断扫描、仅有容器时长、冲突时间码均拒绝。默认用探测的标准时间线帧率，显式 `--fps 30000/1001` 仍须与素材相符。可用 `--timeline-name` 指定时间线名。

- 输入已经是视频相对秒，音频起点偏移只计一次。用精确分数秒乘帧率，删除起点向上、终点向下取整。删除区间量化为空时保留画面并记录原因。保留段为删除段的补集，含仅一帧的片段。
- 源时长不是整帧时，最后一个片段保留到精确源终点。如果末次删除会孤立半帧或其他不足一帧的尾段，少删一整帧。JSON 中的帧上界向上取整只用于计数，不能代替片段结束秒数。
- [FCPXML 1.10](https://developer.apple.com/documentation/professional-video-applications/document-type-definition) 使用原始文件 URI、显示宽高和原生音频信息，不添加画面变换或音效。源内嵌时间码只影响资产及素材入点。项目从零开始，导入后须核对方向、剪口、首尾帧、音质及画音同步。
- 未指定 `--map-output` 时生成同名 `.timeline_map.json`。要重映射一份**原片时间轴**上的现有字幕，可在上面的粗剪命令同时加 `--input-srt workspace/source.srt --output-srt workspace/edit/remapped.srt`。跨剪口按片段保留全文，拆分、截短、整条删除或取整到零都有记录。成片字幕不能当作原片时间轴来重映射。

**时间映射 API** 由 `davinci_ai_cut.fcpxml_builder` 导出，`TimelineMap.from_dict(payload)` 会按原建议重建并核对派生区间。映射 JSON 1.0 保存 `source`、`timeline`、`original_suggested_cuts`、`applied_cuts`、`dropped_cuts`、`kept_segments`、`srt_remap` 与 `warnings`。

| 接口 | 坐标与结果 |
| --- | --- |
| `map_source_time(t)` | 传入原片相对秒，返回 `kept`、`deleted` 或 `out_of_bounds`。被删除的点不会吸附到剪口 |
| `map_timeline_time(t)` | 反查剪后时间对应的源时间。切口落在下一片段，时间线终点对应最后保留段终点 |
| `map_source_range(a, b)` / `map_timeline_range(a, b)` | 按片段返回有序交集，含两套坐标、片段编号及部分覆盖标记 |
| `deleted_ranges(a, b)` | 返回区间内被删除的源时间段 |

所有时间参数均用 `Fraction` 秒，区间左闭右开。时间线与原始转录通过素材身份及主流信息关联。

**原文对齐**用编辑距离匹配 token 和文案。只对匹配键做归一化，保留文案字形、标点、分行和有证据的重复句。金额须整组匹配，常用四位以内基数及逐位读法均可识别。数字、否定词或缺乏上下文的误读不自动纠正。可能的漏读、额外口播、复述及改口写入 `differences`，孤立误识按文案显示时也保留原识别字供核对。报告中的 `normalized_equivalents` 记录等价写法。

- 时间来自原生 token 起点，显示末端优先用附近 RMS 候选尾界，缺失时估计保留 240ms。下一起点仅限制重叠。跨剪口或相邻起点间距超过 `--max-gap-ms`（默认 800）会拆分。未读内容不补时间。多个字共用同一起点时不能推断逐字间隔。
- 竖屏按时间映射里的显示宽高判断，默认每行约 9 个全角字。可用 `--max-line-width 8` 收紧，或用 `--max-line-width 0` 保留原分行。横屏和宽高未知时默认保留。单行放不下时，按标点、词组、起点间隔及两行宽度选择换行点，尽量保留同一条字幕的起止时间。双行仍放不下时，只在同一保留段内以独立的下一个 token 起点断句。无法安全断开的文字原样保留，见 `summary.layout_overflow_indices`。
- `cues[].script` 记录对应原文，`display_text` 为 SRT 实际排版，`line_widths` 按中英文、数字和标点估算。字号和描边会影响实际宽度，请在 Resolve 里复核。1080×1920 可先水平居中、左右各留约 10% 画宽，检查最长行和双行底部，必要时缩小轨道字号。
- **核对导入落点**。报告的 `first_cue_frame` 是按 `timeline_fps` 取最近帧的首条字幕左缘，相对时间线起点从 0 计。比如 30 fps 下首条从 594 ms 开始，零起点项目应落在 `00:00:00:18` 附近。拖放若把首条吸到零帧，需把首条左缘对准该位置并保持其余字幕相对间隔。已保留片头空白时无需再移动。再核对剪口两侧及尾句，不要根据单句误差平移 SRT。
- 单次匹配最多 2500 万个动态规划单元。未指定 `--report` 时生成同名 `.alignment.json`（1.0）。无可用字幕时仅生成差异报告并返回 2。已有旧字幕文件会保留，请按本次命令退出码使用产物。

### 封面、参考视频和成片检查

```bash
uv run davinci-ai-cut cover-extract workspace/source.mov \
  --start 0 --interval 1/2 --count 5 --min-gap 2 --output-dir workspace/covers

uv run davinci-ai-cut video-review workspace/exported.mp4 \
  --srt workspace/exported.srt --output workspace/video_review.json

uv run davinci-ai-cut reference-analyze workspace/exported.mp4 \
  --review-report workspace/video_review.json --output workspace/reference_report.json
```

**封面**按显示帧 PTS 在 `[--start, --end)` 内抽样，默认至片尾。首选达到清晰度门槛、附近两帧动作量小的画面。算法不判断表情，最终自然度由人工确认。

- 后续候选逐一与**全部已选封面**比较。与任意一张的时间间隔小于 `--min-gap`、平均灰度差不大于 `--duplicate-threshold`，或亮度补偿后的分块结构相似度达到 `--similarity-threshold`（默认 0.97），即淘汰。
- 在通过筛选且质量达到当轮最高分 90% 的候选中，优先选择与已选集合的最大相似度最低的帧。`cover_report.json` 中的 `max_similarity_to_previous` 记录该最大值，首张为 `null`。
- 报告保留清晰度、动作量、质量和选取原因。`selection.discarded[].conflicts` 列出与最终集合冲突的封面名次、帧号、时间和指标。`discarded_counts` 每帧只统计一次首要原因。
- 候选不足时少出图并提示原因，全部缺乏细节时仅保留一张标记样本。每次最多 1000 个采样窗口、32 张原显示尺寸 PNG。旧目录多余的 PNG 不会自动清理，以本次候选清单为准。

**成片检查**按显示方向逐帧解码。`issues` 提供时间、级别、依据及局限。结合 `checks` 查看已实际执行的检查。

- 按 `--border-ratio`、`--min-border-ms` 检查持续黑边。全黑帧、暗底前景单列。末尾突然切入的持续暗底，若有被黑色环绕且变化的前景，可提示 `end_card_candidate`。图卡意图须人工核对。
- 缩略图相邻帧完全相同和仅相似分别计数。相似度由 `--still-difference` 控制，达到 `--min-still-ms` 后结合前后运动区分静态场景、疑似冻结与不确定的定格。`temporal_blend` 另查三帧中移动区域接近前后帧等权混合的线索。缩放、运动模糊和转场仍会干扰，`ghosting` 保持未验证，不能据此排除其他重影。
- 提供配套 SRT 且 macOS Swift、Vision 可用时，均匀抽查最多 `--max-vision-samples` 条（默认 120）。每条按 30%、50%、65%、75%、85%、90% 取不同采样帧。缺少完整匹配时，可按邻近稳定字幕位置局部补查，须至少两帧完整匹配。识别框还原至显示画面，人脸取自同一时刻的全帧。
- 逐字补齐、持续缺少同一端文字、超出参考安全区和无法定位分别记录。仅在显示后段仍有多帧持续缺字证据时提示疑似截断。字幕框覆盖人脸框超过 25% 时提示复核。字幕定位、人脸定位、安全区、截断和同帧遮挡各自提供 `checked_cues`、`total_cues`、`coverage_ratio` 和 `unverified_cues`。抽样覆盖率不代表逐帧通过。

**参考分析**用 FFmpeg 的场景分数和实际显示 PTS 筛选视觉变化，默认 `--scene-threshold 0.3 --min-cut-gap-ms 40`。可省略 `--review-report`，只有同素材且有可靠 OCR 证据时才统计抽样字幕位置。

- `scene_detection.cuts` 保留全部变化候选。根据邻帧的变化范围、空间分布和持续性区分中性变化、局部叠加、全局变化及疑似换镜。`rhythm.visual_changes_per_minute` 统计全部变化。`cuts_per_minute`、`cut_count`、片段时长及 10 秒分窗中的换镜数仅按疑似换镜计算，不代表人工确认。
- `loudness_envelope` 按 `--window-ms`（默认 100）统计全声道 RMS dBFS。静音读数用 `null`，保留尾部短窗。`coverage` 给出每声道解码样本数、时长及窗口 PTS 间距偏差，`level_summary` 记录峰谷和相邻有限读数最大变化。未做 LUFS 加权，音量不参与换镜判断。

模块 4–8 的 JSON 均使用各自的 `schema_version = "1.0"`。五个命令默认拒绝覆盖输出，`--overwrite` 仍会保护输入及其别名。每个文件单独原子发布，多文件发布遇到普通写入异常会尝试回滚。参数、身份不符或 I/O 错误返回 1。粗剪安全准入拒绝时返回 2，不生成新时间线。检查程序返回 0 仅表示执行成功，人工验收仍需使用实际文件。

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
  fcpxml_builder/  粗剪文件、双向时间映射与原片字幕重映射
  subtitle_align/  文案对齐、时间分配与差异报告
  cover_extract/   封面筛选与原显示尺寸 PNG 输出
  reference_analyze/ 参考视频节奏和响度分析
  video_review/    成片检查与本地 Vision 辅助脚本
tests/             单元与集成测试（动态生成临时样本，不提交素材）
scripts/           环境检查脚本
workspace/         本地素材与输出（已加入 .gitignore，不提交）
```

## License

MIT
