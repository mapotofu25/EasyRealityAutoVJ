# 项目长期记忆

给接手的 AI Agent（Claude、DeepSeek、OpenCode、Work Buddy 等）用：用户的长期要求、反复强调的事、重要限制和教训。
详细的「为什么」见 `docs/DECISIONS.md`，当前做到哪见 `docs/PROGRESS.md`，通用开发规范见根目录 `AGENTS.md`。
无法确认的历史标「待确认」，不要编造。

## 项目背景（来自 README / AGENTS.md，已核对代码）
- Easy Reality AutoVJ：Windows 现场演出用的实时 VJ 引擎。它用音频指纹认歌，再按码表和曲库预分析的节拍、能量段落自动切素材，通过 NDI/Spout 输出。
- **ERLIB 曲库分析**（`erlib_main.pyw` → `src/erlib/app.py`）：DJ 端的独立小工具。扫曲库后导出 `.eravjlib`
  （指纹、节拍网格、段落、波形、封面、手动 Build Up），供演出机认歌、按拍切素材。它和 AutoVJ 共用
  `beatgrid / sections / scan_core / phrase_* / type_* / fp / waveform*` 等模块。
- EasyRealityCue：独立的码表编辑器（`EasyRealityCue/`）。

## 用户的核心要求（ERLIB macOS 版，2026-12-07）
- 在 Mac 上**直接运行源码**、测试现有功能、定位平台相关问题并修改，最后构建**原生 macOS 版**；交付可运行的 `.app`、构建脚本和测试报告。
- **不得改变**：BPM 用 ERLIB 自己的 beatgrid；9 类段落；16 小节拆分；Build Up 演出段的手动标记；现有模型。
- **导出数据必须与 Windows 平台导出的一致**。测试素材：桌面上的专辑文件夹和 Windows 导出的 `测试.eravjlib`
  （副本放在 `~/Desktop/ERLIB_macOS/04_参考数据/`）。
- **以 Windows exe 为准**：仓库源码与 exe 不一致时，以 exe 的行为为准（用户原话「以exe为准」）。
- 桌面上只用**一个文件夹** `ERLIB_macOS/` 存放源码、可用包、报告等，并按类别分好，**不要到处乱放**；我的修改也同步进去，方便用户一次性复制。
- 文件夹内要有 AGENTS.md，以及长期记忆、进度、决策文档（本文件和同目录两份）。
- 只在用户指定的那台 Mac 上操作；**不要连接其他人的电脑**（用户明确要求过）。

## 反复踩到的坑与教训
- **仓库 HEAD ≠ 已发布 exe**。exe 由未推送的本地源码构建，不能想当然地认为 HEAD 就是发布版本。
  用 `tools/erlib_bytecode_check.py <exe>` 逐函数核对（需要 Python 3.12 + PyInstaller）。
- 共享模块不能简单整份替换成 exe 版，会让 AutoVJ 的调用报错。原则见 DECISIONS D2。
- macOS 没有 `%LOCALAPPDATA%`，由入口映射到 `~/Library/Application Support`（D3），不要在各模块里散改。
- `song_id` 是对本机绝对路径取 md5，换机器或换目录就会变，跨平台比对要按 `file_name` 配对。
- 段落里的 `model_conf` 在不同 CPU 上有 float32 末位差异，这是正常现象（D6），不要为了“完全一致”去截短精度。
- 用户的 Mac 是 Intel（x86_64），没有 Xcode 命令行工具：
  - onnxruntime 1.30 没有 x86_64 的 macOS wheel，要用 1.23.2（D5）；
  - PyInstaller 打包需要先装命令行工具（`xcode-select --install`）；
  - `/usr/bin/python3`、`git` 都只是占位程序，一调用就会弹安装框。Python 用 uv 安装：`~/.local/bin/uv`，Python 3.12.16。
- Iridium 操作提示：`ir cp` 不覆盖已存在的目标；`ir sh` 远程执行时要加 `< /dev/null`，否则命令可能卡在读 stdin。
- 扫描是并行的，worker 数为 `min(8, 核数//2)`；内存紧张的机器用 `ERLIB_SCAN_WORKERS=2`。

## 待确认
- exe 的原始本地源码是否还在用户的 Windows 机器上。如果能提交上来，应替换本分支的重建版（DECISIONS D1）。
- exe 自带的详情页缺陷是否要修（DECISIONS D9）。
- 本分支是否提交或推送，以及是否要和 main 的 1.5fix2 合并（DECISIONS D2）。
- 是否需要 Apple Silicon 版，以及在哪台机器上构建。
