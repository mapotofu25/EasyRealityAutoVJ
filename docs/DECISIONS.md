# 设计与技术决策记录

按主题记录「为什么这样做」。新增决策写在对应主题下，标注日期与状态（已确认 / 建议 / 待确认）。
改动这里涉及的代码前先读对应条目；推翻某条决策时保留原条目并注明被哪条取代。

---

## ERLIB 曲库分析 macOS 版（分支 `codex/macos-port`，2026-12-07）

### D1 以 Windows exe 为准，按字节码重建源码 —— 已确认（用户 2026-12-07「以exe为准」）
- **背景**：发布的 `ERLIB曲库分析_1.5fix2.exe` 不是由仓库任何一个提交构建的。逐函数比对字节码后发现，
  它混合了 `b1925ae`（11-21）、`2c1aaf8`（11-27）和 HEAD `30e99a1` 的模块，另有从未推送的本地改动
  （例如 `LibWriter.update_build_up`、详情页的「标记 Build Up 演出段」、`fp_id/file_md5/sections_auto` 三列）。
- **做法**：每个模块从最接近的提交出发，按 exe 的反汇编逐函数补齐，直到字节码相同（不比较行号与注释）。
  校验工具：`tools/erlib_bytecode_check.py <exe>`。
- **放弃的方案**：直接用 HEAD 移植（会丢掉 Build Up 标记，BPM 网格版本和段落口径也与 Windows 不同）；
  直接运行 exe 里提取的 .pyc（没有可维护的源码，无法改平台代码）。
- **以后要注意**：改 ERLIB 用到的分析模块后，先跑字节码核对，再跑真实音频比对（D6）。如果用户能提供 exe 的原始
  本地源码，应以原始源码替换重建版，再跑这两项核对（待确认：原始源码是否还在用户的 Windows 机器上）。

### D2 共享模块里「AutoVJ 专用、ERLIB 不调用」的部分保留 HEAD —— 已确认（实现决策）
- ERLIB 与 AutoVJ 共用 `fp / sections / config / waveform / erlib.transfer`。exe 里这些模块比 HEAD 旧，
  缺少 AutoVJ 在用的接口：`fp.match(lock_sid=)`、`sections.section_flash_policy` 等、
  `waveform_load(cache_dir=)`、事务式 `transfer.import_into`。全换成 exe 版会让 AutoVJ 报 TypeError 或 ImportError。
- 这些差异是纯增量，或在 ERLIB 的调用参数下走与 exe 相同的分支（已逐条核对，理由写在
  `tools/erlib_bytecode_check.py` 的 `ALLOW` 里）。
- 影响分析结果的共享模块（`beatgrid / scan_core / section_ui / erlib.*`）一律按 exe。**因此本分支上的 AutoVJ
  分析口径（BPM 倍频守卫、scan_core 的 defrag 标注、段落编辑框的 11-18 修复）回到了 exe 的版本**；
  不要把本分支直接合入 main，也不要用本分支构建 AutoVJ。合并前需要和 main 的 1.5fix2 逐项对齐。

### D3 macOS 数据目录：入口设置 `LOCALAPPDATA` —— 已确认（实现决策）
- ERLIB 各模块把数据目录写成 `%LOCALAPPDATA%\AutoVJ`（工作库、`erlib_ui.ini`、启动日志、波形缓存、
  `erlib_settings.json` 的 seg_mode）。`erlib_main.pyw` 在 macOS 上、该变量未设置时，把它设为
  `~/Library/Application Support`，所有模块的字节码保持与 exe 一致。显式设置的值（测试隔离）不覆盖。
- 放弃的方案：在每个模块里加 `sys.platform` 分支（改动面大，且会破坏 D1 的逐函数一致）。

