# Easy Reality AutoVJ 1.7 正式版

AutoVJ 是一款 Windows 现场 VJ 软件。它能通过音频指纹或 DJ 软件识别当前曲目，跟着节拍和歌曲段落切换画面，也能按预先编好的码表逐拍演出。

**[下载 1.7 正式版与查看完整更新内容](https://github.com/mapotofu25/EasyRealityAutoVJ/releases/tag/v1.7)** · [快速上手](#快速上手) · [快捷键](#快捷键) · [问题反馈](https://github.com/mapotofu25/EasyRealityAutoVJ/issues)

Easy Reality AutoVJ for Windows syncs live visuals to music using audio fingerprints, DJ data and cue sheets. It supports multi-screen mapping and NDI / Spout output to OBS and Resolume.

## 下载

**只在一台 Windows 电脑上演出，下载第一项即可。** AutoVJ 内置曲库扫描功能，其他程序按需选择。

| 程序 | 平台 | 用途 |
|---|---|---|
| [AutoVJ 1.7 · 演出主程序](https://github.com/mapotofu25/EasyRealityAutoVJ/releases/download/v1.7/EasyRealityAutoVJ_1.7.zip) | Windows x64 | 扫描曲库、识别歌曲、自动演出和输出画面 |
| [Cue 1.6 · 码表编辑器](https://github.com/mapotofu25/EasyRealityAutoVJ/releases/download/v1.6/EasyRealityCue_1.6.zip) | Windows x64 | 逐拍安排素材和转场，导出 `.ercue` |
| [Send 1.6 · 发送端](https://github.com/mapotofu25/EasyRealityAutoVJ/releases/download/v1.6/EasyRealitySend_1.6.exe) | Windows x64 | 从放歌机向演出机发送音频和 DJ 数据 |
| [Library 1.6 · 曲库分析](https://github.com/mapotofu25/EasyRealityAutoVJ/releases/download/v1.6/EasyRealityLibrary_1.6.exe) | Windows x64 | 在另一台电脑上扫描歌曲，导出 `.eravjlib` |
| [Library 1.6 · 曲库分析](https://github.com/mapotofu25/EasyRealityAutoVJ/releases/download/v1.6/EasyRealityLibrary-1.6-macOS-x86_64.zip) | macOS · Intel | 分析歌曲并导出 Windows 演出机可导入的曲库 |
| [Library 1.6 · 曲库分析](https://github.com/mapotofu25/EasyRealityAutoVJ/releases/download/v1.6/EasyRealityLibrary-1.6-macOS-arm64.zip) | macOS · Apple Silicon | 同上，**尚未完成实机验证** |

Windows 的 ZIP 请完整解压后运行，Send 和 Library 的 EXE 可直接启动，无需安装 Python。Mac 用户可在「关于本机」查看芯片类型，下载对应的 Library 版本。

升级前请备份工程、配置和曲库，保留原素材目录。首次使用请将素材存储位置设在程序目录之外。

## 快速上手

1. **检查输入**　打开「音频与 DJ」，选择系统声音、麦克风、线路输入、ASIO 或局域网音频，播放音乐并确认电平表有反应。
2. **准备歌曲**　在「音乐曲库」导入并扫描歌曲，或直接导入 Library 导出的 `.eravjlib`。
3. **准备画面**　在「素材库」导入视频或图片，扫描视频并把素材分配到图层。
4. **开始演出**　点击「开始自动 VJ」，在输出预览里检查画面、当前段落和剩余拍数。
5. **连接现场设备**　按需选择窗口、显示器、NDI 或 Spout 输出，使用 OBS 或 Resolume 时再检查接收端画面。

有编好的码表时，在「码表」页导入 `.ercue` 并绑定图层。没有码表时，AutoVJ 也能按音乐自动选材。

详细步骤见 AutoVJ 压缩包中的 **`使用说明.html`**，支持中英文切换、搜索和截图放大，内含 VirtualDJ 与 djay Pro 连接教程。

## 1.7 演出功能

### DJ 联动

- 可直连 VirtualDJ 或 djay Pro，也可接收 Send 转发的数据，音频和 DJ 数据能分别选来源。
- 可在「音频与 DJ → DJ 数据源」选择 **ProDJ Link（CDJ / XDJ）** 只读接入：读取同一局域网内播放器的播放/暂停、On Air、BPM、节拍、Loop、播放位置、曲名/艺人/专辑/调性/时长与封面；不改曲库、不发送播放或推子控制。需退出 rekordbox 或占用 UDP 50000–50002 的程序，详见 [ProDJ Link 接入](docs/ProDJLink接入.md)。
- 「DJ 数据监视器」可查看各 Deck 的曲目、进度、BPM、推子、EQ 和匹配结果。
- 混音时自动跟随主路，也可以锁定 Deck、测量并调整时间偏移。
- 确认歌曲版本一致后才自动启用码表，避免同名混音版误触发。
- DJ Filter 可控制固定或随机画面效果，旋钮回中后恢复原设置。

### Build Up 与 Drop

- 扫描歌曲时自动识别适合演出的 Build Up，完成后显示有演出标记的歌曲数量。
- 可预览效果、选择参与图层和调节强度，随机模式下每段抽取一种效果并同步到各屏。
- Build Up 与 Drop 之间遇到 8 拍或 16 拍低能量过渡时，自动背景暂时关闭，前景换用低动态素材逐拍闪动，进入 Drop 时恢复。
- 遇到弱起的 Drop，前 8 拍采用同样的演出方式，第 9 拍恢复。
- KV 和码表图层独立运行，不受上述过渡效果影响。

### 素材与多屏输出

- 自动选材结合整段视频的动态强度和歌曲能量，优先轮换未播放的素材。
- 演出时可在后台扫描新增歌曲和视频，「异常素材」可集中定位、重新关联或重扫。
- 多屏单路输出可用 Mapping 画布摆放、裁切、旋转、镜像和复用各屏，调整层级和透明度。
- 支持 DXV 解码、Alpha 透明输出，以及径向模糊、镜头扭曲、黑白渐变等后期效果。
- 部分后期效果和 Mapping 合成支持 GPU 加速，必要时自动回退到 CPU。

### 多屏叠加与图层复用

- 多屏多路模式提供「输出画布（多路 Mapping）」，集中预览所有输出屏并在画布上直接拖动叠加屏。主屏、独立屏、切分屏可以互相叠加，支持链式叠加，被叠加的屏保留自己的独立输出。
- 叠加可设置目标屏、参与输出、锁定位置、位置 X/Y、尺寸 W/H、不透明度、前后顺序、裁切、旋转、水平/垂直镜像、恢复源尺寸和重置叠加。
- 同一图层可复用到多块屏幕共享播放与解码，每块屏独立保存图层顺序、按屏显隐和 Solo；新建独立屏可一键复用主屏图层。
- 「视频速度跟随音乐」和「径向频谱」支持逐屏独立开关（含多屏下的主屏），全局设置作为默认值。
- 新建屏幕继承主屏的 Spout / NDI 输出开关，切分屏也可单独开关 Spout / NDI。

## 快捷键

| 默认按键 | 操作 |
|---|---|
| `Ctrl+Space` | 开始或停止自动 VJ |
| `Ctrl+P` | 暂停或恢复自动切换 |
| `Ctrl+Shift+B` | 开关黑场 |
| `B+N` | 标记当前或下一段 Build Up 演出 |
| `Ctrl+B+N` | 取消当前或下一处演出标记 |
| `Ctrl+Shift+Space` | 将当前时刻同步为第一拍 |

演出标记会直接保存到曲库。升级后黑场默认键由 `Ctrl+B` 改为 `Ctrl+Shift+B`，自定义按键和生效范围请在快捷键设置中核对。

## 更新与反馈

在「更多 → 关于」中检查正式版更新，演出期间可延后提示。提交问题时可先预览运行环境和脱敏日志摘要，确认后打开 GitHub Issue 草稿。请勿上传私有素材、曲库或个人配置。

## 从源码运行 AutoVJ

Windows 下使用 64 位 Python 3.11 或更高版本，在仓库根目录执行以下命令。

```bat
python -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt
venv\Scripts\python.exe src\main.py
```

完整扫描和打包还需要模型与教程资源。仓库未包含全部权重，可从同版 AutoVJ 发行包的 `EasyRealityAutoVJ/_internal/` 目录补齐下列文件。

| 发行包内相对路径 | 源码目录 |
|---|---|
| `assets/models/`、`assets/tutorial/` | 仓库根目录下的同名路径 |
| `erlib/dj809/*.npz`、`erlib/dj2106/*.npz` | `src/erlib/dj809/`、`src/erlib/dj2106/` |
| `models/*.npz` | `src/models/` |

<details>
<summary>构建与隔离启动检查</summary>

构建脚本会递增构建号。请保留 `--isolated`，避免影响已有演出实例。

```bat
venv\Scripts\python.exe tools\build_exe.py
venv\Scripts\python.exe tools\smoke_exe.py 40 --isolated
venv\Scripts\python.exe tools\make_zip.py
```

</details>

### 源码入口

- [AutoVJ](src/main.py) · [Cue](EasyRealityCue/src/ercue/main.py) · [Library](EasyRealityLibrary/erlib_main.pyw) · [Library macOS](EasyRealityLibrary/macos/) · [Send](EasyRealitySend/lan_audio_sender.pyw)
- [贡献指南](CONTRIBUTING.md) · [开发环境](docs/开发环境.md) · [数据管理与便携工程](docs/数据管理与便携工程.md)

## 许可与署名

AutoVJ 源码采用 [MIT 许可证](LICENSE)，Cue 的许可见 [EasyRealityCue/LICENSE](EasyRealityCue/LICENSE)。发行包包含 mutagen（GPL-2.0-or-later）。第三方依赖与许可说明见 [NOTICE.md](NOTICE.md) 和各包附带的许可文件。「Easy Reality AutoVJ」名称与标识不随代码授权，请勿用于发布衍生版本。

## 致谢

- **[VJVision](https://github.com/ichiryu0021/VJVision)**（ichiryu，MIT）——音乐电池 ChargeBar 决策状态机、音频指纹峰值检测。
- **[KVJ / KDJ](https://github.com/kumoSleeping/KVJ)**（kumoSleeping，GPL-3.0）——变速识别与认歌判据；仅参考思路，未取用代码。
- **[Genre Police AutoVJ](https://github.com/lbnandy/genre-police-autovj)**（lbnandy，MIT）——演出前分析曲库 + 现场识别 + Spout / NDI 输出的整体思路。

小节检测使用 **Beat This!** 模型（MIT）。完整署名与许可见 [NOTICE.md](NOTICE.md)。

反馈 / 交流：QQ 群 **ERAVJ测试**（543643838）
项目：https://github.com/mapotofu25/EasyRealityAutoVJ
