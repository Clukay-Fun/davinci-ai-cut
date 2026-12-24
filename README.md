# davinci-ai-cut

面向 DaVinci Resolve 的日更口播视频辅助工具。输入原始口播、文案和可选参考视频，输出字幕、粗剪时间线、封面候选和复核报告。

## 能做什么

- 解析视频参数
- 使用音频理解工具转写口播
- 按用户文案对齐并生成 SRT
- 检测开头、结尾和明显停顿
- 抽取封面候选帧
- 分析参考视频的基础节奏和剪切点
- 生成可导入 DaVinci Resolve 的 FCPXML
- 检查字幕截断、重影、黑边和挡脸

## 安装

```bash
git clone https://github.com/Clukay-Fun/davinci-ai-cut.git
cd davinci-ai-cut
python3 -m venv .venv
source .venv/bin/activate
python scripts/check_env.py
```

FFmpeg 和 FFprobe 需要提前安装并在 PATH 中可用。

## 排错

运行 `python scripts/check_env.py` 检查 FFmpeg。需要检查转写模型时运行 `python scripts/check_env.py --model <模型模块名>`。如果模型未安装，先按对应模型的安装说明配置，再重复检查。

如果 DaVinci 无法读取 FCPXML，先确认素材路径没有被移动，再单独导入生成的 SRT。

## 目录结构

| 路径 | 用途 |
| --- | --- |
| `src/video_probe/` | 解析视频元数据 |
| `src/video_transcribe/` | 音频转写接口 |
| `src/subtitle_align/` | 文案与转写时间码对齐 |
| `src/silence_report/` | 停顿检测与报告 |
| `src/cover_extract/` | 封面候选抽帧 |
| `src/reference_analyze/` | 参考视频分析 |
| `src/fcpxml_builder/` | 生成 DaVinci 可导入时间线 |
| `src/video_review/` | 视觉复核报告 |
| `scripts/check_env.py` | 检查 FFmpeg 和转写模型环境 |
| `tests/` | 自动化测试 |
| `docs/` | 设计和使用文档 |
| `requirements.lock` | 当前依赖锁定说明 |

## 第一版不做什么

- 不直接操作 DaVinci Resolve 图形界面
- 不生成或维护 Media Workspace 工程
- 不擅自改写用户文案和观点
- 不自动猜测复杂 B-roll、动画和调色
- 不覆盖原始视频和原始字幕

## License

MIT
