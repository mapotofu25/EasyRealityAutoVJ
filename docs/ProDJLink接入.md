# ProDJ Link 只读接入

AutoVJ 的 DJ 数据源新增 **ProDJ Link（CDJ / XDJ）**。它在运行 DJ 软件的电脑上充当一个只读虚拟播放器，接收 CDJ / XDJ 的状态，并把曲目信息、BPM 与播放位置接到现有的 DJ 跟随、曲目匹配和码表时间线。

## 使用

1. 关闭 rekordbox、VJVision 的 ProDJ Link worker，或任何占用 UDP **50000 / 50001 / 50002** 的程序；同一张网卡上只能有一个虚拟播放器监听这三个端口。
2. CDJ / XDJ 与运行 AutoVJ 的电脑接入同一个局域网；第一次启动时播放器可能要求确认「未加密连接（Unencrypted connection）」，核对虚拟设备名 `EasyRealityAutoVJ` 与机号再确认。
3. 打开 AutoVJ →「音频与 DJ」→「DJ 数据源」→ 选择「ProDJ Link（CDJ / XDJ）」→ 应用。
4. 正常播放 CDJ；在「DJ 数据监视器」确认曲目和进度，其余跟随、锁定 Deck、时间偏移与码表识别沿用已有 DJ 流程。

Windows 防火墙需允许 AutoVJ 在专用网络收发 UDP **50000–50002**。如果局域网设备较多，建议将演出机放在独立的 DJ LAN，不要与场馆公共 Wi-Fi 混用。

## 读取内容与边界

- 状态：播放 / 暂停、已加载、On Air、Tempo Master、Sync、BPM、pitch、拍号 / 小节内拍位、Loop（开/关、拍数、起止位置）、track ID、来源槽位（CD / SD / USB 1 / USB 2 / Collection）。Loop 只在 CDJ-3000 扩展状态（>= 0x1ca）中读取：起点 `0x1b6`、终点 `0x1be`、拍数 `0x1c8`，终点非零判定为激活。
- 元数据：通过播放器 dbserver 读取曲名、艺人、专辑、流派、调性、时长、BPM，并异步获取封面 JPEG/PNG。仅在曲目变化时请求，未使用的媒体列表 / Cue / 波形查询不会发送，避免启动时冲刷播放器。
- 位置：CDJ-3000 系列使用 UDP 50001 的绝对位置包，并在两次包之间按当前拍速外推；旧款无绝对位置包时仍可读曲名/BPM/播放状态，但不会猜测精确播放位置。
- AutoVJ 的 DJ 模型是四 Deck，因此只显示 **播放器 1–4**；5–6 号播放器仍参与占用号检测，但不会出现在监视器。
- 不提供通道推子、EQ、交叉推子、循环、Cue 或曲库控制。若网络上没有任何 On Air/Gate 标记，适配器会退回到以「正在播放」判断在播；如果混音台报告 On Air，则优先按 On Air 判断。多台同时 On Air 时，在产生明显主路前保持当前 Deck，避免跟错正在混音的曲目。
- **不保证列出 Playlist、不修改播放器库、不写入 U 盘、不加载曲目。**

## 实现与调优

- `src/dj/adapters/prodjlink.py`：UDP 发现、虚拟 CDJ 握手、状态/位置解析、dbserver 元数据 worker、控制台 Hub 发布。HELLO 后按 1→2→3 机号认领，认领步进 90 ms；周期公告使用 0x06 keep-alive 模板（而不是 0x0a HELLO）。这是 CDJ-3000X 上能收到完整状态的关键；与 VJVision 已调好的 ProDJ Link 行为一致。
- 先被动监听：看到两台 CDJ 即提前认领，否则约 1.2 秒后选空闲 1–4 号机；1–4 都被占用时回退到 5–9 号，状态仍可接收但不保证元数据查询。
- CDJ-3000X 刚加入虚拟播放器后可能短暂上报 `trackId=0`：适配器对同一 Deck 保留上一份元数据最多 10 秒，避免丢封面/曲名；切到真正的新曲目或超时后立即清空，不用上一首位置驱动新曲。
- dbserver 按 **Deck + 来源槽位 + 曲目** 去重，同一 U 盘在两台 CDJ 上共用时可分别取得元数据；会话使用认领到的虚拟播放器号作为客户端号。
- 只有认领完成后才查询 dbserver；失败按 0.5 / 1 / 2 / 4 / 8 / 10 秒退避重试，避免 CDJ 启动瞬态把一首歌的元数据永久标记为失败。
- 依赖：新增纯 Python 的 `construct==2.10.70`（MIT）用于 dbserver 二进制布局；dbserver schema / 元数据字段解码改编自 Apache-2.0 的 `python-prodj-link`，署名与许可在 [`third_party/prodjlink/`](../third_party/prodjlink/README.md) 与 [`NOTICE.md`](../NOTICE.md)。

## 验证范围

- 已做离线测试：状态包字段、绝对位置、握手包形状/机号选择、Hub 发布、DJ normalize/Follow 跟随、`trackId=0` 缓冲，以及本机 TCP loopback 假 dbserver 的元数据 + 封面完整往返（`tests/test_prodjlink.py`）。
- 已做适配器后台线程 + loopback 假播放器端到端测试：自动发现 → 认领 → 状态 → 元数据/封面 → Hub → Follow。
- **2026-12-25 真机验收通过**（两台 CDJ-3000X，Dell 笔记本同一局域网，局域网内另有 rekordbox 提供 Collection 的 dbserver）：自动认领机号 1；Deck 3 播放 `LAPSE — Alstroemeria Records`（专辑 `Nachtansicht`、House、2A、273 s、3960 字节封面）时跟随判定为 `follow / leading`，BPM 随 pitch 从 127.36 到 128.00，进度连续推进；暂停后变为 `fade / paused` 且进度冻结，恢复后重新 `follow`。两台同时播放同曲时保持当前 Deck（`no_clear_lead`），Deck 3 停止后切到 Deck 2 并 `follow`；Deck 2 换曲后立即清掉旧曲并读到 `Visions — ayame`（`POP | CULTURE 4`、House、3B、285 s、4195 字节封面、BPM≈128.32），0.5 s 左右即进入跟随。
- 该次真机发现并修正了两个仅在真实设备出现的问题：CDJ-3000X 的 pitch 实际在状态包 `0x8c`（参考解析的 `0x8d` 会读出约 254× 的速度）；认领前的 dbserver 请求失败后必须有重试窗口。修正后复测通过；无关旧款 CDJ 的未验证固件行为仍需单独确认。
