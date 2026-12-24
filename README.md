# davinci-ai-cut

以用户文案为准的口播粗剪命令行工具，面向 DaVinci Resolve 免费版（仅通过 FCPXML、SRT 等文件导入对接，不依赖外部脚本接口和 Studio 功能）。

## 当前进度

按照 [AGENTS.md](AGENTS.md) 约定顺序推进，做到哪个模块建哪个目录：

1. `video_probe`：**已实现**（CLI 子命令 `probe`）
2. `video_transcribe`：未开始（计划使用 `mlx-whisper`）
3. `silence_report`：未开始
4. `fcpxml_builder`：未开始（完成后暂停实测）
5. `subtitle_align`：未开始（完成后暂停实测）
6. `cover_extract`：未开始
7. `reference_analyze`：未开始
8. `video_review`：未开始（完成后暂停实测）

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
- `width` / `height`：编码物理宽高（像素）
- `rotation`：旋转角度（优先读取 `Display Matrix`，缺失时回退 `tags.rotate`；无旋转为 `0`）
- `display_width` / `display_height`：应用旋转角度后的显示宽高（暂未对非 `1:1` SAR 做缩放）
- `frame_rate`：规范帧率分数字符串（优先取 `avg_frame_rate`，无效时回退 `r_frame_rate`）
- `avg_frame_rate` / `r_frame_rate`：`ffprobe` 返回的两个原始值
- `video_codec` / `audio_codec` / `has_audio`：主视频/音频流编码及音频存在状态（跳过 `attached_pic` 封面流）
- `suspected_vfr` / `deep_vfr_checked` / `scanned_packets` / `vfr_reasons`：疑似可变帧率检测结果与原因明细；计算帧间隔前先按 PTS 排序，避免 B 帧解码顺序误判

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
