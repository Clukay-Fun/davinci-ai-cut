# davinci-ai-cut

以用户文案为准的口播粗剪命令行工具，面向 DaVinci Resolve 免费版（仅通过 FCPXML、SRT 等文件导入对接，不依赖外部脚本接口和 Studio 功能）。

## 当前进度

按照 [AGENTS.md](AGENTS.md) 约定顺序推进，做到哪个模块建哪个目录：

1. `video_probe`：**已实现**（CLI 子命令 `probe`）
2. `video_transcribe`：未开始（计划使用 `mlx-whisper` 并启用逐词时间戳；用同一段素材对比 `mlx-whisper` 与旧项目 SenseVoice 后由用户确认）
3. `silence_report`：未开始（计划用 Python 重写 `Media Workspace` 的 `core/silence.ts` 算法并同步迁移对应测试用例）
4. `fcpxml_builder`：未开始（完成后暂停实测；计划参考 `protectCaptionSpeechRanges` 用转写时间戳保护语音区间，并同时输出按剪切后时间线重算的 `.srt`）
5. `subtitle_align`：未开始（完成后暂停实测；计划参考 `core/transcribe.ts` 与 `core/align.ts` 算法并同步迁移对应测试用例）
6. `cover_extract`：未开始（计划参考 `core/daily-cover.ts` 候选帧清晰度/动作量打分算法并同步迁移对应测试用例）
7. `reference_analyze`：未开始（计划参考 `compare` 中的场景切点检测与响度包络相关算法并同步迁移对应测试用例）
8. `video_review`：未开始（完成后暂停实测；放弃工程几何断言，仅借鉴安全区比例、挡脸阈值与抽帧查重影经验）

迁移约定：每次迁移算法时同步迁移对应测试用例；不迁移网页工作台和渲染管线。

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

- `duration`：精确时长分数字符串（单位秒）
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
- `deep_vfr_checked` / `scanned_packets` / `vfr_reasons` / `pts_interval_stats`：深度扫描状态、判定原因明细与帧间隔分布（含 `time_base`、`min`/`median`/`max` 间隔、偏差、轻微/明显异常计数及 `distribution` 分箱）；计算帧间隔前先按 PTS 排序，避免 B 帧解码顺序误判

已知待办（Issue，暂未创建远端 Issue）：

- `--max-packets` 边界行为待产品决策（当前保持既有语义不变，已在 [tests/test_video_probe.py](tests/test_video_probe.py) 的 `test_probe_unit_max_packets_exact_count_boundary_documented` 中记录）：
  1. 视频总包数恰好等于 `--max-packets` 时，当前按 `scanned_packets >= max_packets` 推断为截断，也会剔除排序后末尾 `has_b_frames` 个 PTS 点；
  2. 多级/金字塔 B 帧或剩余点数不足 `3` 时的截断剔除策略待后续评估。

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
tests/             单元与集成测试（动态生成临时样本，不提交素材）
scripts/           环境检查脚本
workspace/         本地素材与输出（已加入 .gitignore，不提交）
```

## License

MIT
