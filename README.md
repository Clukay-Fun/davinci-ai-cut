# davinci-ai-cut

面向 DaVinci Resolve 的日更口播视频辅助工具。

目标是把原始口播视频、文案和可选参考视频，处理成可导入 DaVinci Resolve 的字幕、粗剪时间线和复核报告。

## 第一版模块

- `video_probe` 解析视频时长、分辨率、帧率、编码和音频信息
- `video_transcribe` 使用音频理解工具转写口播
- `subtitle_align` 用用户文案校正转写并生成 SRT
- `silence_report` 检测开头、结尾和明显停顿
- `fcpxml_builder` 生成可导入 DaVinci Resolve 的 FCPXML
- `video_review` 检查字幕截断、重影、黑边、挡脸等问题

## 目标输入

```text
原片.mov
文案.txt
参考视频.mp4（可选）
```

## 目标输出

```text
字幕.srt
粗剪时间线.fcpxml
粗剪预览.mp4
复核报告.md
```

## 设计原则

- 原始素材只读保留
- 每个模块可以单独运行
- 模块通过文件连接，不依赖 Media Workspace 工程
- 用户文案优先，识别不确定内容必须进入复核报告
- DaVinci Resolve 负责最终人工检查和导出

## 当前状态

项目刚完成初始化，先建立命令接口和测试结构，再逐步实现六个模块。
