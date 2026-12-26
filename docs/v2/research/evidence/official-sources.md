# 资料边界与本机接口定位

本机为 macOS 27.2.1 arm64，Apple M2，Resolve Free 产品名 DaVinci Resolve，Lua 读回版本 21.2.2.9。[本机接口摘要及文件指纹](../resolve/calls.md#local-api-txt) · [内部运行记录](../resolve/calls.md#connect-log) · [AppleScript 版本](../resolve/calls.md#applescript-version-log)

## 官方资料

- Blackmagic [21.1 桌面功能表，第 4 页](https://documents.blackmagicdesign.com/SupportNotes/DaVinci_Resolve_Studio_21_Features.pdf#page=4) 将 Scripting API、AI Assistants、后台渲染及分析列为 Studio，Fusion 效果与标题可用。[第 11 页脚注 7](https://documents.blackmagicdesign.com/SupportNotes/DaVinci_Resolve_Studio_21_Features.pdf#page=11) 另有限定 Mac App Store 安装的说明。该表版本早于本机，不能据此否定本机 Workspace 和 Console 内部运行的实测，也不能反推 Free 有通用外部连接。
- [第 5 页](https://documents.blackmagicdesign.com/SupportNotes/DaVinci_Resolve_Studio_21_Features.pdf#page=5) 桌面版支持关键帧、字幕、Fairlight 效果及自动化。功能在软件中存在，与 Lua 是否暴露批量写入接口分别核实。
- [第 7 页](https://documents.blackmagicdesign.com/SupportNotes/DaVinci_Resolve_Studio_21_Features.pdf#page=7) IntelliTrack Point Tracker 列为 Studio。[第 8 页](https://documents.blackmagicdesign.com/SupportNotes/DaVinci_Resolve_Studio_21_Features.pdf#page=8) Beauty 与 Face Refinement 列为 Studio。[第 9 页](https://documents.blackmagicdesign.com/SupportNotes/DaVinci_Resolve_Studio_21_Features.pdf#page=9) Voice Isolation 列为 Studio，Dialogue Leveler 另列为可用。后者不同于本次添加的 Dialogue Processor。
- [官方参考手册，外部脚本偏好](https://documents.blackmagicdesign.com/UserManuals/DaVinciResolveReferenceManual.pdf#page=106) 结合本机脚本说明及外部探针判定直连边界。未修改外部脚本、安全或网络偏好，未试用 Studio。资料链接随厂商更新可能改页。

## 本机文档

以下路径为本机安装时随附，未复制发行包。路径用 `<RESOLVE_DEVELOPER>` 代指安装包的开发资料目录。

- `Scripting/README.md`（仅本机随附），2026-11-16 版，查 Internal Scripting、External Scripting、Fusion、ApplyGradeFromDRX。在替换调色图后重新获取图对象。
- `Scripting/DaVinciResolveScript.pyi`（仅本机随附） 以本机签名定位 ImportTimelineFromFile、SetProperties、AddTransition、GetNodeGraph、SetCDL、ImportFusionComp、SetVoiceIsolationState。签名存在仅为实测候选。
- `FusionToolReference.md`（仅本机随附） 与 `FusionTools.md`（仅本机随附）。节点、样条及 CLS 具体行号见 [Fusion 核对笔记](fusion-notes.md)。
