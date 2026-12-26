# DaVinci AI Cut V2.0 预研归档

**审查结论待 Tu 确认。** B 版样片已通过 5 项人工检查，另 2 项待复听，0 项确认失败。八个 V1.0 模块继续冻结。这里归档已有试验和决策依据，未批准 V2.0 正式开发。

## 建议审查顺序

| 关注点 | 文档与原始依据 |
| --- | --- |
| 用户看到了什么，哪些还没听到 | [B 版人工验收](acceptance.md) · [预研集中报告](research/final-report.md) |
| 免费版的可控边界 | [技术报告](research/resolve-technical-report.md) · [48 项可点击证据索引](research/resolve/README.md) · [完整矩阵 CSV](research/resolve-capability-matrix.csv) |
| 字幕和调色能否改完再出片 | [首次建图](research/resolve/textdemo.lua) · [重开后修订](research/resolve/revise.lua) · [一次菜单触发](research/resolve/onepass.lua) · [音画测量](research/evidence/av/verification.md) |
| 何处需要人工兜底 | [内部同步重开时崩溃](research/resolve/calls.md#reopen-failure-txt) · [跟踪提前停止](research/resolve/calls.md#track-stop-txt) · [外部直连失败](research/resolve/calls.md#external-log) |
| 专业知识能复用多少 | [三个开源仓库审查](research/skills-audit.md) · [逐项复用建议](research/skills-reuse-matrix.csv) |
| 下一步设计如何取舍 | [规划阶段快照](planning.md) · [实测后的四层建议](research/V2-architecture-proposal.md) · [Edit Plan 数据示例](research/evidence/edit-plan.example.json) |
| V1.0 清理是否损及回归 | [实际清理报告](research/V1-cleanup-report.md) · [338 项处置](research/V1-cleanup-inventory.csv) · [56 条历史指纹](research/evidence/v1/historical-checks.csv) · [历史测试输出](research/evidence/v1/checks.md#tests-txt) |

## 归档边界

- [本地证据清单](research/evidence/local-only.md)按原研究目录列出未入库文件与原始 SHA-256。原片、字幕文件、图卡、预览、工程、预设、音频和所有截图留在本地。仓库不包含第三方 Skill 正文、模型或安装包。
- 归档保留原始结论、能力等级、失败记录和测量结果。规划、预研、后续人工验收按时间分开记录。预研日志中的“工作区干净”“未提交”和耗时均针对当时的工作。
- 原 Lua 试验有写入工程和启动渲染的操作，**仅供代码审查，勿在正式工程中运行**。Lua、辅助脚本和接口输出已隐去个人路径、运行地址和标识。部分字幕和图卡文字以等长的“字”替代，保留换行、金额示例和时间键。日志合并后不保留末尾空白，原始哈希只核对本地原件。
- `<LAB>` 代表本地试验目录，`<REPO>` 代表仓库根目录，`<UTILITY>`、`<LUT_ROOT>`、`<FUSION_LIB>`、`<RESOLVE_DEVELOPER>` 分别代表脚本、LUT、Fusion 库和厂商开发文档目录。归档没有部署这些脚本，也未执行新的 Resolve 或 ASR 试验。
- 矩阵中的证据路径相对 `research/`，同一格用 ` ; ` 分隔，`#` 后是 Markdown 小节。仅本地证据单列。所有归档文件的 SHA-256 见[清单](manifest.sha256)，在本目录执行 `shasum -a 256 -c manifest.sha256` 可离线核验。