### D4 导出包里的文件名统一成 Windows 写法 —— 已确认（实现决策）
- `transfer._portable_names`：在非 Windows 平台导出时，`rel_path` 的分隔符统一成 `\`，`rel_path/file_name`
  转成 NFC（macOS 文件名可能是 NFD，例如日文浊音）。标签（title/artist）不动。工作库保留本机写法，因为试听要靠它找文件。
- `song_id = md5(绝对路径)[:8]` 天生依赖机器与目录（Windows 上换目录也会变），不做跨平台统一；比对按 `file_name` 配对。

### D5 Intel Mac 使用 onnxruntime 1.23.2 —— 已确认（实现决策）
- onnxruntime 1.30.0（与 exe 相同）只有 arm64 的 macOS wheel；x86_64 能用的最后一版是 1.23.2。
- 实测：9 首测试曲上，1.23.2 得到的网格（BPM、锚点、相位、峰值）与 Windows（1.30.0）逐字节一致。
- Apple Silicon 上仍用 1.30.0（`requirements-erlib-macos.txt` 用环境标记区分）。

### D6 一致性判据：结构逐值相等，float32 末位允许 ≤1e-6 —— 已确认（实现决策）
- `tools/erlib_parity_check.py` 无界面地走「导入 → 扫描 → 导出」，与参考包按 `file_name` 配对比较全部列
  （指纹、波形、封面取 sha256）。
- 段落里的 `model_conf`（类型模型置信度）走 numpy/OpenBLAS 的 float32 矩阵乘。OpenBLAS 按 CPU 选内核，求和顺序不同，
  所以末几位会变（最大相对误差实测 8.8e-8；同一个 exe 换一台 CPU 不同的 Windows 机器也会这样）。这类差异单独列出，
  不算结构差异。`energy` 也有同类差异，但小得多（≤1.1e-15）。段落边界、类型、档位、名称以及其它所有列必须逐值相等。
- 放弃的方案：导出时把浮点截短（会和 Windows 版导出的精度不一致）。

### D7 产物形态：onedir `.app`、ad-hoc 签名、按架构分别构建 —— 已确认（实现决策）
- `tools/build_erlib_mac.py` 复用 Windows 版 `build_erlib_exe.py` 的 hiddenimports、excludes 和模型清单，两边打进去的内容一致。
- macOS 不用 onefile（没有解压步骤，启动更快）。没有开发者证书，只做 ad-hoc 签名：下载后首次打开要在「系统设置 → 隐私与安全性」里点「仍要打开」
  （macOS 15 起右键 → 打开已不能放行），或 `xattr -dr com.apple.quarantine`。
- numpy 和 onnxruntime 的 wheel 分架构，做不了 universal2。Intel 版在 Intel Mac 上构建，Apple Silicon 版要在 Apple Silicon Mac 上用同一脚本构建。
- 构建需要 Xcode 命令行工具：PyInstaller 要调用 `lipo` 和 `install_name_tool`。

### D8 打包产物的自检钩子 —— 已确认（实现决策）
- 环境变量 `ERLIB_PARITY_ARGS='["<曲库>","<参考包>","--out","<目录>"]'` 时，入口不开窗口，直接用包内自带的
  Python 和库跑 D6 的比对，报告写到 `<目录>/report.txt`。用来验证「打包后」与 Windows 一致，而不只是源码运行时一致。

### D9 exe 已知缺陷暂不修 —— 待确认（等用户决定）
- 详情页右键切出多段 BPM 后点「保存」：提示“已保存”，但多段 BPM 没有写入。原因是 `_refresh_grid_preview` 把 `self._grid`
  换成了含手动分段的预览网格，保存时拿它当“自动结果”比较，判为未改动。HEAD 后来修过这个问题。
- `section_ui` 按 exe 回退后，也没有 11-18 的两处修复（切换吸附粒度会清空默认段；normalize 丢行时出现幽灵行）。
- 现状：按 D1 保持与 exe 一致，用 `tests/gui/test_song_detail.py::test_erlib_detail_tempo_segments_saved`（xfail strict）记录。
  修复不会影响分析和导出数据，是否修由用户决定。

### D10 用 GitHub Actions 打两种架构的 `.app` —— 已确认（用户 2026-12-07 同意）
- 用户的 Mac 没装 Xcode 命令行工具，而且手头没有 Apple Silicon 的机器。CI 用 `macos-15-intel`（x86_64）和
  `macos-15`（arm64）两种 runner 分别测试、打包、冒烟；产物放在 Actions artifact 里，不发 Release。
- 节拍模型不入库：CI 从已发布的 `v1.5fix2` AutoVJ 包里解出 `small0_fixed.onnx`，并校验 sha256（与 exe 内的相同），不额外上传文件。
- CI 拿不到版权音乐，只做冒烟（合成 128 BPM 音频扫描 + 界面启动，`tools/erlib_mac_smoke.py`）。和 Windows 的数据一致性
  仍然在有测试曲库的机器上，用打包好的 app 跑 `ERLIB_PARITY_ARGS`（D8）。
- 仓库是公开的，提交里不写人名、机器名。
- 放弃的方案：只在本机打包（要装命令行工具，也打不出 Apple Silicon 版）。

### D11 发布：两种芯片分开放进 v1.5fix2 Release —— 已确认（用户 2026-12-07「两个吧」）
- 资产名 `ERLIB_macOS_Intel_1.5fix2.zip`、`ERLIB_macOS_AppleSilicon_1.5fix2.zip`。文件名用 ASCII，和现有资产风格一致；zip 内的 app 名仍为中文。
- 文件就是 CI run 47792563713（提交 `332e493`）的产物，没有重新打包。Intel 版做过真机一致性验证；Apple Silicon 版只做过 CI 冒烟。
- 放弃的方案：合成一个 zip（下载量翻倍）；只发 Intel 版（M 系列 Mac 要靠 Rosetta 运行，比较慢）。
- 原 Release 说明保留，只增加了 macOS 下载与使用小节。
