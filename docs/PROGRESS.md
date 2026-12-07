# 开发进度

状态用词：**已实现**（代码在）· **已验证**（写明用什么验证）· **未验证**（写明原因）。
接手时以代码、`git status` 和实际测试为准，不要把本文件或其它 Agent 的说法当成已验证事实。

## 当前阶段（2026-12-07）

ERLIB 曲库分析 macOS 版移植，分支 `codex/macos-port`（基于 `30e99a1` / tag `v1.5fix2`，已推送到 origin，未合入 main）。
工作副本：用户 Mac 上的 `~/Desktop/ERLIB_macOS/01_源码`（Intel x86_64，macOS 26.7.3）。

| 项目 | 状态 |
| --- | --- |
| 按 Windows exe 重建 ERLIB 源码（25 个模块） | 已实现；**已验证**：`tools/erlib_bytecode_check.py` 结果「全部一致」（有意差异见 `ALLOW`） |
| Build Up 演出段手动标记（详情页按钮、放置吸附八拍、多段、双击删除、Esc 取消、写工作库、随包导出） | 已实现（来自 exe）；**已验证**：`tests/gui/test_song_detail.py::test_erlib_detail_build_up_marking_persists`（Linux 与 Mac，offscreen） |
| 9 类段落、16 小节（64 拍）拆分、ERLIB 自己的 beatgrid、模型文件 | 未改动；**已验证**：字节码核对 + `tests/test_erlib_macos_port.py`（类型表、模型 sha256） |
| macOS 数据目录（`~/Library/Application Support/AutoVJ`） | 已实现；**已验证**：入口单测，以及 Mac 上源码启动后的启动日志 |
| 导出包文件名/相对路径对齐 Windows 写法 | 已实现；**已验证**：单测（用了子目录和 NFD 文件名的真实 Mac 曲库**未验证**：测试曲都在同一目录、文件名是 ASCII） |
| 与 Windows 导出包一致（9 首，Mac 源码运行） | **已验证**（`tools/erlib_parity_check.py`，退出码 0）：234 个字段/块里 216 个逐字节一致，其余 18 个是段落 JSON 里浮点数的末位差异（`model_conf` 相对误差 ≤8.8e-8，`energy` ≤1.1e-15），段落边界、类型、档位、名称都相同；网格、指纹、波形、封面、fp_id、MD5、Build Up 全部一致 |
| 同上，Linux（onnxruntime 1.30.0） | **已验证**：结果与 Mac 相同 |
| 源码运行主窗口（Mac，cocoa） | **已验证**：启动日志显示窗口已显示，事件循环正常；sounddevice 有 2 个设备。交互截图**未验证**：远程会话没有屏幕录制权限 |
| ERLIB 相关回归测试 | **已验证**：Linux 与 Mac 都是 69 passed、1 xfailed（xfail 记录 exe 已知缺陷 D9） |
| `.app` 打包脚本 `tools/build_erlib_mac.py` | 已实现；在 CI 上使用（**已验证**，见下一行）。用户的 Mac 没装 Xcode 命令行工具，本机打包未做 |
| GitHub Actions 打包（`.github/workflows/erlib-macos.yml`，Intel + Apple Silicon：测试 → 打包 → `tools/erlib_mac_smoke.py`） | **已验证**（2026-12-07 run 47788591193）：两种架构的回归测试、打包、打包后冒烟（合成 128 BPM 扫描 → 导出 BPM 128、有段落；界面启动进事件循环）全部通过。产物 zip：Intel 72 MB，Apple Silicon 70 MB |
| 打包后一致性 + 冒烟（Intel `.app`，用户的 Mac） | **已验证**（CI run 47792563713 的产物）：`ERLIB_PARITY_ARGS` 退出码 0（`frozen=True`，结果与源码运行相同）；`tools/erlib_mac_smoke.py` 通过（cocoa 窗口显示，2 个音频设备）。报告在桌面 `03_测试报告/` |
| 发布 | 2026-12-07 已上传到 GitHub Release v1.5fix2（两种芯片各一个 zip，说明已更新；D11） |
| Apple Silicon 版 | CI 已构建并冒烟通过；真机（与 Windows 数据对比、人工使用）**未验证** |
| 最低系统版本 | PySide6 6.11 的 Qt 库要求 **macOS 15**（CI 产物里的 minos），Info.plist 已从 13.0 改为 15.0 |
| 试听播放（sounddevice → CoreAudio）实际出声 | 未验证：远程无法听声音，只确认设备能枚举到 |

## 未解决问题与风险
- D9：exe 自带的两类详情页缺陷（多段 BPM 不落盘；段落编辑框缺 11-18 修复），等用户决定是否修。
- 本分支的共享模块按 exe 回退，**AutoVJ 不能用本分支构建**（见 DECISIONS D2）。
- `tests/test_scan_perf.py` 依赖 `cv2`（AutoVJ 依赖），ERLIB 的 macOS 环境里没有，已跳过。
- `CONTRIBUTING.md` 要求的 `tools/_scan_dupdef.py`、`tools/_scan_locks.py` 在仓库里不存在（AGENTS.md 已记录），本次未运行。

## 下一步
1. ~~CI 打包并放进 `02_可用包/`~~（2026-12-07 已完成）。
2. ~~打包后一致性和冒烟~~（2026-12-07 已完成）。
3. 请用户在 Mac 上手动过一遍：导入文件夹、详情页试听、标记 Build Up、导出，并确认首次打开时的 Gatekeeper 提示。
4. 用户决定 D9 是否修。
