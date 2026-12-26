# AGENTS.md

## 项目目标

davinci-ai-cut：以用户文案为准的口播粗剪命令行工具。
输入视频和文案，输出字幕、检查报告和可导入达芬奇的时间线。

## 环境约束

- 达芬奇 **免费版**：只通过文件导入对接（FCPXML、SRT），不依赖外部脚本接口和 Studio 功能。
- 开发机：macOS，Apple M2。
- Python 3.12，用 `uv` 管理依赖；依赖只写在 `pyproject.toml`，`uv.lock` 提交到 Git。
- 视频处理用系统的 `ffmpeg` / `ffprobe`；语音转写使用本地单一引擎 SenseVoice INT8（`sherpa-onnx==2.0.1` + 单一模型 `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17`，Python CPU 本地离线推理，默认 2 线程，`language="zh"`，关闭 ITN）。
- 复用用户已有本地模型目录（通过 `--model-dir` 或环境变量 `DAVINCI_AI_CUT_SENSEVOICE_MODEL_DIR` 显式指定），不硬编码个人路径，不自动联网下载，不使用云端识别 API，不引入双引擎架构。

## 目录结构

```
src/davinci_ai_cut/
  cli.py           命令行入口
  common/          时间码、帧率、数据结构
  <模块>/          各功能模块
tests/             测试
docs/              设计说明
scripts/           辅助脚本
workspace/         素材和输出，不提交
```

不创建空目录和占位模块，做到哪个建哪个。

## 模块与顺序

全部都要实现，按以下顺序：

1. `video_probe`：时长、分辨率、帧率、编码、是否有音频、是否疑似可变帧率
2. `video_transcribe`：带时间码的转写文本、`.srt`
3. `silence_report`：停顿时间段
4. `fcpxml_builder`：按剪辑规则生成时间线
5. `subtitle_align`：以文案为准的 `.srt`、差异报告
6. `cover_extract`：PNG 封面候选
7. `reference_analyze`：剪切点、节奏、字幕位置报告
8. `video_review`：字幕截断、重影、挡脸、黑边检查报告

第 4、5、8 项完成后暂停，等用户实测确认。

## 工作流程

1. 先读相关文件，给出计划（改哪些文件、怎么验证），**用户确认后再改**。
2. 一次只做一个模块，在 `feat/<模块名>` 分支开发。
3. 写代码和测试，更新 README。
4. 检查通过后提交，不直接向 `main` 推送未验证的代码。

## 常用命令

```bash
uv sync
uv run davinci-ai-cut --help
uv run pytest
uv run ruff check
uv run ruff format --check
```

## 代码约定

- 模块之间通过明确的数据结构或 JSON 文件传递结果，每个模块可单独运行。
- 时间换算统一放在 `common/`；帧率用分数表示（如 30000/1001），不用四舍五入的小数。
- 不覆盖、不修改原始素材。
- 剪辑阈值（停顿时长、前后保留量等）做成参数，不写死。
- 转录产物（`schema_version = "1.1"`）必须在 `source` 中记录 `source_file_sha256` 与 `file_size_bytes`；下游自动剪辑模块须核对素材身份并拒绝缺少身份或覆盖审计的历史 JSON。
- `16kHz` 单声道 WAV 仅用于 ASR 与声学分析；人工试听使用原生采样率/声道无损 PCM；`silence_report` 只输出裁切时间区间，后续 `fcpxml_builder` 必须引用原始音视频素材。
- 出错时给出清楚的提示并以非零状态退出。
- 新增第三方依赖前说明理由。

## 文案对齐规则

- 字幕文字以用户文案为准，时间码来自转写结果。
- 漏读、改口、多读、重复录制都写进差异报告，不静默处理。
- 不自行改写、润色用户文案。

## 完成标准

一个模块只有同时满足以下条件才算完成：

- 有实际实现，可从命令行运行。
- 有测试，覆盖正常和异常输入。
- `pytest` 和 `ruff` 通过。
- 时间线和字幕类输出，经用户在达芬奇中导入确认。

## 禁止事项

- 用空实现、写死的假结果、跳过或删除测试来充数。
- 把占位文件说成“已完成”。
- 未经同意上传视频或画面到在线服务，或调用付费接口。
- 提交素材、模型权重、密钥。
- 执行强制推送或改写 Git 历史。

## 汇报格式

每次做完说明：

- 改了哪些文件
- 运行了哪些命令，附原始输出中的关键结果
- 哪些没做、没验证或有风险
