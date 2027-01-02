# -*- coding: utf-8 -*-
"""UI 文案词表：中文原文 → 英文。

设计说明
--------
本项目历史上 UI 里大量硬编码中文文案（约 335 条），逐个改成 tr("key") 调用
风险高、易漏、且切回中文时容易丢原文。这里改用**以中文原文为 key**的映射：

    i18n.retranslate(root) 遍历控件树 → 取控件当前文本 → 查本表 → setText(译文)

好处：不侵入原代码；切回中文直接把原文写回即可；新增控件只要中文文案一致，
加一条词条就自动生效。

⚠ 本表**只允许放用户可见的界面文案**。
   切勿放入「数据型字符串」——例如 tags_def 的『低动态』会被写进配置并参与
   曲风匹配，翻译它会让匹配失效。标签类双语显示请走 tags_def 的双语表。
"""

# 长文案统一用 Q 前缀（引用时清晰），短词直接用
ZH2EN = {
    '未锁定歌曲位置，未修改演出标记': 'No song position lock. Performance markers unchanged.',
    '本曲没有待取消的演出标记': 'No active or upcoming performance marker.',
    '本曲没有后续的 Build Up → Drop': 'No current or upcoming Build Up → Drop.',
    '这一段已有演出标记': 'This section is already marked.',
    '曲库已变更，请稍后重试': 'The music library changed. Try again.',
    '已取消演出标记': 'Performance marker removed',
    '已标记 Build Up 演出': 'Build Up performance marked',
    '{} · {:.2f} 秒 · {} 拍': '{} · {:.2f} s · {} beats',
    '演出标记修改失败，请检查曲库': 'Could not update performance markers. Check the music library.',
    '倍频修正': 'BPM ×½ / ×2',
    '只对自动识别的 BPM 尝试 ÷2 或 ×2；箭头可设置常用范围。': 'Try half or double of the detected BPM only. Use the arrow to set the preferred range.',
    '设置 BPM 范围…': 'Set BPM range…',
    'BPM 倍频修正范围': 'BPM octave correction range',
    '下限': 'Minimum',
    '上限': 'Maximum',
    '仅选择原速、÷2、×2；都不在范围内时保留原速。真实高速曲目也可能被折半。': 'Choose only the original tempo, half or double. Keep the original if none fits. Actual fast tracks may also be halved.',
    '下限必须小于上限': 'Minimum must be less than maximum',
    '人工优先': 'Manual override',
    '等待 BPM': 'Waiting for BPM',
    '确认中': 'Confirming',
    '范围外': 'Outside range',
    '原始 BPM：{:.1f}；常用范围：{:g}–{:g} BPM': 'Raw BPM: {:.1f}; preferred range: {:g}–{:g} BPM',
    '只对曲库识别不到的曲目生效；曲库曲目使用预分析 BPM。': 'Only applies to tracks not identified from the library; library tracks use their pre-analysed BPM.',
    '曲库曲目 · 不折算': 'Library track · no correction',
    '曲库已识别（ID {}）：使用曲库预分析的 BPM，倍频修正只对识别不到的曲目生效。': 'Identified from the library (ID {}): its pre-analysed BPM is used. Octave correction only applies to unidentified tracks.',
    '曲库：{} 首 · 已有节拍网格 {} 首': 'Library: {} tracks · {} with beat grids',

    "尚无码表。请在「码表」页导入 .ercue 包。": "No Cue packages. Import an .ercue package on the Cue page.",
    '接收局域网音频；发送机需运行 Easy Reality Send，防火墙需放行 UDP。设备栏填写端口（默认 47811）或发送机 IP。': 'Receive LAN audio. Run Easy Reality Send on the source computer and allow UDP through the firewall. Enter a port (default 47811) or the sender IP in Device.',
    '已清理 {} 首导入副本：指纹 {} 条，封面 {} 张。\n元数据备份：{}\n音乐文件已保留；重新导入时可选择「跳过这些」。': 'Removed {} imported copies: {} fingerprints and {} covers.\nMetadata backup: {}\nMusic files were kept. Choose Skip These when importing again.',
    '后处理：无生效效果': 'Post FX: inactive',
    '自动效果强度 = 全局强度（上限 60%）× 能量；能量低于 0.15 时休眠，达到 0.70 时满额。': 'Automatic intensity = global intensity (capped at 60%) × energy. Inactive below 0.15 energy; full scale at 0.70.',
    '{} 个包文件缺失，请定位文件或移除后重新导入。': '{} package files missing. Locate the files or remove and import them again.',
    '重算勾选曲目的 BPM、能量段落、波形与封面，覆盖旧分析。手动修改默认保留，可在确认框中选择重算；已导出的 .eravjlib 不受影响。': 'Reanalyze BPM, energy sections, waveforms and covers for checked tracks, replacing old results. Manual edits are preserved unless selected in the confirmation. Exported .eravjlib packages are unaffected.',
    '筛选文件名，回车应用': 'Filter filenames; press Enter to apply',
    '调整行高与封面大小': 'Adjust row height and cover size',

    '静音时切入，有声时切出；不参与自动选片。': 'Fade in on silence and out on audio; excluded from automatic clip selection.',
    '手动效果使用各自强度，不受全局强度影响。': 'Manual effects use their own intensity, independent of global intensity.',
    '上层覆盖下层。': 'Upper layers cover lower layers.',
    '自动轮换颜色；点击色卡可临时锁色。': 'Rotate colors automatically; click a swatch to lock its color temporarily.',
    "尚无码表。导入 .ercue 包，或使用 <a href='https://github.com/mapotofu25/EasyRealityAutoVJ/releases'>Easy Reality Cue</a> 制作。": "No Cue packages. Import an .ercue package or create one with <a href='https://github.com/mapotofu25/EasyRealityAutoVJ/releases'>Easy Reality Cue</a>.",

    # 简洁操作文案
    '用显卡解码 DXV 并加速部分后期效果。不支持时自动使用 CPU。DXV 解码在下次切换素材时生效。': 'Accelerate DXV decoding and selected effects on the GPU with CPU fallback. DXV changes apply on the next clip.',
    'GPU 加速（DXV 解码和部分后期效果）': 'GPU acceleration (DXV decoding and selected effects)',
    '主题、语言、快捷键、日志与关于': 'Theme, language, shortcuts, logs and About',
    '后台扫描素材标签，支持继续扫描。': 'Scan clip tags in the background; scanning can be resumed.',
    '仅显示当前收藏夹的素材': 'Show clips in the current collection only',
    '导入音乐并扫描 BPM、节拍网格和能量段落。': 'Import music and analyze BPM, beat grids and energy sections.',
    '双击素材发送到当前图层。拖放请在演出台操作。': 'Double-click a clip to send it to the current layer. Drag clips in Performance.',
    '设置本层与下层的混合方式。': 'Set how this layer blends with the layers below.',
    '关闭预览不影响输出窗口、Spout 或 NDI。': 'Disabling preview does not affect the output window, Spout or NDI.',
    '自动跟随设备采样率，也可手动指定。': 'Follow the device sample rate or select one manually.',
    '仅显示文件缺失的曲目': 'Show tracks with missing files only',
    '无节拍网格的曲目无法对齐八拍乐句，请扫描分析。': 'Analyze tracks without beat grids to enable eight-beat phrase alignment.',
    '青绿：已装载到图层；灰色：未装载。表名与装载状态见「来源」列。': 'Teal: loaded on a layer. Gray: not loaded. See Source for the package name and load status.',
    '后台扫描指纹、BPM、节拍网格和能量段落，跳过已有结果。': 'Analyze fingerprints, BPM, beat grids and energy sections in the background; skip existing results.',
    '导入 .eravjlib 曲库分析包': 'Import an .eravjlib analysis package',
    '点击切换前景 / 背景，影响自动选片。': 'Click to switch Foreground / Background for automatic clip selection.',
    '100% 保持比例完整显示；位置相对画面中心。仅修改当前图层中的此片段。': '100% fits the full image with its aspect ratio preserved. Position is relative to frame center. Applies to this clip on this layer only.',
    'BPM': 'BPM',
    '在资源管理器中定位 .ercue 文件': 'Locate the .ercue file in Explorer',
    '刷新码表包信息': 'Refresh Cue package information',
    '最近文件、绑定曲目、手动起拍与定位设置': 'Recent files, track binding, manual start and seek settings',
    '管理已导入的 Cue 包。编辑请使用 Easy Reality Cue。': 'Manage imported Cue packages. Edit them in Easy Reality Cue.',
    '将清理已解压的临时文件，不会删除原始 .ercue 文件。': 'Extracted temporary files will be cleared. Original .ercue files will be kept.',
    '监听 3 秒，将静音阈值设为底噪以上 3 dB。': 'Listen for 3 seconds and set the silence threshold 3 dB above the noise floor.',
    '静音切入': 'Fade in on silence',
    '有声切出': 'Fade out on audio',
    '自动：按能量段落切换素材池，段内最长 64 拍切换一次；无段落数据时按能量选择 16 拍或 8 拍。\n16 拍 / 8 拍：固定节奏，段落边界仍触发切换。\n手动：使用「下一素材」或「播放此素材」切换；KV 与码表不受影响。': 'Auto: switch pools at energy sections, with up to 64 beats between switches within a section. Without sections, energy picks 16 beats or 8 beats.\n16 beats / 8 beats: fixed intervals; section boundaries still trigger a switch.\nManual: use Next Clip or Play Clip; KV and Cue playback are unaffected.',
    '对输出画面整体调色': 'Apply color grading to the output',
    'LUT：整体调色，保留素材细节。\n双色调：将明暗映射为双色渐变。': 'LUT: grade colors while preserving detail.\nDuotone: map luminance to a two-color gradient.',
    '频闪素材可暂停染色，避免闪烁与变色叠加。随机模式在每次换素材时决定，片段内保持不变。手动锁色优先。': 'Pause coloring on strobe clips to avoid combined flashing and color changes. Random decides per clip and stays fixed during playback. Manual color lock takes priority.',
    '每组自动效果保持的拍数；「实时」随能量立即变化，可能频繁切换。': 'Beats to hold each automatic effect set. Realtime follows energy immediately and may switch frequently.',
    '仅前景层，仅 Drop 段；无能量段落数据时不触发。每个新 Drop 段更换素材对，段内按 A/B 交替。背景层沿用原切换方式。': 'Foreground layers in Drop sections only; requires energy section data. Select a new pair at each new Drop and alternate A/B within it. Background switching is unchanged.',
    'Drop 段交替': 'Drop alternation',
    '素材切换间隔': 'Clip switch interval',
    '色卡': 'Palette',
    'LUT 调色': 'LUT grading',
    '双色调': 'Duotone',
    '暂停染色': 'Pause coloring',
    '继续染色': 'Continue coloring',
    '本屏分辨率与性能设置跟随主屏幕。': 'Follow the main screen resolution and performance settings.',
    '管理屏幕与 Mapping 配置': 'Manage screen and Mapping configurations',
    '设置输出画布、屏幕位置与 Mapping': 'Set the output canvas, screen positions and Mapping',
    '打开素材库，拖放素材到图层。': 'Open the media library and drag clips onto layers.',
    '切换单屏 / 多屏输出工作区': 'Switch between single-screen and multi-screen workspaces',
    '设置段落能量与档位；边界按八拍或小节吸附。': 'Set section energy and tier; snap boundaries to eight-beat phrases or bars.',
    '选择 MIDI 输入设备，再学习 Note 或 CC 敲拍按键。': 'Select a MIDI input, then learn a Note or CC tap control.',
    '选择要绑定的曲目；认歌后自动匹配。': 'Select a track to bind; recognition matches it automatically.',
    '从 0:00 手动起拍，按经过时间推进码表。': 'Start manually from 0:00 and advance the Cue by elapsed time.',
    '音频驱动强度': 'Audio-driven intensity',

    "自动 BPM": "Auto BPM",
    "手动 BPM": "Manual BPM",
    "混合 BPM": "Hybrid BPM",
    "敲拍": "Tap",
    "敲拍 {}": "Tap {}",
    "敲拍 {}/4": "Tap {}/4",
    "手动敲拍 BPM": "Tap tempo",
    "自动分析；手动敲拍；混合敲拍校正后跟随缓慢变速": "Automatic analysis; manual taps; hybrid tap correction with gradual tempo following",
    "跟随每拍连续敲击至少四次；自动模式下敲拍会切到混合模式。快捷键可在设置中修改。": "Tap each beat at least four times. Tapping in Auto selects Hybrid. Change the shortcut in settings.",
    "手动输入速度会切到手动模式；不改变歌曲或码表的位置": "Entering a tempo selects Manual. Song and cue positions are unchanged.",
    "MIDI 未启用": "MIDI disabled",
    "MIDI 敲拍设置": "MIDI tap settings",
    "启用 MIDI 敲拍": "Enable MIDI tap tempo",
    "刷新 MIDI 设备": "Refresh MIDI devices",
    "学习敲拍按键": "Learn tap control",
    "连接控制器后选择输入设备，再学习一个 Note 或 CC 按钮。按下算一拍，松开不计拍；不需要控制器也可使用键盘和界面按钮。": "Connect a controller, select its input, then learn a Note or CC button. Presses count as taps; releases do not. Keyboard and on-screen tapping work without a controller.",
    "请选择 MIDI 输入设备": "Select a MIDI input device",
    "设备不可用：{}": "Device unavailable: {}",
    "等待按下控制器的 Note 或 CC 按钮…": "Waiting for a controller Note or CC press...",
    "已绑定：{}，通道 {}，编号 {}": "Bound: {}, channel {}, number {}",
    "尚未绑定敲拍按键": "No tap control bound",
    "未发现 MIDI 输入设备；可继续使用键盘敲拍": "No MIDI inputs found; keyboard tapping is available",
    "MIDI 敲拍按键已绑定": "MIDI tap control bound",
    "MIDI 已连接：{}": "MIDI connected: {}",
    "MIDI 输入失败：{}；请检查设备后刷新并重新选择": "MIDI input failed: {}. Check the device, refresh and select it again.",
    "自动切换已暂停": "Automatic switching paused",
    "同步到第一拍": "Sync to first beat",
    "已请求同步到第一拍": "First-beat sync requested",
    "音源未运行，请先启用音频输入后再同步": "Audio input is inactive. Enable it before syncing.",
    "解压包内素材失败：{}": "Failed to extract embedded media: {}",
    "已补齐 {} 个素材的缩略图": "Rebuilt thumbnails for {} clips",
    "已清理 {} 个缓存文件，正在后台重新生成缩略图。":
        "Cleared {} cache files. Thumbnails are being rebuilt in the background.",
    # ==================== 通用按钮 / 对话框 ====================
    "确定": "OK",
    "取消": "Cancel",
    "关闭": "Close",
    "保存": "Save",
    "重置": "Reset",
    "恢复默认": "Reset Defaults",
    "添加": "Add",
    "全选": "Select All",
    "清空": "Clear",
    "应用": "Apply",
    "移除": "Remove",
    "删除": "Delete",
    "重命名…": "Rename…",
    "浏览…": "Browse…",
    "选择文件夹": "Choose Folder",
    "已在运行": "Already running",
    "已恢复默认": "Reset to defaults",

    # ==================== 图层 ====================
    "图层": "Layer",
    "图层名称": "Layer Name",
    "图层类型": "Layer Type",
    "图层角色": "Layer Role",
    "新建图层": "New Layer",
    "重命名图层": "Rename Layer",
    "删除图层": "Delete Layer",
    "图层设置…": "Layer Settings…",
    "手动（自己拖素材）": "Manual (drag clips yourself)",
    "自动（按曲风匹配画面）": "Auto (match visuals by genre)",
    "Kv 主视觉图层（待机层：无声音时切入）":
        "Kv Main Visual (idle layer: fades in when silent)",
    "图层角色（自动匹配按此挑素材）":
        "Layer Role (auto matching picks clips by this)",
    "图层角色（自动匹配按此挑素材）：点击在前景/背景间切换":
        "Layer Role (auto matching uses this): click to toggle Foreground / Background",
    "前景": "Foreground",
    "背景": "Background",
    "前景（特效/覆盖上层）": "Foreground (effects / overlay)",
    "前景（特效/覆盖在上层）": "Foreground (effects / overlay on top)",
    "背景（铺满打底）": "Background (full-frame base)",
    "背景（铺满画面打底）": "Background (full-frame base)",
    "自动图层会随曲风实时替换画面，手动拖入的素材不生效":
        "Auto layers swap visuals to match the genre in real time; manually dragged clips are ignored",
    "Kv 主视觉图层：没有声音时把待机画面带进来、有声音时带出去。\n":
        "Kv Main Visual: brings the idle visual in when silent, takes it out when audio returns.\n",
    "Kv 主视觉图层：没有声音时把待机画面带进来、有声音时带出去。\n全局只能有一个，添加后自动置顶；参数在右侧设置区顶部单独配置。":
        "Kv Main Visual: brings the idle visual in when silent, takes it out when audio returns.\n"
        "Only one is allowed globally and it is pinned to the top when added; "
        "its settings live in the pinned section at the top of the right-hand settings area.",
    "在「{}」分类下新建标签：": "New tag under \"{}\": ",
    "只取左声道进行分析，适合左右声道反相导致低频互相抵消的场景":
        "Analyse the left channel only, suited for out-of-phase stereo mixes where bass cancels out",
    "当前节奏: -": "Tempo: -",
    "仍然加入（复制模式下会生成 \"名字 (1)\" 的独立新条目）":
        "Add anyway (in copy mode it becomes a separate entry named \"name (1)\")",
    "图层（越靠上显示越靠上）": "Layers (higher = drawn on top)",
    "+ 图层": "+ Layer",
    "显示/隐藏（点亮=显示中）": "Show / Hide (lit = visible)",
    "Solo：只显示本图层": "Solo: show this layer only",
    "Solo（只显示本层）": "Solo (show this layer only)",
    "\n双击重命名": "\ndouble-click to rename",
    "混合模式": "Blend Mode",
    "播放速度": "Playback Speed",
    "保留素材自带透明通道（alpha）": "Keep clip alpha channel",
    "保留素材自带透明通道（点亮=透明区域透出下层；关闭=透明区域填黑）":
        "Keep clip alpha (on = transparent areas reveal lower layers; off = filled black)",
    "锁定画面（不随脉冲/漂移）": "Lock frame (no pulse / drift)",
    "锁定画面（logo/字幕用）：不随能量脉冲缩放、不随氛围漂移":
        "Lock frame (for logos / subtitles): no energy-pulse scaling, no drift",
    # ---- 2026-11-06：设置页「素材切换节奏」的说明与「当前节奏」显示 ----
    "当前节奏：{}": "Current rhythm: {}",
    "段落：{}": "Section: {}",
    "判断中": "Listening",
    "输入中断": "Input interrupted",
    "静音": "Silence",
    "常规段": "Steady",
    "实时音源估计，仅用于状态显示。确认需要数秒；叠歌或跳段可能存在歧义，证据不足时显示判断中。此提示不控制素材切换或效果。":
        "Live audio estimate for display only. Confirmation takes a few seconds; "
        "overlapping tracks, jumps or insufficient evidence may show Listening. "
        "Does not control clip switching or effects.",
    "优先显示曲库段落表；没有段表或位置时回退到实时音源估计。此提示不控制素材切换或效果。":
        "Shows the stored library section when available; falls back to the live "
        "audio estimate when there is no section or position. Does not control "
        "clip switching or effects.",
    "当前节奏：不自动切换（手动）": "Current rhythm: no auto switching (manual)",
    "跟随段落「{}」": "following section \"{}\"",
    "还有 {} 拍": "{} beats to go",
    "未开始": "not started",
    "自动（推荐）——让软件自己决定什么时候换素材：\n"
    "· 这首歌在曲库里标过「能量段落」⇒ 跟着段落边界切：进 Drop 那一拍就换，\n"
    "  并提前换好符合该段动态（低/中/高）的素材池，不再等 8/16 拍排期；\n"
    "· 没有段落表 ⇒ 按能量在「16 拍 / 8 拍」之间自动选；\n"
    "· 一个段落再长，最多 64 拍也会换一次，不会长时间不动；\n"
    "· 段落边界只切一次（同一次边界不会连着切两个素材）。\n\n"
    "16 拍 / 8 拍 / 逐拍交替：固定用这一种节奏（有段落表时，段落边界仍会先切一次）。\n"
    "手动（不自动切换）：永远不自动换素材，只在素材右键「手动切换素材」、"
    "「播放此素材」或按「下一素材」快捷键时换。Kv 待机层与码表不受影响。":
        "Auto (recommended) - the app decides when to switch://n"
        "- If the track has energy sections in the library, switches follow the section "
        "boundaries (the pool is swapped for the incoming section's level, no 8/16-beat wait);\n"
        "- Without sections, it picks between 16 beats and 8 beats by energy;\n"
        "- However long a section is, one switch happens at least every 64 beats;\n"
        "- Each section boundary switches exactly once (never two clips in a row).\n\n"
        "16 beats / 8 beats / Per-beat: fixed rhythm (a section boundary still switches once first).\n"
        "Manual: never switches automatically.",
    "锁定画面：只固定这一层的画面（不随脉冲缩放/漂移），与选素材无关":
        "Lock frame: freezes this layer's motion only (no pulse scaling / drift), "
        "not related to clip selection",
    "固定播放本层当前素材": "Loop this layer's current clip",
    "无声音时隐藏本层": "Hide this layer when silent",
    "静音时暂停播放": "Pause playback when silent",
    "自动匹配模式（按曲风挑素材）": "Auto match mode (pick clips by genre)",
    "上移（更靠上）": "Move Up",
    "下移（更靠下）": "Move Down",
    "复制素材池到新图层": "Copy clip pool to a new layer",
    "重置本层设置": "Reset this layer's settings",
    "固定为本层素材": "Set as this layer's clip",
    "从本层移除": "Remove from this layer",
    "移到其他图层": "Move to another layer",

    # ==================== 两界面（页签条）====================
    "新建屏幕": "New screen",
    "新建屏幕…": "New screen…",
    "新建屏幕（独立 / 复制）": "New screen (independent or copy)",
    "＋\n新建屏幕": "+\nNew screen",
    "屏幕设置": "Screen settings",
    "演出台": "Live",
    "曲库 · 曲风": "Music · Genres",
    "现场：预览 / 图层 / 效果 / 输出": "Live: preview / layers / effects / output",
    "演出前准备：音乐曲库（导入音乐 + 扫描分析曲风）/ 曲风映射":
        "Pre-show prep: music library (import + genre scan) / genre mapping",
    "双击缩略图 = 立即播放到当前图层；右键可「添加到图层」": "Double-click a thumbnail = play it on the current layer; right-click for \"Add to layer\"",
    "演出前的准备工作都在这里：导入音乐、扫描分析曲风（每首歌的曲风 + 节拍网格），以及编辑「曲风 → 画面标签」的绑定关系。\n素材库在「演出台」上，演出中随时能取素材、直接拖进图层。":
        "All the pre-show prep lives here: import music, scan & analyze genres (per-track genre + beat "
        "grid), and edit the \"genre → visual tag\" bindings.\nThe media library is on the \"Live\" "
        "page, so you can grab clips and drag them into layers during the show.",
    "音乐曲库…": "Music Library…",
    "曲风映射…": "Genre Mapping…",
    "曲库：已导入 {} 首；其中 {} 首已有节拍网格（八拍乐句对齐要用它）":
        "Library: {} track(s) imported; {} of them have a beat grid (used for 8-beat phrase alignment)",

    # ==================== 素材库 ====================
    "素材库": "Media Library",
    "标签: 全部": "Tag: All",
    "按标签筛选素材（可多选）": "Filter clips by tag (multi-select)",
    "分类": "Category",
    "已扫描": "Scanned",
    "排除扫描": "Excluded from Scan",
    "常用": "Favorites",
    "已排除": "Excluded",
    "未扫描": "Unscanned",
    "文件丢失": "Missing File",
    "动态": "Motion",
    "角色": "Role",
    "全部": "All",
    "按动态档位筛选：低动态 / 中动态 / 高动态 / 频闪。\n"
    "「全部」= 不限动态档位；未扫描的素材没有动态标签，不会出现在 1~4 档里。":
        "Filter by motion tier: Low / Mid / High / Flicker.\n"
        "\"All\" = any motion tier; unscanned clips have no motion tags and won't appear "
        "in tiers 1-4.",
    "按素材分类筛选：\n"
    "「全部」= 库里所有素材；\n"
    "「已扫描」= 已完成扫描分析的素材（不含排除扫描、未扫描、文件丢失）；\n"
    "「排除扫描」= 右键设过「排除自动匹配」的素材；\n"
    "「未扫描」= 还没有任何标签（没跑过「扫描素材」）的视频素材（图片/GIF 不扫描）；\n"
    "「文件丢失」= 磁盘上找不到文件的素材。\n"
    "分类按「文件丢失 → 排除扫描 → 已扫描 → 未扫描」互斥归类。":
        "Filter by clip category:\n"
        "\"All\" = every clip in the library;\n"
        "\"Scanned\" = clips that have completed scan analysis (not excluded, unscanned, or missing);\n"
        "\"Excluded from Scan\" = clips marked \"Exclude from auto-match\" in the context menu;\n"
        "\"Unscanned\" = videos without any tags yet (images/GIFs are never scanned);\n"
        "\"Missing File\" = clips whose file cannot be found on disk.\n"
        "Categories are mutually exclusive in the order Missing > Excluded from Scan > Scanned > Unscanned.",
    "数量:": "Count:",
    "搜索文件名 / 标签": "Search filename / tag",
    "扫描打标": "Scan & Tag",
    "扫描素材的动态/铺满度": "Rescan motion / coverage",
    "用本地视觉模型为素材自动打内容标签（后台、可续扫）":
        "Auto-tag clips with a local vision model (background, resumable)",
    "从素材库移除": "Remove from Library",
    "从素材库移除当前素材": "Remove current clip from library",
    "从所有图层移除": "Remove from all layers",
    "预览大小": "Preview Size",
    "查看占用…": "View usage…",
    "清理缩略图缓存": "Clear thumbnail cache",
    "缩略图缓存": "Thumbnail Cache",
    "导入文件夹…": "Import Folder…",
    "导入文件…": "Import Files…",
    "导入素材设置…": "Import Settings…",
    "修改导入方式（复制/移动/仅引用），即使之前勾选了「记住我的选择」":
        "Change import mode (copy / move / reference), even if “remember my choice” was checked",
    "设置素材库目录…": "Set library folder…",
    "素材库目录": "Library Folder",
    "导入素材": "Import Clips",
    "如何导入这些素材？": "How should these clips be imported?",
    "复制到素材库（原文件保留）": "Copy into library (keep originals)",
    "移动到素材库（复制后删除原文件）": "Move into library (delete originals after copying)",
    "仅引用（不复制，保留原路径）": "Reference only (no copy, keep original path)",
    "记住我的选择（以后不再询问）": "Remember my choice (don't ask again)",
    "发现重复素材": "Duplicate Clips Found",
    "替换旧素材（保留原标签/角色，用新文件替换）":
        "Replace old clip (keep its tags / role, swap in the new file)",
    "不添加（保持素材库不变）": "Don't add (keep library unchanged)",
    "导入失败": "Import Failed",
    "添加到图层": "Add to Layer",
    "播放到图层（立即切换）": "Play in layer (switch now)",
    "排除自动打标/匹配（logo 等固定素材）":
        "Exclude from auto-tag / auto-match (logos and other fixed clips)",
    "扫描打标此素材": "Scan & Tag This Clip",
    "编辑标签…": "Edit Tags…",
    "全量重扫打标（含已打标）": "Full re-scan (including already tagged)",
    "播放此素材": "Play this clip",
    "素材大小与位置…": "Clip Size & Position…",
    "从图层移除": "Remove from Layer",

    # ---- 标签编辑对话框 ----
    "自动:": "Auto:",
    "动态:": "Motion:",
    "亮度:": "Brightness:",
    "额外:": "Extra:",
    "三选一（可全不选）；自动识别的会标蓝，改选后以手动为准":
        "Pick one (or none); auto-detected shown in blue, manual choice wins",
    "频闪（亮暗交替）素材；缓和段选材会避开它":
        "Flicker clip (bright / dark alternation); avoided when picking calm-section clips",
    "输入自定义标签，回车或点添加": "Type a custom tag, press Enter or click Add",
    "+ 新建词条": "+ New tag",
    "新建词条": "New Tag",
    "自动识别——取消勾选即排除，重扫不会恢复":
        "Auto-detected — uncheck to exclude; re-scanning won't restore it",
    "已勾选——点一下取消": "Checked — click to uncheck",
    "标签筛选（可多选）": "Tag Filter (multi-select)",
    "勾选要显示的标签（素材含任一选中标签即显示；不选=全部）：":
        "Check the tags to show (a clip appears if it has ANY checked tag; none checked = all):",

    # ==================== 音频 / 音源 ====================
    "音源": "Audio",
    "音源设置": "Audio Source Settings",
    "音源类型": "Source Type",
    "系统声音（WASAPI Loopback）": "System Sound (WASAPI Loopback)",
    "系统声音": "System Sound",
    "麦克风": "Microphone",
    "线路输入/声卡": "Line-In / Sound Card",
    "局域网推送（另一台电脑发送）": "LAN Push (sent from another PC)",
    "网络 WAV 拉流（碟机 / HTTP）": "Network WAV Pull (player / HTTP)",
    "地址 URL": "Address (URL)",
    "网络音频：等待连接…（点「应用」后开始拉流，最多等 8 秒）":
        "Network audio: waiting to connect… (click Apply to start pulling, up to 8s)",
    "从碟机或其它 HTTP 服务器拉 WAV 音频：如 192.168.1.20:8080（碟机端需在"
    "「设置 → 服务 → 直播推流」里设为开）。设备栏填地址，只写主机时自动补 /live.wav。":
        "Pull WAV audio from the player or any HTTP server, e.g. 192.168.1.20:8080 "
        "(on the player: Settings → Services → Live Stream = On). Enter the address; "
        "/live.wav is appended automatically when only the host is given.",
    "网络 WAV 拉流：碟机「设置 → 服务 → 直播推流」设为开，"
    "这里填碟机的 IP:端口（如 192.168.1.20:8080）。\n"
    "· 只写主机时自动补 /live.wav（EngineX 默认路径）\n"
    "· 也可填 http://…/live.wav?buffer=120 调整缓冲区（默认 120ms）":
        "Network WAV pull: turn on Settings → Services → Live Stream on the player, then "
        "enter its IP:port here (e.g. 192.168.1.20:8080).\n"
        "· /live.wav is appended when only the host is given (EngineX default path)\n"
        "· You may also use http://…/live.wav?buffer=120 to adjust the buffer (default 120ms)",
    "接收另一台电脑通过局域网发来的音频（需在 A 机运行"
    "「Easy Reality Send」）。零第三方依赖，两机需在同一局域网，"
    "防火墙放行 UDP。下方「设备」填端口，默认 47811。":
        "Receive audio from another PC over the LAN (run \"Easy Reality Send\" "
        "on PC A). No third-party dependencies. Both PCs must be on the same LAN and "
        "the firewall must allow UDP. The \"Device\" field below is the port (default 47811).",
    "在 A 机运行「Easy Reality Send」，"
    "两台电脑需在同一局域网。端口保持默认即可，"
    "改过 A 机端口这里要跟着改。":
        "Run \"Easy Reality Send\" on PC A. Both PCs must be on the same LAN. "
        "Keep the default port unless you changed it on PC A.",
    "设备": "Device",
    "重新扫描": "Rescan",
    "采样率": "Sample Rate",
    "自动（跟随系统）": "Auto (follow system)",
    "自动=跟随设备原生采样率（避免重采样、能量更准）；手动可强制指定":
        "Auto = device native rate (no resampling, more accurate energy); manual overrides it",
    "单声道分析": "Mono analysis",
    "正在扫描…": "Scanning…",
    "（未找到设备）": "(no device found)",
    "没有扫描到可用设备：请检查连接后点「重新扫描」。":
        "No usable device found — check the connection, then click “Rescan”.",
    "本类型上次使用的设备「{}」已不可用（可能被拔出），请重新选择后点「应用」。":
        "The device used last time for this source type (“{}”) is unavailable "
        "(possibly unplugged). Pick another one and click “Apply”.",
    "未采集": "not capturing",
    "输入电平": "Input Level",

    # ==================== 输出 ====================
    "输出设置": "Output Settings",
    "可直接输入，例如 1600 900（宽 高，空格分隔）":
        "Type directly, e.g. 1600 900 (width height, space-separated)",
    "重置窗口大小": "Reset Window Size",
    "把输出窗口按当前分辨率设置重置（退出全屏/按比例缩放到屏幕内）":
        "Reset the output window to the current resolution (exit fullscreen / scale to fit the screen)",
    "输出显示器": "Output Display",
    "选择后输出窗口会全屏到对应显示器（适合双屏演出）":
        "The output window will go fullscreen on the selected display (for dual-screen shows)",
    "输出显示器已被占用": "Output Display Already in Use",
    "显示器 {} 已经被「{}」占用。\n多屏多路下，每块屏幕必须使用不同的输出显示器。":
        "Display {} is already used by “{}”.\n"
        "In multi-screen multi-route mode, every screen must use a different output display.",
    "　·　已占用（{}）": "　·　occupied by {}",
    "该显示器已被「{}」占用，不能重复选择":
        "This display is already used by “{}” and cannot be selected again",
    "Spout 输出": "Spout Output",
    # ★ 2026-10-30：复选框标签带用途说明（全角括号，中文排版更规整）。
    #   「本地」= 只有同一台电脑上的程序能收；「局域网」= 通过网络发给别的设备。
    "Spout 输出（本地）": "Spout Output (Local)",
    "NDI 输出（局域网）": "NDI Output (LAN)",
    "本地输出：把画面实时共享给同一台电脑上的程序（OBS 装 Spout 插件后选本 Sender；局域网里别的机器看不到）":
        "Local output: shares frames with programs on THIS computer only "
        "(in OBS pick this sender with the Spout plugin; other machines on the LAN cannot see it)",
    "局域网输出：通过网线/WiFi 把画面+声音发给别的电脑、手机（本机也能收）。运行时已随软件自带，接收端需装 NDI Runtime":
        "LAN output: sends video+audio over the network to other computers/phones "
        "(this machine can receive it too). Runtime is bundled; the receiver needs NDI Runtime",
    "本机共享名（默认 {}）": "Local sender name (default {})",
    "局域网源名（默认 {}）": "LAN source name (default {})",
    "OBS 里选/填这个完整名：{}": "Pick / type this full name in OBS: {}",
    "本机 {}": "This PC {}",
    "OBS 的 NDI 源列表里找上面这个名字。本机名由 NDI 自动加，源名本身不含它。":
        "Look for the name above in OBS's NDI source list. The machine name is added "
        "by NDI; the source name itself does not contain it.",
    "OBS 的 NDI 源列表里就是这个名字。\n"
    "前面的本机名由 NDI 自动加，源名本身不含它（否则会重复两遍）。":
        "This is exactly what OBS's NDI source list shows.\nThe machine-name prefix is "
        "added by NDI; the source name does not contain it (otherwise it repeats).",
    "实测：源名 `EasyRealityAutoVJ` ⇒ 接收端 `本机名 (EasyRealityAutoVJ)`。\n"
    "所以源名里绝不能再写本机名，否则会变成「本机名 (本机名 (源名))」。":
        "Measured: source name `EasyRealityAutoVJ` ⇒ receivers see "
        "`<machine> (EasyRealityAutoVJ)`.\nNever put the machine name in the source name, "
        "or you get `<machine> (<machine> (name))`.",
    "本机电脑名：NDI 接收端会把它显示在源名前面":
        "Machine name: NDI shows it in front of the source name",
    "NDI 接收端显示的名字固定是「机器名 (源名)」，机器名由 NDI 自动加。\n"
    "所以上面的源名里不要再写机器名，否则会变成「机器名 (机器名 (源名))」。":
        "NDI always shows “<machine name> (<source name>)”; the machine name is added "
        "automatically by NDI.\nDo NOT repeat it in the source name, or you get "
        "“machine (machine (name))”.",
    "把画面实时共享给本机其他程序（OBS 需装 Spout 插件后选本 Sender）":
        "Share frames to other local apps in real time (install the Spout plugin in OBS, then pick this Sender)",
    "Sender 名称（OBS 里显示的名字）": "Sender Name (shown in OBS)",
    "NDI 输出（音画同步）": "NDI Output (A/V synced)",
    "NDI 输出": "NDI Output",
    "通过网络发送画面+声音（运行时已随软件自带，无需安装；接收端需装 NDI Runtime）":
        "Send video + audio over the network (runtime is bundled - nothing to install; the receiver needs NDI Runtime)",
    "渲染帧率": "Render FPS",
    "GPU 解码（实验）": "GPU Decoding (experimental)",
    "让显卡硬件解压 DXV 素材（帧内 DXT 压缩块直传显存），降低解码 CPU 占用：DXT5 素材约省一半以上、超宽素材约省七成；解压失败或显卡不支持时自动回退软解，不影响播放。默认关闭，建议先试播一轮再上台":
        "Let the GPU hardware-decompress DXV clips (in-frame DXT blocks go straight to VRAM) "
        "to cut decoding CPU: DXT5 clips save about half or more, ultra-wide clips about 70%. "
        "Falls back to software decoding automatically if it fails or the GPU is unsupported - "
        "playback is never affected. Off by default; test a full round of clips before going live",
    "GPU 解码": "GPU Decoding",
    "GPU 加速": "GPU Acceleration",
    "开启后用显卡硬件解压 DXV 素材，降低解码 CPU 占用；显卡不支持或素材解不了会自动回退软解，不会黑屏。只作用于普通图层，待机层不受影响。已在播的素材要等下次切换才换路径":
        "Decode DXV clips with GPU hardware decompression to cut decoding CPU. Falls back to "
        "software automatically if the GPU or a clip is unsupported - never a black screen. "
        "Applies to normal layers only; the Kv standby layer is unaffected. "
        "A clip already playing switches over on its next switch",
    "这台机器暂时用不了 GPU 解码，已自动回退软解：\n{}":
        "GPU decoding is not available on this machine, fell back to software decoding:\n{}",
    "设置画面每秒合成次数；常规 25~30fps 素材推荐 30，高帧率素材或需要更高流畅度时可选 60":
        "How many frames per second the engine composites. 30 is recommended for standard "
        "25-30 fps footage; pick 60 for high-frame-rate clips or extra smoothness",
    "NDI 不可用": "NDI unavailable",
    "NDI 运行时加载失败，无法启用 NDI 输出。":
        "The NDI runtime failed to load, so NDI output cannot be enabled.",
    "运行时是随软件一起提供的，不需要单独安装。常见原因是杀毒软件隔离了软件目录里的 Processing.NDI.Lib.x64.dll，请把它加入白名单；或者重新解压一次安装包再试。":
        "The runtime ships with the app - there is nothing to install. The usual cause is antivirus "
        "quarantining Processing.NDI.Lib.x64.dll in the app folder; please whitelist it, or unpack the "
        "release package again and retry.",
    "错误详情：": "Error details:",
    "NDI 源名称": "NDI Source Name",
    "NDI 局域网发送（低延迟）": "NDI LAN Send (low latency)",
    "先勾选「NDI 输出」才能用": "Enable \"NDI Output\" first",
    "局域网直连时建议开启：不等帧率排队，画面更跟手。\n跨路由/交换机较多时可关掉换稳定性。":
        "Recommended on a direct LAN: frames leave immediately instead of queueing, so the "
        "picture feels tighter. Turn it off if you cross many switches/routers.",
    "全局": "Global",
    "仅窗口": "Window only",
    "不保存": "Don't Save",
    "这些全局快捷键没能注册（可能被其它程序占用）：\n{0}\n\n"
    "可以换成带 Ctrl/Alt 的组合键，或把范围改回「仅窗口」。":
        "These global hotkeys could not be registered (another app may already own them):\n{0}\n\n"
        "Try a combination with Ctrl/Alt, or set the scope back to \"Window only\".",
    "快捷键有未应用的修改，要保存吗？": "These hotkey changes are not applied yet. Save them?",
    "把表格里的快捷键/范围/启用写进配置并立即生效":
        "Write the key / scope / enabled columns into the config and take effect immediately",

    # ==================== 切换节奏 ====================
    "素材切换节奏": "Clip Switch Tempo",
    "自动（推荐）": "Auto (recommended)",
    "16 拍": "16 Beats",
    "8 拍": "8 Beats",
    "逐拍交替": "Beat Alternation",
    "自动按音乐变化选择 16 拍或 32 拍。也可以指定拍数，或选手动自行切换。": "Auto chooses 16 or 32 beats based on the music. You can also set a fixed interval or switch manually.",
    "画面跟拍缩放": "Pulse zoom",
    "按音乐强弱选素材": "Match clips to music energy",
    "自动选素材时，高潮优先选动感画面，舒缓时优先选平缓画面。": "Prefer energetic clips during peaks and calmer visuals in quiet passages.",
    "视频速度跟随音乐": "Match video speed to tempo",
    "音乐节奏越快，视频播放越快。不会改变音乐速度。": "Faster music speeds up the video. Audio playback is unaffected.",
    "切换画面对齐八拍": "Align switches to 8 beats",
    "曲库有这首歌的节拍数据时，尽量在每组八拍的开头切换。没有数据时自动跟随实时节拍。": "Use the library beat grid to switch at the start of an 8-beat phrase. Otherwise follow live beats.",
    "低": "Low",
    "中": "Medium",
    "高": "High",
    "极高": "Extreme",
    "画面振幅强度": "Beat Amplitude",
    "过渡方式": "Transition",
    "跟随模式": "Follow mode",
    "淡入淡出": "Fade",
    "硬切": "Cut",
    "滑动": "Slide",
    "缩放": "Zoom",
    "故障": "Glitch",
    "跟随模式：常规=淡入淡出，逐拍=硬切":
        "Follow mode: Normal = Fade, Beat = Cut",
    "能量映射": "Energy Mapping",
    "BPM Sync 视频速度": "BPM Sync Video Speed",
    "节拍网格（八拍乐句对齐）": "Beat Grid (8-beat phrase align)",
    "认出曲库里的歌时，用离线算好的八拍网格驱动拍位：素材切换踩在八拍乐句头，变速播放也能对齐。关掉则完全回到原来的实时拍钟。":
        "When a library track is recognized, drive the beat position from the offline 8-beat "
        "grid: clip switches land on 8-beat phrase heads, and it stays aligned even when the "
        "track is pitched. Off = fall back entirely to the original real-time beat clock.",
    "八拍相位翻转": "Flip 8-beat phase",
    "离线网格把「两个小节里哪一个是乐句头」判反时（听感上差 4 拍）点这里。"
    "只作用于当前正在放、且已被识别出来的那首歌，就地生效（不用重扫、不打断已对齐的拍位），"
    "并记进配置，下次放同一首仍然生效。点一下翻转，再点一下翻回来。"
    "怎么听：看预览里的节拍网格线，「◆」应该正好落在音乐换句的地方。":
        "Use this when the offline grid picked the wrong bar as the phrase head (you hear it as "
        "being 4 beats off). It applies to the track that is playing and currently recognized, "
        "takes effect immediately (no re-scan, does not disturb the aligned beat position) and is "
        "saved to the config so it sticks next time the same track plays. Click again to flip back. "
        "How to check: in the preview beat-grid strip, the \"◆\" should land exactly where the "
        "music changes phrase.",
    "没有正在识别的歌": "No track is being recognized",
    "相位 {}": "Phase {}",
    "交替间隔": "Alternation Interval",
    "1/4 拍": "1/4 beat",
    "1/2 拍": "1/2 beat",
    "1 拍": "1 beat",
    "2 拍": "2 beats",
    "4 拍": "4 beats",
    "8 拍": "8 beats",
    "16 拍": "16 beats",
    "一对素材里 A↔B 每隔多久交替一次（默认每 1 拍交替）":
        "How often A↔B alternate within a pair (default: every beat)",
    "每对小节数(换素材周期)": "Bars per Pair (clip cycle)",

    # ==================== 颜色渲染 ====================
    "启用颜色渲染": "Enable Color Rendering",
    "给画面整体调色，降低对素材数量的依赖；会让同一批素材反复看也不腻":
        "Grades the whole frame to reduce reliance on clip quantity, so the same clips stay fresh",
    "自动模式：跟随音乐能量自动变色": "Auto mode: follow music energy",
    "关掉后只有点色卡才染色": "When off, color applies only when you click a swatch",
    "色卡（点一下临时锁定该色）": "Swatches (click to lock temporarily)",
    "Bypass：原片 / 调色": "Bypass: Original / Graded",
    "已旁路（显示原片）": "Bypassed (showing original)",
    "一键在「调色版」和「原片」之间闪切（热键也可）":
        "Toggle instantly between graded and original (hotkey works too)",
    "染色强度": "Color Strength",
    "整体浓淡：防止颜色过重掩盖素材细节":
        "Overall intensity: keep color from washing out clip detail",
    "调色方式": "Color Mode",
    "LUT 调色（保留素材色彩）": "LUT grade (keeps clip color)",
    "双色调（最像换了一个素材）": "Duotone (looks like a different clip)",
    "色相轮换时间": "Hue Rotation Time",
    "能量突变强制刷新颜色": "Force color refresh on energy burst",
    "频闪素材": "Flicker clips",
    "休眠（防闪+变色叠加）": "Sleep (avoid flicker + color stacking)",
    "不休眠（照常染色）": "Active (grade as usual)",
    "随机（每次换素材掷一次）": "Random (roll once per clip)",
    "恢复自动变色": "Back to Auto",
    "手动锁定色卡后，点这里立刻回到自动模式":
        "After locking a swatch, click here to return to auto mode",

    # ==================== 后处理 ====================
    "启用后处理": "Enable Post-FX",
    "模式": "Mode",
    "手动": "Manual",
    "全局强度": "Global Strength",
    "整体效果强度：自动挑出的效果都按这个强度为上限":
        "Overall strength: auto-picked effects cap at this value",
    "自动联动（随曲风/音乐触发）": "Auto link (genre / music triggered)",
    "关掉则效果只随能量变化，不跟曲风/事件":
        "When off, effects follow energy only (no genre / events)",
    "触发方式（常驻/曲风/事件）、音频驱动等详细设置":
        "Trigger mode (always / genre / event), audio drive and more",
    "手动模式独立生效：这里的强度就是它自己的数值，":
        "Manual mode is independent: this strength is used as-is, ",
    "触发模式": "Trigger Mode",
    "常驻": "Always",
    "曲风": "Genre",
    "事件": "Event",
    "曲风名，逗号分隔（如 Hardcore, Trance）":
        "Genre names, comma-separated (e.g. Hardcore, Trance)",
    "事件衰减时长": "Event Decay",
    "0.5 秒": "0.5 s",
    "1 秒": "1 s",
    "1.5 秒": "1.5 s",
    "2 秒": "2 s",
    "3 秒": "3 s",
    "4 秒": "4 s",
    "音频驱动（强度随频段能量连续缩放）":
        "Audio Drive (strength scales with band energy)",
    "无": "None",
    "低频": "Low",
    "中频": "Mid",
    "高频": "High",
    "总能量": "Total Energy",
    "强度：0 无效果，100 最强": "Strength: 0 = no effect, 100 = strongest",

    # ==================== 音乐曲库 ====================
    "音乐曲库": "Music Library",
    "导入音乐、扫描分析曲风（演出前准备）":
        "Import music and analyze genres (pre-show prep)",
    "曲风映射": "Genre Mapping",
    "编辑曲风→画面标签的绑定关系": "Edit genre → visual tag bindings",
    "导入音乐文件夹": "Import Music Folder",
    "导入音乐文件": "Import Music Files",
    "逐首建指纹 + 查曲风（后台、增量）":
        "Fingerprint + genre lookup per track (background, incremental)",
    "全量重扫": "Full Re-scan",
    "忽略已有结果，重新分析全部": "Ignore existing results and re-analyze everything",
    "删除全部指纹与自动识别的曲风（可选保留手动设置）":
        "Delete all fingerprints and auto-detected genres (optionally keep manual ones)",
    # ★ 2026-10-30「大砍刀」后新增/改名的文案
    "扫描素材": "Scan Media",
    "扫描素材的动态/铺满度": "Rescan motion / coverage",
    "重扫此素材的动态/铺满度": "Rescan this clip's motion / coverage",
    "全量重扫素材": "Rescan all media",
    "按动态档给本层自动挑素材": "Auto-pick clips by motion tier",
    "打开后：本层从「手动图层」变成「自动匹配图层」。\n"
    "· 原来手动挑的素材会被自动素材池替换；\n"
    "· 按曲风 / 动态档 / 图层角色，从素材库重新挑画面；\n"
    "· 素材池会重建，手动固定的素材不再生效（码表图层不适用）。\n"
    "关闭后回到手动模式，需要重新挑素材。":
        "When on, this layer changes from a manual layer to an auto-match layer.\n"
        "· Manually picked clips are replaced by the auto clip pool;\n"
        "· Clips are re-picked from the library by genre / motion tier / layer role;\n"
        "· The clip pool is rebuilt; manually fixed clips no longer apply "
        "(not used by cue-sheet layers).\n"
        "When off, it returns to manual mode and you need to pick clips again.",
    "自动（按动态档匹配画面）": "Auto (match by motion tier)",
    "自动图层会按「低/中/高动态」实时替换画面，手动拖入的素材不生效":
        "Auto layers swap clips by motion tier; manually dropped clips are ignored",
    "　记得点「扫描素材」给新素材标动态/铺满度":
        "  Remember to hit Scan Media so new clips get motion/coverage tags",
    "导出素材清单": "Export clip list",
    "纠正曲风…": "Correct Genre…",
    "重新分析扫描此曲目": "Re-analyze this track",
    "此曲目信息": "Track Info",
    "曲目信息与详情…": "Track Info & Details…",
    "从曲库移除": "Remove from Library",
    "角色（单选）": "Role (single choice)",
    "小": "Small",
    "大": "Large",
    "纠正曲风": "Correct Genre",
    "勾选该曲的曲风（可多选；手动指定优先于自动识别）。点大类展开细分：":
        "Check genres for this track (multi-select; manual overrides auto). "
        "Expand a group to see sub-genres:",
    "曲风 → 画面标签映射": "Genre → Visual Tag Mapping",
    "选一个曲风，在右侧勾选它对应的画面标签。自动匹配时曲风先映射成这些标签，再和素材内容标签求交集挑素材。":
        "Pick a genre, then check its visual tags on the right. Auto matching maps the genre to "
        "these tags, then intersects them with clip tags to pick clips.",
    "删除曲风": "Delete Genre",
    "丢弃自定义映射，恢复软件内置的默认曲风→画面标签表":
        "Discard the custom mapping and restore the built-in genre → tag table",
    "曲风英文名（如 Frenchcore）：": "Genre name in English (e.g. Frenchcore):",
    "新建曲风": "New Genre",
    "清除": "Clear",
    "清除分析数据": "Clear Analysis Data",
    "扫描分析": "Scan & Analyze",
    "曲目信息": "Track Info",
    "重新分析": "Re-analyze",

    # ==================== 输出预览 / 画面设置 ====================
    "输出预览": "Output Preview",
    "静音多久显示 KV": "Show KV after",
    "有声多久隐藏 KV": "Hide KV after",
    "素材轮换间隔": "Clip interval",
    "低于这个音量时，开始计算静音时间。": "Start counting silence below this level.",
    "静音检测与过渡": "Silence and transitions",
    "恢复跟随全局": "Use global settings",
    "清除此屏的独立演出设置并跟随全局？素材和输出位置不会改变。": "Use global settings for this screen? Clips and output positions will stay unchanged.",
    "音频可视化 · 跟随源屏": "Audio visualization \u00b7 Source screen",
    "请在源屏调整音频可视化。": "Edit audio visualization on the source screen.",
    "单屏输出": "Single screen",
    "视图": "View",
    "设置": "Settings",
    "显示画面预览": "Show preview",
    "显示演出信息 HUD": "Show performance HUD",
    "屏幕自动吸附": "Snap screens",
    "切换或管理配置": "Switch or manage profiles",
    "倍频修正立即生效": "BPM correction takes effect immediately",
    "日志、数据管理与关于": "Logs, data and About",
    "切分屏幕": "Screen slice",
    "独立屏幕": "Independent screen",
    "复制屏幕": "Mirrored screen",
    "开始或停止 VJ": "Start or stop VJ",
    "开始演出。停止前会再次确认。": "Start the show. Stopping requires confirmation.",
    "将输出切为黑色，再按一次恢复。": "Black out the output. Press again to restore it.",
    "停在当前画面，再按一次恢复播放。": "Hold the current frame. Press again to resume.",
    "暂停自动切换": "Pause auto switching",
    "暂停自动换素材，当前视频继续播放。": "Stop automatic clip changes while video keeps playing.",
    "切换到下一组素材，从当前拍重新计时。": "Switch clips and restart the countdown from this beat.",
    "下一素材（备用键）": "Next clip (alternate)",
    "和下一素材相同，可额外设置一组按键。": "A second shortcut for Next clip.",
    "锁定或解锁素材": "Lock or unlock clips",
    "锁定时阻止素材切换，视频继续播放。": "Prevent clip changes while playback continues.",
    "听到第一拍时按下，校准实时节拍。": "Press on the first beat to align the live beat clock.",
    "开关 Drop 段交替": "Toggle Drop alternation",
    "让前景素材在 Drop 段按节拍交替。": "Alternate foreground clips on the beat during a Drop.",
    "交替顺序或随机": "Sequential or random",
    "只改变 Drop 段交替的选材顺序。": "Only affects clip order during Drop alternation.",
    "增大跟拍缩放": "Increase pulse zoom",
    "画面随低频节拍放大的幅度增加一档，后期效果强度不变。": "Increase zoom on bass beats by one step. Post effects stay unchanged.",
    "减小跟拍缩放": "Decrease pulse zoom",
    "画面随低频节拍放大的幅度减少一档，最低可关闭。": "Reduce zoom on bass beats by one step, down to off.",
    "切换原色和调色": "Original or graded colors",
    "在素材原色和调色后的画面之间切换。": "Switch between original and graded colors.",
    "输出窗口全屏": "Full-screen output",
    "切换输出窗口的全屏和窗口显示。": "Switch the output between full screen and windowed mode.",
    "最小化或恢复主窗口": "Minimize or restore",
    "仅窗口快捷键在最小化后不可用，可从任务栏恢复。": "Window-only shortcuts cannot restore a minimized window. Use the taskbar.",
    "重置软件设置和图层": "Reset settings and layers",
    "确认后恢复默认设置，清空图层和素材库列表，保留磁盘文件。": "Resets settings, layers and the media list after confirmation. Files on disk are kept.",
    "请按键…  Esc 取消": "Press keys\u2026 Esc to cancel",
    "点击快捷键一栏，再按单键或组合键。Esc 取消本次录入，点击应用后生效。": "Click a shortcut and press a key or combination. Esc cancels capture. Click Apply to save.",
    "将鼠标移到操作名称上，可查看功能说明。": "Hover over an action to see what it does.",
    "清除选中快捷键": "Clear selected shortcut",
    "点击后按下快捷键，按 Esc 取消。": "Click and press a shortcut. Esc cancels capture.",
    "全局在其他软件中也生效，可能占用 DJ 软件的按键。仅窗口只在本软件前台生效。": "Global shortcuts can take keys from DJ software. Window shortcuts work only in Easy Reality AutoVJ.",
    "以下快捷键重复，只有一个操作会生效。仍然保存吗？": "Only one action per shortcut will work. Save these duplicates anyway?",
    "将恢复默认设置并清空图层和素材库列表。磁盘文件会保留。确定重置吗？": "Reset settings and clear layers and the media list? Files on disk will be kept.",
    "操作": "Action",
    "恢复默认快捷键": "Reset shortcuts",
    "画面设置": "Display Settings",
    "预览显示设置：缩放模式 / 刷新率":
        "Preview display settings: scale mode / refresh rate",
    "显示模式/倒计时/BPM/能量浮层":
        "Show mode / countdown / BPM / energy overlay",
    "下一个素材": "Next Clip",
    "角落预看即将切入的素材": "Corner preview of the clip coming up next",
    "预览画面设置": "Preview Settings",
    "预览分辨率": "Preview Resolution",
    "预览": "Preview",
    "显示预览画面": "Show preview",
    "预览显示设置：开关 / 缩放模式 / 刷新率": "Preview display: on/off, scale mode, refresh rate",
    "关闭主界面预览画面（仅关闭界面预览，输出窗口 / Spout / NDI 正常输出）":
        "Turn off the main-window preview (output window, Spout and NDI are completely unaffected)",
    "关闭后主界面不再渲染预览画面；输出窗口 / Spout / NDI 均不受影响":
        "The main window stops rendering the preview; the output window, Spout and NDI are unaffected",
    "预览已关闭\n（可在顶部勾选「预览」或前往「画面设置」重新开启）":
        "Preview is off\n(re-enable Preview at the top or in \"Display settings\")",
    "原始": "Original",
    "1/2": "1/2",
    "1/4": "1/4",
    "缩放模式": "Scale Mode",
    "等比（完整显示）": "Fit (whole frame)",
    "铺满（裁切填满）": "Fill (crop to fill)",
    "拉伸（变形填满）": "Stretch (fill, distorted)",
    "预览刷新率": "Preview FPS",
    "60 fps": "60 fps",
    "30 fps": "30 fps",
    "15 fps": "15 fps",
    "预览分辨率/刷新率只影响主界面预览窗口，不改变输出画面。\n":
        "Preview resolution / FPS only affect the main-window preview; "
        "the output picture is unchanged.\n",

    # ==================== 顶部工具条 / 其它 ====================
    "切换亮色/暗色主题": "Toggle light / dark theme",
    "亮色": "Light",
    "暗色": "Dark",
    "高级设置 ▸": "Advanced ▸",
    "高级设置 ▾": "Advanced ▾",
    "配置 ▾": "Config ▾",
    "待机 · 点击左上角「▶ 开始自动 VJ」开始输出": "Standby · Click 'Start Auto VJ' above to begin output",
    "检测中…": "Detecting…",
    "（自动切换已停，画面实时）": " (auto switching stopped, preview live)",
    "  [自动]": "  [Auto]",

    # ==================== 占位符模板（供 i18n.Tf 使用）====================
    "已有扫描在进行中，请稍候。": "A scan is already running, please wait.",
    "扫描正在进行中，请稍后再清除。": "A scan is running, please try again later.",
    "删除全部指纹、节拍网格与自动段落（保留手动标注与码表）；"
    "同时清理已从曲库删除的歌残留的指纹":
        "Delete all fingerprints, beat grids and auto sections (manual edits "
        "and cue sheets are kept); also cleans fingerprints left behind by "
        "tracks already removed from the library",
    # ★ 2026-10-30：文案随「清除分析数据」的语义一起改（只清本机算法产物，
    #   码表与导入的曲库分析包一律保留）。中文原文是 key，必须与 ui_main 逐字一致。
    "将清除本机曲库的自动分析结果：指纹、BPM、节拍网格、自动段落\n"
    "（同时清理已移出曲库的历史指纹缓存）。\n"
    "以下内容一律保留：\n"
    "  · 音乐文件与曲库列表\n"
    "  · 手工标注（手改的 BPM / 拍锚点 / 段落）\n"
    "  · 码表：码表本身与它内嵌曲目的指纹（照常认歌）\n"
    "  · 导入的曲库分析包：节拍网格、封面、指纹":
        "This clears this machine's auto-analysis: fingerprints, BPM, beat grid, "
        "auto sections (as well as stale fingerprint caches from tracks removed from the library).\n"
        "These are always kept:\n"
        "  · Music files and the library list\n"
        "  · Manual edits (hand-set BPM / beat anchors / sections)\n"
        "  · Cue sheets: the sheet itself and its embedded tracks' fingerprints\n"
        "  · Imported library packages: beat grid, covers, fingerprints",
    "保留手动设置过的曲风": "Keep manually set genres",
    "以下 {} 个素材已在素材库中：": "The following {} clip(s) are already in the library:",
    "确定从素材库移除「{}」吗？\n（图层中的该素材会一并移除，标签与摆位也会清除）":
        "Remove “{}” from the library?\n"
        "(It will also be removed from layers; tags and placement are cleared)",
    "确定从素材库移除 {} 个素材吗？\n（图层中的这些素材会一并移除，标签与摆位也会清除）":
        "Remove {} clip(s) from the library?\n"
        "(They will also be removed from layers; tags and placement are cleared)",
    "同时删除本地文件（仅限「素材库」文件夹内的文件）":
        "Also delete local files (only files inside the library folder)",
    "无法删除文件：\n": "Failed to delete file:\n",
    "已清理 {} 个缓存文件，下次显示时会重新生成。":
        "Cleared {} cache file(s); they will be regenerated when displayed next time.",
    "无法复制 {}：": "Failed to copy {}: ",
    "正在扫描素材库… {}/{}": "Scanning library… {}/{}",
    "当前能量：{}　": "Energy: {}  ",
    "锁定为「{}」（10 秒后自动回到自动变色）":
        "Locked to “{}” (back to auto in 10 s)",
    "效果设置 - ": "Effect Settings - ",
    "编辑标签 - ": "Edit Tags - ",
    "素材大小与位置 - ": "Clip Size & Position - ",
    "共 {} 首，已分析 {} 首": "{} track(s), {} analyzed",
    "不透明度 {}%": "Opacity {}%",
    "音源设置\n当前：": "Audio Source Settings\nCurrent: ",
    "当前采集设备: ": "Current device: ",

    # ==================== 顶部工具条 / 状态行 ====================
    "开始自动 VJ": "Start Auto VJ",
    "▶ 开始自动 VJ": "▶ Start Auto VJ",
    "黑场": "Blackout",
    "冻结": "Freeze",
    "暂停自动": "Pause Auto",
    "下一素材": "Next Clip",
    "下一素材 ▶▶": "Next Clip ▶▶",
    "语言": "Language",
    "快捷键": "Hotkeys",
    "关于": "About",
    "使用说明": "User Manual",
    "打开数据文件夹": "Open Data Folder",
    "就绪": "Ready",

    # ==================== 设置分区标题（CollapsibleSection）====================
    "Kv 主视觉图层": "Kv Main Visual",
    "视觉行为模式": "Switching Behavior",
    "效果": "Effects",
    "颜色渲染": "Color Rendering",
    "后处理": "Post-FX",
    "逐拍交替参数": "Beat Alternation",
    "实验性": "Experimental",
    # 2026-09-27 设置面板重组后的新分区标题（7 区 → 4 区，按用途归组）
    "演出行为": "Show Behavior",
    "画面效果": "Visual Effects",
    "性能": "Performance",
    # 「画面效果」里的子标签页（用户反馈：四组堆一起更乱 ⇒ 拆成子标签）
    "基础": "Basics",
    # 工具条「⋯」收纳菜单
    "⋯ 更多": "⋯ More",
    "更多：主题 / 语言 / 快捷键 / 导出日志 / 关于":
        "More: theme / language / hotkeys / export logs / about",
    # 「导出全部日志…」（只导出脱敏日志摘要）
    "导出全部日志…": "Export all logs…",
    "导出全部日志": "Export all logs",
    "打包脱敏日志摘要，不含配置文件":
        "Export redacted log summaries without configuration files",
    "Zip 压缩包 (*.zip)": "Zip archive (*.zip)",
    "导出失败：": "Export failed: ",
    "已导出 %d 个脱敏日志文件到：": "Exported %d redacted log file(s) to:",
    # ==================== 右键菜单（2026-09-27 P4：长条目拆短，说明挪进悬停提示）====================
    # ⚠ 短标题也必须进词表：菜单是用 i18n.retranslate(menu) 遍历替换的，缺了就露中文。
    "Solo": "Solo",
    "自动匹配模式": "Auto Match",
    "锁定画面": "Lock Picture",
    "保留透明通道": "Keep Alpha",
    "上移": "Move Up",
    "下移": "Move Down",
    "播放到图层": "Play to Layer",
    "排除自动匹配": "Exclude from auto-match",
    "已排除自动匹配（logo 等固定素材）": "Excluded from auto-match (logos etc.)",
    "未扫描（点扫描素材）": "Not scanned (hit Scan Media)",
    "全量重扫打标": "Full re-scan & tag",
    "只显示本层": "Show this layer only",
    "按曲风给本层自动挑素材": "Auto-pick clips for this layer by genre",
    "画面不随能量脉冲/漂移": "Picture ignores the energy pulse / drift",
    "保留素材自带的 alpha 通道（透明区域）":
        "Keep the clip's own alpha channel (transparent areas)",
    "更靠上（合成顺序）": "Further up (composite order)",
    "更靠下（合成顺序）": "Further down (composite order)",
    "立即切换，不等下一拍": "Switch immediately, do not wait for the next beat",
    "logo 等固定素材：不参与自动打标与匹配":
        "Fixed clips such as logos: not auto-tagged or auto-matched",
    "含已打标的一起重扫": "Re-scan everything, including already-tagged clips",

    # ==================== Kv 主视觉图层设置 ====================
    "静音判定阈值": "Silence Threshold",
    "电平低于该值视为静音；持续超过「静音触发延迟」后待机层切入":
        "Level below this counts as silence; the idle layer enters after it persists "
        "past “Silence Trigger Delay”",
    "自动检测底噪": "Auto-detect Noise Floor",
    "监听当前环境 3 秒，把阈值设为比底噪高 3dB（防场地设备噪音导致待机层乱切）":
        "Listens to the room for 3 s and sets the threshold 3 dB above the noise floor "
        "(prevents venue gear noise from making the idle layer flap)",
    "静音触发延迟": "Silence Trigger Delay",
    "声音消失后必须持续静音这么多秒，待机层才切入（防半拍停顿导致突兀闪现）":
        "Silence must last this long before the idle layer enters "
        "(avoids an abrupt flash during a half-beat pause)",
    "声音恢复切出延迟": "Audio-Return Exit Delay",
    "检测到声音恢复后，持续有声这么多秒才把待机层切出":
        "After audio returns, it must stay audible this long before the idle layer exits",
    "切入（没声音时把画面带进来）": "Enter (bring the idle visual in when silent)",
    "切入方式": "Enter Transition",
    "淡入（Fade）": "Fade",
    "硬切（Cut）": "Cut",
    "故障（Glitch）": "Glitch",
    "切入时长": "Enter Duration",
    "切出（有声音时把画面带出去）": "Exit (take the idle visual out when audio returns)",
    "切出方式": "Exit Transition",
    "淡出（Fade）": "Fade",
    "缩放（Zoom）": "Zoom",
    "切出时长": "Exit Duration",
    "素材切换速度": "Clip Rotation Speed",
    "Kv 显示期间每隔多少秒换下一个素材；0 = 不轮换（保持当前素材）":
        "While the idle layer shows, rotate to the next clip every N seconds; "
        "0 = no rotation (keep current clip)",
    "待机层：没声音时把画面带进来、有声音时带出去。完全独立，不参与自动切换，也不受其它任何设置影响。":
        "Idle layer: brings a visual in when silent, takes it out when audio returns. "
        "Fully independent — it does not take part in auto switching and is unaffected "
        "by any other setting.",

    # ==================== 颜色渲染色卡 ====================
    "原色": "Original",
    "赛博紫": "Cyber Purple",
    "故障红": "Glitch Red",
    "琥珀金": "Amber Gold",
    "电光粉": "Electric Pink",
    "深海蓝": "Deep Sea Blue",
    "霓虹青": "Neon Cyan",
    "霓虹绿": "Neon Green",
    "LUT：整体调色，细节保留最好（1.7ms/帧）\n双色调：灰度重映射成双色渐变，视觉差异最大，但浅色素材会变海报感":
        "LUT: overall grade with the best detail retention (1.7 ms/frame)\n"
        "Duotone: grayscale remapped to a two-color gradient — the biggest visual change, "
        "but bright clips turn poster-like",
    "高能量染色状态下，每隔多少秒平滑轮换一种颜色（1~60 秒）\n设得很小（1~3 秒）就是快速变色，注意别和频闪素材叠在一起":
        "While strongly colored, smoothly rotate to another color every N seconds (1–60 s)\n"
        "Very small values (1–3 s) mean rapid color cycling — avoid stacking it with flicker clips",
    "遇到带「频闪」标签的素材时，颜色渲染怎么办：\n休眠：颜色停掉，避免画面在闪、颜色同时在变\n不休眠：照常染色（想要颜色一致就选这个）\n随机：每次换到新素材随机决定休眠或染色，整段素材保持不变\n注：手动点色卡锁定的颜色永远优先，不受这一项影响":
        "What should color rendering do with clips tagged “Flicker”:\n"
        "Sleep: stop coloring, so the frame isn't flashing and shifting color at once\n"
        "Active: grade as usual (pick this if you want consistent color)\n"
        "Random: roll sleep/active once per new clip, then keep it for that clip\n"
        "Note: a color locked by clicking a swatch always wins, regardless of this setting",

    # ==================== 后处理：效果名 ====================
    "色差": "Chromatic Aberration",
    "辉光": "Bloom",
    "故障位移": "Glitch Displace",
    "曝光脉冲": "Exposure Pulse",
    "饱和度脉冲": "Saturation Pulse",
    "柔焦": "Soft Focus",
    "拖影": "Trails",
    "颗粒": "Grain",
    "像素化": "Pixelate",
    "径向频谱": "Radial Spectrum",
    "音频反应变形": "Audio Deform",
    "自动：根据曲风和能量自动挑选 2~3 个合适的效果并随高潮增强\n手动：自己逐个开效果、调强度":
        "Auto: picks 2–3 suitable effects by genre and energy, intensifying at peaks\n"
        "Manual: enable and tune each effect yourself",
    # ---- 效果保持（自动模式下多久重挑一组效果）----
    "效果保持": "Effect Hold",
    "实时（跟随能量）": "Live (follow energy)",
    "32 拍": "32 beats",
    "64 拍": "64 beats",
    "自动模式下，选好的一组效果保持多少拍之后再重新挑下一组。\n「实时」= 跟着能量即时变化（能量在门槛附近抖动时，效果会忽有忽无）；\n设成 8~64 拍则每组效果稳定停留一段时间，变化更有节奏感。":
        "In auto mode, how many beats a chosen set of effects stays before a new set is "
        "picked.\n“Live” = follows energy instantly (effects can flicker in and out when energy "
        "hovers near a threshold);\n8–64 beats keeps each set stable for a while, giving the "
        "changes a sense of rhythm.",
    "自动模式按当前曲风挑效果，强度跟着音乐能量连续变化。\n效果强度 = 能量 × 全局强度的 60%（全局强度只决定「多强」，不影响多久换一次效果）。":
        "Auto mode picks effects by the current genre; strength follows music energy "
        "continuously.\nEffect strength = energy × 60% of global strength (global strength "
        "sets how strong, not how often effects change).",
    "自动模式会根据当前曲风挑选效果，强度跟着音乐能量连续变化。\n效果强度 = 能量 × 全局强度的 60%（全局强度只作用于自动模式）。":
        "Auto mode picks effects by the current genre, with strength following music energy "
        "continuously.\nEffect strength = energy × 60% of global strength "
        "(global strength applies to auto mode only).",
    "手动模式独立生效：这里的强度就是它自己的数值，不受上面「全局强度」影响（全局强度只作用于自动模式）。":
        "Manual mode is independent: this strength is used as-is and is not affected by "
        "“Global Strength” above (that applies to auto mode only).",

    # ---- 各效果悬停说明 ----
    "红/蓝通道左右分离，边缘泛紫边（复古镜头感）":
        "Splits red/blue channels horizontally; edges get a purple fringe (retro lens look)",
    "亮部向外扩散柔光，暗场更梦幻":
        "Bright areas bleed into a soft glow; dark scenes feel dreamier",
    "随机横向撕裂 + 色块跳位（数字故障感）":
        "Random horizontal tearing and block displacement (digital glitch look)",
    "整幅画面的亮暗随音乐跳动": "Overall brightness pumps with the music",
    "颜色的浓淡随音乐跳动（高能量更艳）":
        "Saturation pumps with the music (more vivid at high energy)",
    "整体柔化：模糊 + 轻微发光（缓拍段更柔）":
        "Overall softening: blur plus a slight glow (gentler on calm sections)",
    "上一帧的残影叠上来，运动留下拖尾":
        "The previous frame lingers on top, leaving motion trails",
    "叠加噪点，胶片颗粒质感": "Adds noise for a film-grain texture",
    "马赛克方块（像素风）": "Mosaic blocks (pixel-art look)",
    "画面中心叠加 24 段环形频谱：低频橙红→高频青，随音乐跳动":
        "Overlays a 24-band radial spectrum at the center: low frequencies orange-red → "
        "high frequencies cyan, pulsing with the music",
    "画面切成 24 条横带，每条按对应频段强度左右错位（低频错得最多，撕裂/扭动感）":
        "Splits the frame into 24 horizontal bands, each shifted sideways by its band's "
        "energy (low frequencies shift most — a tearing / warping feel)",
    "红/蓝通道左右分离，边缘泛紫边（复古镜头感）\n\n强度：0 无效果，100 最强":
        "Splits red/blue channels horizontally; edges get a purple fringe (retro lens look)"
        "\n\nStrength: 0 = none, 100 = strongest",
    "亮部向外扩散柔光，暗场更梦幻\n\n强度：0 无效果，100 最强":
        "Bright areas bleed into a soft glow; dark scenes feel dreamier"
        "\n\nStrength: 0 = none, 100 = strongest",
    "随机横向撕裂 + 色块跳位（数字故障感）\n\n强度：0 无效果，100 最强":
        "Random horizontal tearing and block displacement (digital glitch look)"
        "\n\nStrength: 0 = none, 100 = strongest",
    "整幅画面的亮暗随音乐跳动\n\n强度：0 无效果，100 最强":
        "Overall brightness pumps with the music\n\nStrength: 0 = none, 100 = strongest",
    "颜色的浓淡随音乐跳动（高能量更艳）\n\n强度：0 无效果，100 最强":
        "Saturation pumps with the music (more vivid at high energy)"
        "\n\nStrength: 0 = none, 100 = strongest",
    "整体柔化：模糊 + 轻微发光（缓拍段更柔）\n\n强度：0 无效果，100 最强":
        "Overall softening: blur plus a slight glow (gentler on calm sections)"
        "\n\nStrength: 0 = none, 100 = strongest",
    "上一帧的残影叠上来，运动留下拖尾\n\n强度：0 无效果，100 最强":
        "The previous frame lingers on top, leaving motion trails"
        "\n\nStrength: 0 = none, 100 = strongest",
    "叠加噪点，胶片颗粒质感\n\n强度：0 无效果，100 最强":
        "Adds noise for a film-grain texture\n\nStrength: 0 = none, 100 = strongest",
    "马赛克方块（像素风）\n\n强度：0 无效果，100 最强":
        "Mosaic blocks (pixel-art look)\n\nStrength: 0 = none, 100 = strongest",
    "画面中心叠加 24 段环形频谱：低频橙红→高频青，随音乐跳动\n\n强度：0 无效果，100 最强":
        "Overlays a 24-band radial spectrum at the center: low frequencies orange-red → "
        "high frequencies cyan, pulsing with the music"
        "\n\nStrength: 0 = none, 100 = strongest",
    "画面切成 24 条横带，每条按对应频段强度左右错位（低频错得最多，撕裂/扭动感）\n\n强度：0 无效果，100 最强":
        "Splits the frame into 24 horizontal bands, each shifted sideways by its band's "
        "energy (low frequencies shift most — a tearing / warping feel)"
        "\n\nStrength: 0 = none, 100 = strongest",

    # ==================== 逐拍交替 / 输出 ====================
    "素材选取": "Clip Picking",
    "顺序": "Sequential",
    "随机": "Random",
    "末尾行为": "End Action",
    "循环": "Loop",
    "反向": "Reverse",
    "分辨率": "Resolution",
    "1080 x 1920 (竖屏)": "1080 x 1920 (Portrait)",
    "1080 x 1080 (方形)": "1080 x 1080 (Square)",
    "显示输出窗口": "Show Output Window",
    "先点「▶ 开始」后再使用输出设置":
        "Press “▶ Start” first, then use the output settings",
    "锁定比例": "Lock aspect ratio",
    "无边框": "Borderless",
    "窗口置顶": "Always on Top",

    # ==================== 素材库 / 混合模式 ====================
    "标签": "Tag",
    "图片": "Image",
    "视频": "Video",
    "导入文件夹": "Import Folder",
    "导入文件": "Import Files",
    "常规": "Normal",
    "减少": "Subtract",
    "屏幕": "Screen",
    "正片叠底": "Multiply",
    "变亮": "Lighten",
    "变暗": "Darken",

    # ==================== 状态行 / HUD（动态模板，供 i18n.Tf 使用）====================
    "自动": "Auto",
    "当前节奏: {}（{}）": "Tempo: {} ({})",
    "自动换色中（{}，剩余 {} 秒后轮换）": "Auto color cycling ({} · next in {} s)",
    "当前能量：{}　{}": "Energy: {}  {}",
    "  |  还有 {} 拍切换": "  |  {} beats to next switch",
    "  |  距八拍头 {} 拍（{} 秒）": "  |  {} beats ({} s) to next 8-beat phrase",
    "正在扫描… {}": "Scanning… {}",
    "当前：": "Current: ",
    "窗口模式（可拖动）": "Window mode (draggable)",
    "（主）": " (primary)",
    "显示器 {} 全屏{}  {}x{}": "Display {} fullscreen{}  {}x{}",

    # ==================== 颜色渲染状态文案（colorfx 输出，UI 状态行显示）====================
    "能量": "Energy",
    "已旁路": "Bypassed",
    "待机（Kv）不染色": "Idle (Kv) — not colored",
    "已关闭": "Off",
    "手动锁定「{}」（{}s 后回自动）": "Manually locked to “{}” (auto in {} s)",
    "频闪素材，颜色休眠": "Flicker clip — color asleep",
    "手动模式：请点色卡选色": "Manual mode: click a swatch to choose a color",
    "能量过低，颜色渲染已休眠": "Energy too low — color rendering asleep",
    "辅助染色（中低能量）": "Assisted coloring (mid-low energy)",
    "强制染色（高能量）": "Full coloring (high energy)",
    "未找到「使用说明.txt」，请确认它和程序放在同一目录。":
        "“使用说明.txt” was not found. Please keep it in the same folder as the program.",
    "版本信息、第三方组件、反馈渠道":
        "Version info, third-party components, feedback channels",

    # ==================== 快捷键设置表（「设置」列标签）====================
    "开始/停止": "Start / Stop",
    "顺序/随机（逐拍交替）": "Sequential / Random (Beat Alt.)",
    "逐拍交替开关": "Toggle Beat Alternation",
    "强度+": "Intensity +",
    "强度-": "Intensity −",
    "手动切换": "Manual Switch",
    "不自动切换": "no auto switching",
    "锁定素材": "Lock Clip",
    "输出全屏": "Output Fullscreen",
    "显示/隐藏界面": "Show / Hide UI",
    "颜色 Bypass（原片/调色）": "Color Bypass (original / graded)",
    "紧急恢复": "Panic Reset",

    # ==================== 打标产生的附加标签（tagger 亮度标签）====================
    "明亮": "Bright",
    "昏暗": "Dim",
    "中等": "Medium",
    "总电平": "Total Level",
    "图层 {}": "Layer {}",

    # ==================== 素材大小与位置 / 预览设置 ====================
    "大小": "Size",
    "水平位置": "Horizontal",
    "垂直位置": "Vertical",
    "旋转": "Rotation",
    "100% = 完整显示（保持比例）；位置为相对画面中心的百分比。\n只作用于当前素材，其它素材不受影响。":
        "100% = fit (keeps aspect ratio); position is a percentage relative to frame center.\n"
        "Applies to this clip only — other clips are unaffected.",
    "预览分辨率/刷新率只影响主界面预览窗口，不改变输出画面。":
        "Preview resolution / FPS affect the main-window preview only — "
        "the output frame is unchanged.",
    # ==================== 导入（后台批量） ====================
    "正在导入中，请稍候…": "Import in progress, please wait…",
    "正在扫描素材…": "Scanning clips…",
    "已发现 {} 个素材，正在导入…": "Found {} clips, importing…",
    "导入完成：新增 {} 个，跳过 {} 个（重复或无法识别）":
        "Import finished: {} added, {} skipped (duplicates or unsupported)",
    "　记得点「扫描打标」给新素材打标签":
        "  Remember to click “Scan & Tag” for the new clips",
    "导入出错：{}": "Import error: {}",
    "硬核系":
        "Hardcore family",
    "Hardstyle系":
        "Hardstyle family",
    "浩室系":
        "House family",
    "Trance系":
        "Trance family",
    "Techno系":
        "Techno family",
    "贝斯/回响系":
        "Bass / Dub family",
    "Drum & Bass系":
        "Drum & Bass family",
    "陷阱系":
        "Trap family",
    "车库/碎拍系":
        "Garage / Breakbeat family",
    "氛围/慢节奏":
        "Ambient / Downtempo",
    "电子其他":
        "Other Electronic",
    "嘻哈/R&B/灵魂":
        "Hip-Hop / R&B / Soul",
    "流行/摇滚":
        "Pop / Rock",
    "金属系":
        "Metal family",
    "爵士/古典/世界":
        "Jazz / Classical / World",
    "其他":
        "Other",
    "已选：":
        "Selected: ",
    "+ 新建曲风":
        "+ New Genre",
    "点击取消该标签":
        "Click to remove this tag",
    "（未选，下面勾选画面标签）":
        "(nothing selected — tick tags below)",
    "左侧按大类选一个曲风（每个大类末尾有「+ 新建曲风」），在右侧勾选它对应的画面标签。自动匹配时曲风先映射成这些标签，再和素材内容标签求交集挑素材。":
        "Pick a genre from the groups on the left (each group ends with “+ New Genre”), then tick its visual tags on the right. Auto matching maps the genre to these tags, then intersects them with clip tags to pick clips.",
    "删除当前曲风在映射表里的条目；自定义曲风同时从大类里移除":
        "Remove this genre from the mapping; a custom genre is also removed from its group",
    "在「{}」里新建曲风的英文名（如 Frenchcore）：":
        "New genre name in English for “{}” (e.g. Frenchcore):",
    "纠正曲风 - ": "Correct Genre - ",
    "在「{}」里新建一个曲风（会出现在纠正曲风里）":
        "Add a genre to “{}” (it will also show up in Fix Genre)",
    "退出全屏并按输出分辨率重置窗口大小": "Leave fullscreen and reset the window to the output resolution",
    "素材库": "Library",
    "全屏管理素材：搜索 / 筛选 / 导入 / 打标签（演出台那份原样不动）":
        "Manage clips full-screen: search / filter / import / tag (the Live-page copy stays untouched)",
    "这里是全屏版素材库，和「演出台」上那份是同一批素材（那份保持原样）。\n搜索 / 筛选 / 导入 / 右键扫描素材都在这里做；双击缩略图 = 播放到当前图层。\n如需将素材拖入指定图层，请切回「演出台」操作。":
        "This is the full-screen copy of the media library (same clips as the Live page, which stays untouched).\nSearch / filter / import / right-click to scan here; double-click a thumbnail to play it on the current layer.\nTo drag clips directly onto a layer, switch back to the Live page.",
    "排序 / 筛选": "Sort / Filter",
    "排序": "Sort",
    "BPM（按节拍网格）": "BPM (from beat grid)",
    "时长": "Duration",
    "只看文件缺失": "Missing files only",
    "换盘 / 改名之后找不到文件的曲目（修复清单）":
        "Tracks that can no longer be found after moving drives / renaming (repair list)",
    "重置筛选": "Reset filters",
    "BPM / 时长来自曲库扫描时建的节拍网格；「无节拍网格」的曲目"
    "八拍乐句对齐用不了，是需要处理的清单。":
        "BPM / duration come from the beat grid built during the library scan; "
        "tracks without a grid cannot use 8-beat phrase alignment — that is your "
        "to-do list.",
    "未分析": "Not analysed",
    "无网格": "No grid",
    "文件缺失": "File missing",
    "共 {} 首，已分析 {} 首（当前显示 {} 首）":
        "{} tracks, {} analysed (showing {})",
    "筛选后 {} / {} 首": "Filtered: {} / {}",
    # ==================== ASIO 低延迟输入 ====================
    "ASIO（低延迟）": "ASIO (low latency)",
    "正在检测 ASIO 驱动…": "Detecting ASIO driver…",
    "不可用：": "Unavailable: ",
    "绕过系统混音器直连声卡驱动，延迟 1~10ms。"
    "⚠ 同一驱动同时只允许一个程序使用 —— VirtualDJ / DAW 占着时会连不上，"
    "此时会自动回退到系统声音。":
        "Bypasses the system mixer and talks straight to the sound-card driver, "
        "latency 1-10 ms. "
        "⚠ A driver can only be used by one program at a time — if VirtualDJ or a DAW "
        "holds it, ASIO cannot connect and the app falls back to system sound automatically.",
    # ==================== 曲库封面大小 ====================
    "封面大小": "Cover size",
    # 小 / 中 / 大 已在文件上方「通用尺寸」处定义，此处不再重复（重复会被静默覆盖）
    "特大": "Extra large",
    # ==================== ASIO 输入通道 ====================
    "输入通道": "Input channels",
    "该驱动有 {} 路输入：{}。选你要采的那两路。":
        "This driver has {} input(s): {}. Pick the two you want to capture.",
    "读不到通道名（驱动可能正被别的程序占用），这里按序号选即可。":
        "Channel names are unavailable (the driver may be held by another program); "
        "pick by number instead.",
    # ==================== 曲风映射编辑器 ====================
    "让这个曲风不再映射到任何画面标签（保存后生效；自定义曲风同时从大类里移除）":
        "Make this genre map to no visual tags (applies after saving; a custom genre "
        "is also removed from its family)",
    # ==================== 「未完成」标注（2026-10-01）====================
    # 音源下拉里的 ASIO 项（panels.AudioSourceDialog）。注意：下拉项的类别是靠
    # **索引**（SOURCE_KEYS / _src_key()）取的，文案改动不影响任何分支逻辑。
    "ASIO（低延迟 · 未完成）": "ASIO (low latency · not finished)",
    "暂不可用：ASIO 采集功能尚未完成（条目保留，稍后版本再开放）。当前请选「系统声音」或「线路输入/声卡」。":
        "Not available yet: ASIO capture is not finished (the item stays for later). "
        "Please choose “System audio” or “Line-in / sound card” for now.",
    "局域网：等待对端…（点「应用」后开始连接，最多等 5 秒）":
        "LAN: waiting for remote… (click Apply to connect, up to 5s)",
    "⚠ 局域网对端未找到 —— 请确认 B 机已选「局域网音频」，端口一致，防火墙放行 UDP":
        "LAN peer not found — check that the other PC selected LAN Audio, ports match, and the firewall allows UDP",
    "端口 / 对端IP":
        "Port / Remote IP",
    "接收另一台电脑通过局域网发来的音频（需在 A 机运行「Easy Reality Send」）。零第三方依赖，两机需在同一局域网，防火墙放行 UDP。下方「设备」填端口（默认 47811），或直接填 A 机的 IP（如 192.168.1.100）以跳过自动发现。":
        "Receive audio sent over LAN from another PC (run Easy Reality Send on PC A). "
        "No third-party dependencies; both PCs must be on the same LAN with UDP allowed. "
        "In the field below enter the port (default 47811) or the IP of PC A "
        "(e.g. 192.168.1.100) to skip auto-discovery.",
    "在 A 机运行「Easy Reality Send」，两台电脑需在同一局域网。\n• 默认自动发现（填端口 47811 即可）\n• 自动发现连不上时，在这里直接填 A 机的 IP，如 192.168.1.100（也可写 192.168.1.100:47811）":
        "Run Easy Reality Send on PC A; both PCs must be on the same LAN.\n"
        "• Auto-discovery by default (just enter port 47811)\n"
        "• If auto-discovery fails, enter PC A's IP here, e.g. 192.168.1.100 "
        "(or 192.168.1.100:47811)",
    # ★ 2026-10-08（erlib 第二步）：导入曲库分析包（DJ 机扫好的曲风/封面/指纹/网格）
    "导入曲库分析包": "Import analysis package",
    "导入 %v/%m": "Import %v/%m",
    "导入中…": "Importing…",
    "导入 Easy Reality Library 导出的 .eravjlib（DJ 机扫好的曲风/封面/指纹/节拍网格）":
        "Import .eravjlib exported by Easy Reality Library "
        "(genre / cover / fingerprint / grid scanned on the DJ machine)",
    # ---- 曲库列表里的「导入包」展示（2026-10-08）----
    "导入包": "Import",
    "   ｜ 含导入包 {} 首": "   | incl. {} imported",
    # ★ 2026-10-31（用户「导入重复的歌也没提醒」）：导入行与本机重复时在状态栏说明
    "（与本机合并 {} 首）": " ({} merged with local)",
    "查看信息": "View Info",
    "曲名": "Title",
    "艺人": "Artist",
    "来自导入曲库分析包（本机没有该音频文件，靠指纹识别）":
        "From an imported library analysis package "
        "(no audio file on this machine; identified by fingerprint)",
    "导入包曲目": "Imported Track",
    # ---- 曲库删除 / 批量删除（2026-10-09）----
    "删除已勾选": "Delete Checked",
    "删除当前勾选的曲目（本机曲库 + 导入库）；码表派生行请到「码表」页删除该表":
        "Delete the checked tracks (local library + imported library); "
        "cue-sheet rows must be removed by deleting the sheet on the Cue Sheets page",
    "请先勾选要删除的曲目。": "Check the tracks you want to delete first.",
    "勾选的都是码表派生行，曲库里没有可删除的实体。\n"
    "请到「码表」页删除对应码表，这些行会自动消失。":
        "All checked rows come from cue sheets; there are no library entries to delete.\n"
        "Delete the cue sheet on the Cue Sheets page and these rows will disappear.",
    "删除已勾选的 {} 首？": "Delete the {} checked track(s)?",
    "· 本机曲库：{} 首（会删除指纹/分析数据，音频文件不动）":
        "· Local library: {} track(s) (fingerprints/analysis are deleted; audio files are kept)",
    "· 导入库：{} 首（会删除封面/指纹）":
        "· Imported library: {} track(s) (covers/fingerprints are deleted)",
    "· 另有 {} 首码表派生行不会删除（请到「码表」页处理）":
        "· {} cue-sheet row(s) will not be deleted (manage them on the Cue Sheets page)",
    "删除后无法在软件内撤销。": "This cannot be undone inside the app.",
    "删除失败：{}": "Delete failed: {}",
    "从曲库移除（{} 首）": "Remove from library ({} tracks)",
    "从导入库移除": "Remove from imported library",
    "从导入库移除（{} 首）": "Remove from imported library ({} tracks)",
    "\n…等共 {} 首": "\n…{} tracks in total",
    "从曲库移除这 {} 首？\n\n{}\n\n会从曲库列表移除，并删除它们的指纹/节拍网格等分析数据（之后不再识别这些歌）；音频文件本身不会被删除。":
        "Remove these {} tracks from the library?\n\n{}\n\n"
        "They are removed from the library list, and their fingerprints/grid "
        "analysis are deleted (they will no longer be recognized); the audio "
        "files themselves are not deleted.",
    "从导入库移除这 {} 首？\n\n它们的曲风、封面与指纹会一起删除 —— 删除后就不再认得这些歌；本机自己扫描的曲目不受影响。":
        "Remove these {} tracks from the imported library?\n\n"
        "Their genre, cover and fingerprints are deleted as well — they will "
        "no longer be recognized; tracks scanned on this machine are unaffected.",
    # ---- 曲库面板三项增强（2026-10-09）：复选框多选 / 来源筛选 / 行尾包名 ----
    "来源": "Source",
    "仅本机": "Local only",
    "早期导入": "Early import",
    "全不选": "Deselect All",
    "   ｜ 已勾选 {} 首": "   | {} checked",
    "从曲库移除勾选的 {} 首": "Remove checked from library ({} tracks)",
    "从导入库移除勾选的 {} 首":
        "Remove checked from imported library ({} tracks)",
    # ==================== 曲库左栏 排序 / 筛选 下拉项（2026-10-10 审计补齐）====================
    # ⚠ 这些标签以「模块常量列表」形式传给 addItem，AST 覆盖度工具扫不到，但确为显示文案。
    "原顺序": "Original Order",
    "BPM 从低到高": "BPM Low → High",
    "BPM 从高到低": "BPM High → Low",
    "时长从短到长": "Duration Short → Long",
    "时长从长到短": "Duration Long → Short",
    "无节拍网格": "No Beat Grid",
    "时长未知": "Duration Unknown",
    "<3 分钟": "<3 min",
    "3–5 分钟": "3–5 min",
    "5–7 分钟": "5–7 min",
    "≥7 分钟": "≥7 min",
    # ==================== 曲库里「码表带来的曲目」（2026-10-17）====================
    # 派生行（青绿）：只列本机曲库没覆盖的码表曲目，跟随码表存在/消失。
    "仅码表 · 未入库": "Cue sheets only · Not in library",
    # ★ 2026-10-30：码表曲目**本机也有**时的入口（此前只有"未入库"那批，
    #   一旦本机分析数据完整，码表在曲库面板上就"消失"了）。
    "码表内曲目（{} 首）": "Cue-sheet tracks ({})",
    # ★ 2026-10-30：码表行分"演出中 / 未装载"两档（绿 / 灰）+ 图例与 tooltip。
    "演出中": "In show",
    "未装载": "Not loaded",
    "来自码表「{}」——正在演出中使用": "From cue sheet “{}” — in use in the show",
    "该表已装载在图层里：切歌、换位置、素材切换都跟着它。":
        "This sheet is loaded: track changes, position and clip switches follow it.",
    "来自码表「{}」——当前未装载": "From cue sheet “{}” — not loaded",
    "只作为曲库参考，不参与演出切换。":
        "Reference only; it does not drive the show.",
    "码表曲目的颜色只表示「是否正在参与演出」：\n"
    "· 青绿 = 该表已装载（绑定到图层），演出中会跟着它切素材 / 换位置\n"
    "· 灰　 = 该表只在曲库里参考，当前没装载，不影响演出\n"
    "「来源」列会写明表名，并标「演出中」或「未装载」。":
        "Colours on cue-sheet rows only mean “is it driving the show?”\n"
        "· Teal = the sheet is loaded (bound to a layer); the show follows it\n"
        "· Grey = reference only, not loaded, does not affect the show\n"
        "The Source column shows the sheet name plus In show / Not loaded.",
    # ★ 2026-10-30：导入码表后「本机已有同一首」的弹窗（按**指纹内容重合率**判定）。
    "「{}」里有 {} 首歌，本机曲库已经有同一首：":
        "“{}” contains {} track(s) you already have in this library:",
    "　· {}　←　{}（指纹吻合 {:.0f}%）": "　· {}　←　{} (fingerprint match {:.0f}%)",
    # ⚠ key 必须与 `cue_page.SAME_SONG_DETAIL` **逐字一致**（测试会校验）
    "判定方式：按音频指纹内容比对（不依赖文件名或封装格式）。\n"
    "同一首歌换专辑、换容器或重新压制后，仍可通过指纹内容大面积重合自动认出。\n"
    "\n"
    "这些歌不会在曲库里重复出现：本机那一条会标上「码表：表名」并用颜色区分\n"
    "（青绿 = 这张表正在演出中，灰 = 未装载）。\n"
    "演出时画面用码表的编排；BPM / 段落仍用本机的分析结果。":
        "How this is decided: audio fingerprint content overlap (independent of filename or container).\n"
        "Re-releasing, repackaging, or re-encoding the same track still matches via fingerprint overlap.\n"
        "\n"
        "These tracks are NOT duplicated in the library: the local row is tagged "
        "“Cue sheet: <name>” and colour-coded (teal = that sheet is in the show, grey = not loaded).\n"
        "The show uses the cue sheet's arrangement; BPM / sections still come from local analysis.",
    "码表：{}": "Cue sheet: {}",
    "未入库": "Not in library",
    "未命名": "Untitled",
    "指纹": "Fingerprint",
    "指纹 {}": "Fingerprint {}",
    "码表": "Cue sheet",
    "码表曲目": "Cue Sheet Track",
    "   ｜ 含码表 {} 首": "   | incl. {} from cue sheets",
    "码表曲目跟随码表：打开「码表」页处理…":
        "Cue-sheet tracks follow their sheet: open the “Cue Sheets” page to manage…",
    "在「码表」页删除这张表后，这些派生行会自动消失":
        "Delete the sheet on the “Cue Sheets” page and these derived rows disappear automatically",
    "来自码表（本机曲库未收录；码表删除后这行自动消失）":
        "From a cue sheet (not in the local library; this row disappears "
        "when the sheet is deleted)",
    # ==================== 曲风映射「恢复默认」确认（2026-10-10 审计补齐）====================
    "确定恢复内置的默认曲风→画面标签映射吗？\n你保存过的自定义映射将被清除。":
        "Reset the built-in genre → visual-tag map?\n"
        "Your saved custom map will be cleared.",
    # ==================== 曲库移除失败提示（2026-10-10 审计补齐）====================
    "移除失败，这 {} 首未从曲库移除：\n{}":
        "Removal failed. These {} tracks were not removed from the library:\n{}",
    "移除失败，这 {} 首未从导入库移除：\n{}":
        "Removal failed. These {} tracks were not removed from the imported library:\n{}",
    # ==================== 预览「下一个」缩略图提示（2026-10-10 审计补齐）====================
    "[{}]  下一个：{}": "[{}]  Next: {}",
    # ==================== 快捷键冲突提示（2026-10-10 审计补齐）====================
    "快捷键冲突": "Hotkey Conflict",
    "检测到 {} 组重复快捷键（{}）；只有先配置的那个会生效，请在快捷键设置里改成不同的键。":
        "Found {} duplicate hotkey group(s) ({}); only the first configured one takes "
        "effect — please change them to different keys in the hotkey settings.",
    # ==================== 码表 UI（2026-10-17 审计补齐）====================
    "这张码表的曲目没填 BPM：按「1 拍 = 1 秒」换算（两端一致，位置不会因此错位）。想按小节查看或对齐时再补 BPM。":
        "This cue sheet has no BPM: positions are converted at 1 beat = 1 second "
        "(both ends use the same factor, so timing stays correct). Add a BPM only "
        "if you want to view or align by bar.",
    "这张码表包含以下曲目。选一首绑定到当前演出（已接入指纹认歌，之后会自动选表）：":
        "This cue sheet contains the following tracks. Pick one to bind to the current "
        "performance (fingerprint recognition is wired in, so the sheet is chosen "
        "automatically from now on):",
    "指纹认歌认不出时的手动兜底：按下即认为「这首歌从 0:00 开始」，按挂钟喂拍位。":
        "Manual fallback for when fingerprint recognition cannot identify the track: "
        "pressing this treats the song as starting at 0:00 and feeds beat positions "
        "from the wall clock.",
    "正在准备素材…（首次导入需要解压包内素材，请稍候）":
        "Preparing media… (the first import has to extract the embedded media, "
        "please wait)",
    "引擎或图层不可用（无法装载码表）。":
        "Engine or layer unavailable (cannot load the cue sheet).",
    "有 %d 个素材没找到，请指定素材目录（可取消）":
        "%d media file(s) not found. Please choose the media folder (you can cancel).",
    "只显示本层（码表以外的图层全部隐藏）": "Show only this layer (hide everything else)",
    "只清掉本次运行的码表（画面立刻交还给其它图层）；要永久移除请到「码表」页删除":
        "Clears the cue sheet for this run only (picture hands back to the other layers); go to the Cue page to remove it permanently",
    "清掉本次装载的码表，并把这个图层变回普通图层（会保存）；下次启动不会再自动装回来":
        "Clears the loaded cue sheet and turns this layer back into a normal layer (saved; it will not be re-mounted on next launch)",
    # ---- 颜色渲染 / 后处理状态回显（2026-10-23）----
    "码表接管中，已跳过": "cue sheet is in control — skipped",
    "Kv 待机层接管，已跳过": "Kv standby layer is in control — skipped",
    "总开关已关闭": "master switch is off",
    "后处理：本帧无生效效果": "Post-processing: no effect active this frame",
    "强度为 0（能量过低或全局强度为 0）": "Strength is 0 (energy too low, or global strength is 0)",
    "后处理：{}": "Post-processing: {}",
    "后处理（{}）：{}": "Post-processing ({}): {}",
    # ---- 素材切换：手动模式 / 停止切换本层（2026-10-25）----
    "手动切换素材": "Switch Clip Manually",
    "停止切换本层素材": "Stop Switching This Layer",
    "恢复切换本层素材": "Resume Switching This Layer",
    "手动（不自动切换）": "Manual (no auto switching)",
    "手动切换": "Manual Switch",
    "不自动切换": "no auto switching",
    "本层停在这一张素材上，不再自动换；也挡不住你手动切":
        "Pins this layer to the current clip — no more auto switching, "
        "but manual switching still works",
    "立刻切到本层的下一个素材（不影响其它图层与节奏）":
        "Switch this layer to its next clip right away — other layers and the "
        "global switch countdown are left alone",
    "自动：按能量/瞬态自己挑「16 拍 / 8 拍」\n8 拍 / 16 拍 / 逐拍交替：固定用这一种节奏\n手动（不自动切换）：永远不自动换素材，只在素材右键「手动切换素材」、「播放此素材」或按「下一素材」快捷键时换。Kv 待机层与码表不受影响。":
        "Auto: picks 16 beats / 8 beats by energy and transients\n"
        "8 beats / 16 beats / Beat: always use that one tempo\n"
        "Manual (no auto switching): never switches on its own — only via the clip "
        "menu (Switch Clip Manually / Play This Clip) or the Next Clip hotkey. "
        "The Kv standby layer and cue sheets are unaffected.",
    "自动": "Auto",
    "手动": "Manual",
    # ---- ASIO 输入（2026-10-22 新增，补译）----
    "ASIO（低延迟 · 声卡）": "ASIO (low latency · audio interface)",
    "ASIO：尚未启动（点「应用」后开始采集）": "ASIO: not started yet (click Apply to start capture)",
    "（已回退到系统声音）": " (fell back to system audio)",
    "⚠ ASIO 打开失败：": "⚠ ASIO failed to open: ",
    "✅ ASIO 已启用：": "✅ ASIO enabled: ",
    "未检测到 ASIO 驱动：请先安装声卡自带的 ASIO 驱动（或 ASIO4ALL），再回到本页点「刷新」。":
        "No ASIO driver found. Install the ASIO driver that came with your audio interface "
        "(or ASIO4ALL), then come back to this page and click Refresh.",
    "低延迟声卡输入：选本项后，在「设备」里选 ASIO 驱动（如 %s），再用右侧「输入通道」选第几路输入。ASIO 抓不到…":
        "Low-latency audio-interface input: after selecting this, pick the ASIO driver (e.g. %s) "
        "under Device, then choose the input channel on the right. ASIO cannot capture…",
    "低延迟声卡输入：选本项后，在「设备」里选 ASIO 驱动（如 %s），再用右侧「输入通道」选第几路输入。ASIO 抓不到别的程序播放的声音，只录声卡输入。":
        "Low-latency audio-interface input: after selecting this, pick the ASIO driver (e.g. %s) "
        "under Device, then choose the input channel on the right. ASIO cannot capture what other "
        "apps are playing — it only records the interface's own inputs.",
    "在左侧选择一个码表查看详情": "Select a cue sheet on the left to see its details",
    "自动模式按当前曲风挑效果；强度 = 全局强度（上限六成）× 能量。\n能量 0.15 以下休眠、0.70 以上满额 —— 缓拍几乎无效果，高潮最明显。":
        "Auto mode picks effects by genre; strength = global strength (capped at 60%) × energy.\n"
        "Sleeps below 0.15 energy, full above 0.70 — almost nothing in calm parts, strongest at the drop.",

    # ---- 曲库查重（2026-10-29）----
    '发现重复曲目': 'Duplicate tracks found',
    '项目': 'Item',
    '文件 A': 'File A',
    '文件 B': 'File B',
    '标题': 'Title',
    '作者': 'Artist',
    '格式 / 大小': 'Format / Size',
    '有码表': 'Cue sheet',
    '完整路径': 'Full path',
    '是': 'Yes',
    '否': 'No',
    '都保留': 'Keep both',
    '稍后决定': 'Decide later',
    '查重': 'Find duplicates',
    '没有发现重复曲目。': 'No duplicate tracks found.',
    '指纹重合 {}%（名字不同，但确认是同一段音频）': 'Fingerprint overlap {}% (different names, same audio)',
    '标题相似度 {}%，时长相差 {} 秒': 'Title similarity {}%, duration differs by {} s',
    '同一段音频在曲库里放两份，认歌的票会被劈成两半 —— 表现是「有时认得出、有时认不出」。建议只留一份。': "Two copies of the same audio split the recognition votes in half -- the symptom is 'sometimes it recognises, sometimes it doesn't'. Keep just one.",
    '建议保留 A —— 它有码表。': 'Suggestion: keep A -- it has a cue sheet.',
    '建议保留 B —— 它有码表。': 'Suggestion: keep B -- it has a cue sheet.',
    '建议保留 {} —— 文件更大，通常是无损那份。': 'Suggestion: keep {} -- larger file, usually the lossless one.',
    '保留 A，移除 B': 'Keep A, remove B',
    '保留 B，移除 A': 'Keep B, remove A',
    '移除只删曲库条目，不会删除磁盘上的音频文件。': 'Removing only deletes the library entry; audio files on disk are untouched.',
    '已从曲库移除 {} 份重复条目（磁盘上的音频文件没有动）。': 'Removed {} duplicate entries from the library (audio files on disk untouched).',
    '找出曲库里重复的同一首歌（同一段音频放两份会让认歌变差）': 'Find duplicate tracks in the library (two copies of the same audio hurt recognition)',

    '请保留你平时播放的那一份 —— 另一份只是重复入库。': 'Keep the copy you actually play -- the other one is just a duplicate import.',
}


# ============================================================================
# 素材标签（Tag）双语：直接复用 tags_def 里已有的中英对照，批量注入词表。
#
# 关键约束：标签的**中文原值是数据**（写进 config 的 clip_tags、参与曲风匹配），
# 绝不能因为切语言而改变。这里只把「显示名」映射出来 —— UI 显示标签时走本词表，
# 数据层始终用中文原值，所以切换语言不会影响匹配结果。
# ============================================================================
def _inject_tag_labels():
    """素材标签的显示名。★ 2026-10-30 用户「大砍刀」后只剩两组（动态/频闪、铺满/局部），
    CLIP 内容词表与亮度三档一并删除，这里不再遍历 TAG_CATEGORIES / ALL_TAGS。"""
    try:
        from tags_def import (DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_HIGH, DYNAMIC_FLICKER,
                              COVERAGE_FULL, COVERAGE_PART)
    except Exception:
        return
    for zh, en in ((DYNAMIC_LOW, "Low Motion"), (DYNAMIC_MID, "Mid Motion"),
                   (DYNAMIC_HIGH, "High Motion"), (DYNAMIC_FLICKER, "Flicker"),
                   (COVERAGE_FULL, "Full Frame"), (COVERAGE_PART, "Partial")):
        ZH2EN.setdefault(zh, en)


# ---------------- 码表（演出端）对话框 ----------------
ZH2EN.update({
    "码表（演出端）…": "Cue Sheet (Show)…",
    "码表（演出端）": "Cue Sheet (Show)",
    "导入 .ercue…": "Import .ercue…",
    "指定素材目录…": "Set media folder…",
    "最近：": "Recent:",
    "打开": "Open",
    "绑定到：": "Bind to:",
    "启用（接管画面）": "Enable (take over)",
    "卸下": "Unload",
    "手动起拍（临时位置源）": "Manual beat start (temp position source)",
    "高级": "Advanced",
    "定位档位（seek 频率）": "Seek profile (seek frequency)",
    "自动（按格式）": "Auto (per format)",
    "保守（只入场，最省）": "Conservative (entry only)",
    "关闭（完全不 seek）": "Off (no seek)",
    "清空最近文件": "Clear recent files",
    "选择要绑定的曲目": "Choose a track to bind",
    "这个图层用哪张码表": "Which cue sheet for this layer",
    "换表 / 导入码表…": "Change / import cue sheet…",
    "从这个图层卸下码表": "Unload cue sheet from this layer",
    "关闭": "Close",
    "（未装载码表）": "(no cue sheet loaded)",
    "码表：这个图层由码表接管（点开可换表 / 卸下）": "Cue sheet: this layer is driven by a cue sheet (click to change/unload)",

    # ==================== 码表管理页（第 4 个页签）+ 码表图层 ====================
    "码表": "Cue Sheets",
    "演出前准备：管理 .ercue 码表（查看 / 添加 / 删除 / 定位）":
        "Pre-show: manage .ercue cue sheets (view / add / remove / locate)",
    "这里管理演出端可用的码表文件：查看 / 添加 / 移除 / 定位。双击一行查看详情（只读）。\n"
    "「删除」只把码表从列表里移除，不会删除磁盘上的 .ercue 文件。"
    "编排请在 Easy Reality Cue 里做，演出端只负责执行。":
        "Manage the cue-sheet files available to the show: view / add / remove / locate. "
        "Double-click a row for read-only details.\n"
        "“Delete” only removes the cue sheet from this list — it does NOT delete the "
        ".ercue file on disk. Authoring is done in Easy Reality Cue; the show only plays it.",
    "添加…": "Add…",
    "定位文件": "Show in folder",
    "更多操作…": "More actions…",
    "打开码表对话框：最近文件 / 手动绑歌 / 手动起拍 / 定位档位":
        "Open the cue-sheet dialog: recent files / manual track bind / manual beat start / seek profile",
    "从列表移除（不删除磁盘文件）": "Remove from list (does NOT delete the file)",
    "在资源管理器里选中这个码表文件": "Reveal this cue-sheet file in Explorer",
    "重新读取码表包的表头（文件改过才重读）":
        "Re-read cue-sheet headers (only files that changed)",
    "导入 .ercue 码表包（可多选）": "Import .ercue cue sheets (multi-select)",
    "导入码表": "Import cue sheet",
    "码表包 (*.ercue);;所有文件 (*)": "Cue sheet (*.ercue);;All files (*)",
    "表名": "Sheet",
    "覆盖曲目": "Covers",
    "片段": "Clips",
    "修改时间": "Modified",
    "已绑图层": "Bound layer",
    "{} 首": "{} track(s)",
    "{} 片段": "{} clip(s)",
    "{} 张码表": "{} cue sheet(s)",
    "共 {} 张码表": "{} cue sheet(s) in total",
    "{}（文件已丢失）": "{} (file missing)",
    "{} 张文件已丢失（请「删除」后重新「添加」，或用「定位文件」检查）":
        "{} file(s) missing — remove and re-add them, or use “Show in folder” to check",
    "已绑图层：{}": "Bound layers: {}",
    "删除码表": "Delete cue sheet",
    "请先选中要移除的码表。": "Select the cue sheet(s) to remove first.",
    "从列表移除以下 {} 张码表？": "Remove these {} cue sheet(s) from the list?",
    "只会从列表里移除，不会删除磁盘上的 .ercue 文件。\n"
    "（之后仍可用「添加…」重新导入）":
        "This only removes them from the list — the .ercue files on disk are untouched.\n"
        "(You can add them again later with “Add…”.)",
    "移除": "Remove",
    "码表索引不可用，无法移除。": "Cue-sheet index unavailable; cannot remove.",
    "已从列表移除 {} 张码表（磁盘文件仍在）。":
        "Removed {} cue sheet(s) from the list (files on disk untouched).",
    "已导入 {} 张码表。右键一行可以「绑到图层…」。":
        "Imported {} cue sheet(s). Right-click a row to “Bind to layer…”.",
    "已导入 {} 张码表。": "Imported {} cue sheet(s).",
    # —— 码表包里的完整指纹 → 指纹库（cue_fp_pack / 码表管理页状态行）——
    # 为什么要有这几条：歌不在本机曲库时，靠包内 `fp/<fp_id>.bin` 灌进指纹库也能认出来。
    "正在把码表里的指纹写进指纹库…":
        "Writing the fingerprints from the cue sheet into the fingerprint DB…",
    "正在移除码表指纹…": "Removing the cue-sheet fingerprints…",
    "码表指纹已入库：{}（{} 首 / {} 条，{} ms）":
        "Cue-sheet fingerprints imported: {} ({} track(s) / {} hash(es), {} ms)",
    "码表指纹：{}（复用本机 {} 首，无需重复导入）":
        "Cue-sheet fingerprints: {} (reused {} local track(s), no duplicates imported)",
    "码表指纹：{}（复用本机 {} 首，新增 {} 首 / {} 条，{} ms）":
        "Cue-sheet fingerprints: {} (reused {} local track(s), added {} track(s) / {} hash(es), {} ms)",
    "码表指纹：{} 包里没有指纹（老包，跳过）":
        "Cue-sheet fingerprints: {} has none in the package (old package, skipped)",
    "码表指纹：{} 读不出曲目": "Cue-sheet fingerprints: cannot read tracks from {}",
    "已移除码表指纹：{}（{} 条）": "Cue-sheet fingerprints removed: {} ({} hash(es))",
    "码表指纹处理失败：{}": "Cue-sheet fingerprint handling failed: {}",
    # —— 认歌 / 选曲目（cue_ui）：导入**不弹窗**，放歌后自动选对应那首 ——
    "正在播放：{} — {}": "Now playing: {} — {}",
    "正在播放 song_id={}": "Now playing song_id={}",
    "选曲目…": "Pick track…",
    "这张表有多首歌的编排时，在这里手动指定要跟哪一首（不指定也能用：放歌后会自动认）":
        "If this sheet arranges several songs, pick the one to follow here "
        "(optional — it is recognised automatically once the song plays)",
    "已装载码表，但没有绑定曲目 ⇒ 图层不接管（请选一首曲目）。":
        "The cue sheet is loaded but no track is bound, so the layer does not take "
        "over (pick a track first).",
    "已按 {} 命中曲目（{}）。": "Track matched by {} ({}).",
    "{}，但表里没有对应的曲目 ⇒ 不预设曲目。":
        "{} — but this sheet has no matching track, so no track is preselected.",
    "这张表只有一首歌的编排：已直接绑定 —— {}。":
        "This sheet arranges a single song: bound directly — {}.",
    "这张表有 {} 首歌的编排：已装表，放歌后会自动选对应的那首。":
        "This sheet arranges {} songs: loaded without binding; the matching one is "
        "chosen automatically once the song plays.",
    "切换曲目失败：{}": "Failed to switch track: {}",
    "已手动指定曲目：{} — {}。": "Track set manually: {} — {}.",
    "未选择曲目 ⇒ 已装表但不接管（画面仍走普通自动调度）。":
        "No track selected — the sheet is loaded but does not take over "
        "(normal auto scheduling continues).",
    "以下 {} 个文件不是有效的码表包：": "These {} file(s) are not valid cue-sheet packages:",
    "请先选中一行。": "Select a row first.",
    "文件和目录都不存在了：{}": "File and folder no longer exist: {}",
    "刷新": "Refresh",
    "已装载码表，但没有绑定曲目 ⇒ 这个图层暂不接管（画面仍走普通自动调度）。":
        "The cue sheet is loaded but no track is bound, so this layer is not taken "
        "over yet (normal auto scheduling continues).",
    "刷新码表": "Refresh cue sheets",
    "查看详情…": "View details…",
    "绑到图层…": "Bind to layer…",
    "删除（仅从列表移除）": "Delete (remove from list only)",
    "请先选中要绑定码表。": "Select a cue sheet first.",
    "请先选中一张码表。": "Select a cue sheet first.",
    "当前没有图层。": "There are no layers yet.",
    "绑到图层": "Bind to layer",
    "把码表「{}」应用到哪个图层？": "Apply cue sheet “{}” to which layer?",
    "（码表层）": " (cue layer)",
    "提示：被绑定的图层会变成「码表图层」，画面由码表接管；普通素材不会被删除。":
        "Note: the bound layer becomes a “cue layer” and its picture is driven by the "
        "cue sheet. Regular clips are not deleted.",
    "绑定": "Bind",
    "加载码表模块失败：{}": "Failed to load the cue-sheet module: {}",
    "已把「{}」绑到图层「{}」。": "Bound “{}” to layer “{}”.",
    "选择码表": "Choose a cue sheet",
    "选择这张图层要应用的码表：": "Choose the cue sheet this layer should use:",
    "还没有码表。\n\n请先到「码表」页签（第 4 个）点「添加…」导入 .ercue 码表包，"
    "再回来选择。":
        "No cue sheets yet.\n\nOpen the “Cue Sheets” tab (4th one) and click “Add…” to "
        "import a .ercue package, then come back and choose one.",
    "码表详情 — {}": "Cue sheet details — {}",
    "表名：{}": "Sheet: {}",
    "画布：{} × {}": "Canvas: {} × {}",
    "曲目：{} 首 ｜ 片段：{} 个 ｜ 素材：{} 个": "Tracks: {} | Clips: {} | Media: {}",
    "文件：{}": "File: {}",
    "大小：{} ｜ 修改时间：{}": "Size: {} | Modified: {}",
    "格式版本：{} ｜ 要求主机版本：{}": "Format version: {} | Required host version: {}",
    "无": "None",
    "曲目（含 BPM 与每层片段数）": "Tracks (BPM and clips per layer)",
    "曲目": "Track",
    "艺术家": "Artist",
    "层 / 片段": "Layers / clips",
    "每层片段数": "Clips per layer",
    "{} 层 / {} 片段": "{} layer(s) / {} clip(s)",
    "内嵌素材清单": "Embedded media",
    "文件名": "File name",
    "片段 ID": "Clip ID",
    "透明 / 内嵌": "Alpha / embedded",
    "透明": "Alpha",
    "内嵌": "Embedded",
    "(无标题)": "(untitled)",
    "无（退化 1 拍=1 秒）": "None (fallback: 1 beat = 1 s)",
    "读取失败：{}": "Failed to read: {}",
    "文件不存在：{}": "File not found: {}",
    "码表页加载失败：{}": "Failed to load the cue-sheet page: {}",
    "新建「码表图层」—— 选择这张图层要应用的码表：":
        "New “cue layer” — choose the cue sheet to apply:",
    "打开码表列表失败：{}": "Failed to open the cue-sheet list: {}",
    "码表图层（按码表接管画面）": "Cue layer (picture driven by a cue sheet)",
    "码表图层": "Cue layer",
    "码表图层：画面由码表接管（片段入点/出场都按码表走）。\n"
    "确定后会让你选择「应用哪一张码表」——还没导入码表的话，\n"
    "请先到「码表」页签点「添加…」。":
        "Cue layer: its picture is driven by a cue sheet (clip in/out points follow it).\n"
        "After you confirm, you'll pick which cue sheet to apply — if you haven't "
        "imported one yet,\nuse “Add…” on the “Cue Sheets” tab first.",
    "（无码表）": "(no cue sheet)",
    "（已绑定的码表）": "(bound cue sheet)",
    "导入新码表…": "Import new cue sheet…",
    "码表：（无码表）—— 选一张表让本图层由码表接管":
        "Cue sheet: (none) — pick one to let this layer be driven by it",
    "码表：{}（选择换表 /「（无码表）」卸下）":
        "Cue sheet: {} (pick another to change, or “(no cue sheet)” to unload)",
    "码表：{}（包：{}）": "Cue sheet: {} (package: {})",
    "重载码表失败：{}": "Failed to reload the cue sheet: {}",
    # ==================== 码表详情：素材缩略图带（2026-10 新增）====================
    "素材缩略图": "Clip thumbnails",
    "素材缩略图（这张表没有用到素材）": "Clip thumbnails (this sheet uses no clips)",
    "素材缩略图（{} 个素材 ｜ {} 张有图）":
        "Clip thumbnails ({} clips, {} with a thumbnail)",
    "无图": "No image",
    "素材：{} ｜ 片段 ID：{}": "Clip: {} | Clip ID: {}",
    "素材：{} ｜ 片段 ID：{}\n没有缩略图（老码表包可能不带 thumbs/）":
        "Clip: {} | Clip ID: {}\nNo thumbnail (older packages may not include thumbs/)",
    "Kv 主视觉图层已存在":
        "A KV main-visual layer already exists",
    "Spout 不可用":
        "Spout unavailable",
    "删除失败":
        "Delete failed",
    "导入素材设置":
        "Import settings",
    "局域网：":
        "LAN: ",
    "没有曲目":
        "No tracks",
    "素材文件缺失":
        "Media file missing",
    "拍位 %.2f（%.2fs @ %s BPM）":
        "Beat %.2f (%.2fs @ %s BPM)",
    "拍位 %.2f（%.2fs @ %s）":
        "Beat %.2f (%.2fs @ %s)",
    "码表：%s ｜ 画布 %dx%d ｜ 曲目：%s ｜ BPM：%s ｜ 片段：%d ｜ 已绑图层：%s":
        "Cue sheet: %s | Canvas %dx%d | Track: %s | BPM: %s | Clips: %d | Bound layer: %s",
    "码表图层：画面由码表接管（片段入点/出场都按码表走）。\n":
        "Cue layer: the cue sheet drives the picture (clip in/out follow the sheet).\n",
})

CATEGORY_EN = {
    "颜色": "Color",
    "元素特效": "Effects",
    "场景": "Scene",
    "人物生物": "People & Creatures",
    "风格": "Style",
}

ZH2EN.update({
    "正在备份并整理数据…": "Backing up and organizing data…",
    "数据迁移": "Data migration",
    "正在备份与校验：{}（{}/{}）": "Backing up and verifying: {} ({}/{})",
    "已有实例正在使用此数据目录。": "Another instance is using this data directory.",
    "请先关闭正在运行的旧版本，再迁移数据。": "Close the running version before migrating data.",
    "数据迁移失败，原始数据已保留。\n{}": "Data migration failed. Original data was preserved.\n{}",
    "软件启动时出错，窗口无法打开。\n错误日志：{}\n数据备份：{}": "The application could not open its window.\nError log: {}\nData backups: {}",
})

_inject_tag_labels()

ZH2EN.update({
    "伴随分析文件": "Analysis companions",
    "数据管理": "Data management",
    "数据管理…": "Data management…",
    "工程": "Project",
    "分析伴随文件": "Analysis companion files",
    "本机数据": "Local data",
    "新建工程…": "New project…",
    "打开工程…": "Open project…",
    "保存工程": "Save project",
    "另存为工程…": "Save project as…",
    "打开默认工程": "Open default project",
    "导入工程包…": "Import project package…",
    "导出工程包…": "Export project package…",
    "导出引用包…": "Export references…",
    "收集素材并导出…": "Collect media and export…",
    "切换或导入工程后将重启应用；首次载入的显示器保持未绑定，请检查输出设置。": "The app restarts after switching or importing a project. New monitor bindings remain unset; check output settings.",
    "素材": "Media",
    "状态": "Status",
    "原因": "Reason",
    "写入或重试当前工程伴随文件": "Write or retry project companions",
    "载入当前工程伴随分析": "Load project companion analyses",
    "刷新状态": "Refresh status",
    "打开日志文件夹": "Open log folder",
    "打开迁移备份文件夹": "Open migration backup folder",
    "恢复上一次数据切换…": "Restore previous data generation…",
    "操作已取消，当前工程保持可用。": "Operation cancelled. The current project remains available.",
    "当前工程：{}\n位置：{}": "Current project: {}\nLocation: {}",
    "已同步": "Synced",
    "本机已保存，等待写入": "Saved locally; waiting to write",
    "修订冲突": "Revision conflict",
    "工程已保存。": "Project saved.",
    "保存当前工程并重启以载入所选工程？": "Save the current project and restart to load the selected project?",
    "以下 {} 项依赖缺失，继续将保留缺失标记：\n{}": "The following {} dependencies are missing. Continue with explicit missing markers?\n{}",
    "缺失依赖": "Missing dependencies",
    "已导出：{}\n素材：{}，缺失依赖：{}，缺少指纹的曲目：{}": "Exported: {}\nMedia: {}; missing dependencies: {}; songs without fingerprints: {}",
    "选择工程收集目录": "Select a folder for the imported project",
    "重定位素材根目录：{}（取消则尝试原路径）": "Relocate media root: {} (cancel to try original paths)",
    "导入未激活，暂存目录：{}": "Import not activated. Staging folder: {}",
    "处理 {} 项：已同步 {}，已复用 {}，待写入 {}，冲突 {}，失败 {}，已取消 {}，未分析 {}，无伴随 {}。": "Processed {} items: synced {}, reused {}, pending {}, conflicts {}, failed {}, cancelled {}, unanalysed {}, missing companions {}.",
    "错误详情（前 {} 项）：\n{}": "Error details (first {} items):\n{}",
    "最终保存失败，请保留数据目录并查看日志：\n{}": "Final save failed. Keep the data directory and check the logs:\n{}",
    "正在处理：{}（{}/{}）": "Processing: {} ({}/{})",
    "正在提交工程…": "Committing project…",
    "请先停止演出，再管理工程和分析数据。": "Stop the show before managing projects or analyses.",
    "后台任务尚未结束，请等待导入和扫描完成。": "Wait for background imports and scans to finish.",
    "请先关闭 Easy Reality Library，再管理数据。": "Close Easy Reality Library before managing data.",
    "解决所选修订冲突…": "Resolve selected revision conflict…",
    "请选择要采用的修订，原修订保留在本机历史中：\n{}": "Choose a revision. Previous revisions remain in local history:\n{}",
    "采用本机修订": "Use local revision",
    "采用伴随修订": "Use companion revision",
    "正在载入音乐伴随分析…": "Loading music companion analyses…",
    "工程不可用": "Project unavailable",
    "当前工程文件无法读取。请连接原存储设备、定位工程，或明确选择默认工程。": "The current project cannot be read. Connect its storage device, locate the project, or explicitly open the default project.",
    "定位工程…": "Locate project…",
    "{} 个伴随文件未能复用，素材已保留，可在数据管理中重试。\n{}": "{} companion files could not be reused. Media was kept; retry in Data Management.\n{}",
})

# ★ 2026-10-19：工具提示（含换行/长句）统一在这里补，避免插错到别的字典。
ZH2EN["实时预览"] = "Live preview"
ZH2EN["正在校验伴随文件 {}/{}：{}（{}%）"] = "Verifying companion media {}/{}: {} ({}%)"
ZH2EN["正在导入 {}/{}：{}"] = "Importing {}/{}: {}"
ZH2EN["导入 {}/{}（%p%）"] = "Imported {}/{} (%p%)"
ZH2EN["跳过校验"] = "Skip verification"
ZH2EN["已跳过校验"] = "Verification skipped"
ZH2EN["仅跳过本次导入的视频内容校验，直接使用已有伴随分析。请确认素材与伴随文件对应；稍后可在数据管理中重新校验。"] = "Skip video content verification for this import and use existing companion analyses. Check that media and companion files match; verify later in Data Management."
ZH2EN["已跳过内容校验，正在读取已有伴随分析…"] = "Content verification skipped; loading existing companion analyses…"
ZH2EN["已跳过内容校验，正在导入 {}/{}：{}"] = "Content verification skipped; importing {}/{}: {}"
ZH2EN["；{} 个素材未校验，可在数据管理中重新校验"] = "; {} media files unverified; verify later in Data Management"
ZH2EN["未校验（应急导入）"] = "Unverified (emergency import)"
ZH2EN["缩略图 {}/{}（%p%）"] = "Thumbnails {}/{} (%p%)"
ZH2EN["缩略图 %p%"] = "Thumbnails %p%"
ZH2EN["编码扫描 %v/%m"] = "Codec scan %v/%m"
ZH2EN["标记演出段落"] = "Mark show section"
ZH2EN["取消演出标记"] = "Remove show mark"
ZH2EN["标记当前或下一个 Build Up 演出段落并保存到曲库。"] = "Mark the current or next Build Up and save it to the library."
ZH2EN["取消当前或下一个演出标记并保存到曲库。"] = "Remove the current or next show mark and save the change to the library."
ZH2EN["编码扫描 %v/%m（演出中，扫描暂停）"] = "Codec scan %v/%m (paused for show)"
ZH2EN["缩略图 {}/{}（演出中，扫描暂停）"] = "Thumbnails {}/{} (paused for show)"
ZH2EN["静音播放所选素材，移开鼠标后停止"] = "Play the selected clip silently; move the pointer away to stop"
ZH2EN["预览缓存已清理"] = "Preview cache cleared"

ZH2EN.update({
    "选择素材存储目录": "Choose Media Storage Folder",
    "素材库里的 {} 个素材文件全部找不到。\n\n请连接原素材盘或恢复文件原路径。\n修改素材存储目录仅影响后续导入，不会自动搬移已有素材。\n需要更换路径时，可在数据管理中导入并重定位工程包。": "All {} media files in the library are missing.\n\nReconnect the original media drive or restore the original paths.\nChanging media storage only affects future imports; it does not move existing media.\nTo relocate media, import and relink a project package in Data Management.",
    "⚠ 有 {} 个素材文件缺失（红框「文件丢失」），请连接原素材盘或检查文件原路径。": "⚠ {} media files are missing (marked in red). Reconnect the original media drive or check their original paths.",
    "复制或移动导入的素材及代理文件将存放在这里。请选择程序目录之外的位置，升级软件时保留该目录。": "Copied or moved imports and proxy files will be stored here. Choose a folder outside the application directory and keep it when upgrading.",
    "浏览…": "Browse…",
    "保存并继续": "Save and Continue",
    "已有 {} 个素材或代理文件引用。修改存储目录不会搬动这些文件；若它们位于旧程序目录，删除旧版本前请在数据管理中收集素材并导出完整工程包，再导入到独立目录并确认可用。": "There are {} existing media or proxy references. Changing storage does not move these files. If they are in an old application folder, collect and export a complete project package in Data Management before deleting that version, then import it into a separate folder and verify it works.",
    "正在检查并保存素材存储目录…": "Checking and saving the media storage folder…",
    "操作已取消，素材存储设置保持不变。": "Cancelled. Media storage settings are unchanged.",
    "请选择程序目录之外的素材目录，避免删除旧版本时误删素材。": "Choose a media folder outside the application directory so deleting an old version cannot remove your media.",
    "请输入素材目录的绝对路径，或点击浏览选择目录。": "Enter an absolute media folder path or click Browse to choose a folder.",
    "无法使用素材目录：{}\n原因：{}": "Cannot use media folder: {}\nReason: {}",
    "素材存储目录已设置：\n{}\n\n后续复制、移动导入和代理文件将保存到这里，已有素材仍使用原路径。": "Media storage folder set:\n{}\n\nFuture copied or moved imports and proxy files will be saved here. Existing media keeps its original paths.",
})

ZH2EN["混合模式：决定这一层怎么和下面的层叠在一起。正常=直接盖住；相加=提亮；相减=抠掉黑底；正片叠底=压暗，适合光效/花纹"] = (
    "Blend mode: how this layer stacks on the ones below. "
    "Normal = cover; Add = brighten; Subtract = knock out black; Multiply = darken.")
ZH2EN["勾选：按画面比例缩放，不够的地方留黑边（不拉伸、不变形）；不勾选：拉伸铺满输出尺寸（填满，但比例不对时会变形）。"] = (
    "On: keep aspect ratio and letterbox (no stretching). Off: stretch to fill the output.")
ZH2EN["　·　当前 {} 块屏使用独立画面参数"] = "  ·  {} screen(s) currently use custom image parameters"
ZH2EN["继续导入将跳过重复检测，本机已有的同名或相同曲目不会被自动过滤。\n若需要排查重复检测异常，可在「⋯ 更多 → 导出全部日志…」中查看详细错误。"] = (
    "Continuing will import without deduplication; existing tracks with the same name or content will not be skipped.\n"
    "For troubleshooting details, use \"⋯ More → Export All Logs…\".")
ZH2EN["只作用于前景层（背景层不参与）。只在 Drop 段触发；曲目没有能量段落表时不会触发。一对素材跟着段落换：进入新的 Drop 段才换下一对，段内一直 A↔B 交替。"] = (
    "Applies to foreground layers only during drop sections (requires an energy section map). "
    "Alternates A↔B within each drop and picks a new pair on the next drop.")
ZH2EN["拖动调整各屏幕的输出位置，点击「应用」生效；取消则放弃本次修改。\n右键点击屏幕可开关「参与输出」；画布尺寸小于布局时会给出提示。"] = (
    "Drag screens to arrange their output layout and click Apply to commit, or Cancel to discard.\n"
    "Right-click a screen to toggle Output; a warning appears if the canvas is smaller than the layout.")

from dj_i18n import TRANSLATIONS as _DJ
from mapping_i18n import TRANSLATIONS as _MAPPING
from filter_i18n import TRANSLATIONS as _FILTER
ZH2EN.update(_DJ)
ZH2EN.update(_MAPPING)
ZH2EN.update(_FILTER)
from release_i18n import TRANSLATIONS as _RELEASE
ZH2EN.update(_RELEASE)

ZH2EN.update({
    "连接教程": "Connection Guide",
    "查看当前 DJ 软件的连接步骤": "View connection steps for the current DJ software",
    "DJ 软件连接教程": "DJ Software Connection Guide",
    "仅用于 DJ 软件实时数据；按步骤操作，截图里的红框就是要点": "For live DJ data only. Follow the steps; red boxes in the screenshots highlight the key controls.",
    "上一步": "Previous",
    "下一步": "Next",
    "步骤": "Steps",
    "步骤 {} / {}": "Step {} / {}",
    "切换查看 VirtualDJ / djay Pro 教程": "Switch between the VirtualDJ and djay Pro guides",
    "截图缺失：{}": "Screenshot missing: {}",
    "VirtualDJ 连接教程": "VirtualDJ Connection Guide",
    "djay Pro 连接教程": "djay Pro Connection Guide",
    "1. 安装 Network Control（HTTP）": "1. Install Network Control (HTTP)",
    "2. 仪表盘 / 接收验证": "2. Dashboard / Receive Check",
    "1. djay Pro 6 开启 OSC": "1. Enable OSC in djay Pro 6",
    "2. 仪表盘验证": "2. Dashboard Check",
    "该软件教程待补充": "Tutorial for this software is not available yet",
})

ZH2EN.update({
    "音频源": "Audio source",
    "DJ 数据源": "DJ source",
    "本机声卡 / 网络流 / 局域网接收": "Local sound card / network stream / LAN receiver",
    "从另一台电脑的 Easy Reality Send 接收音频与 DJ 数据": "Receive audio and DJ data from Easy Reality Send on another PC",
    "展开": "Expand",
    "收起": "Collapse",
    "展开或收起 Easy Reality Send 接收设置": "Expand or collapse Easy Reality Send receiver settings",
    "请在下方 Easy Reality Send 接收设置中切换音频来源。": "Change the audio source in the Easy Reality Send receiver section below.",
    "请在下方 Easy Reality Send 接收设置中切换 DJ 来源。": "Change the DJ source in the Easy Reality Send receiver section below.",
    "勾选一路或两路。未勾选的输入使用其他区域的设置。端口需与发送端一致。": "Select one or both streams. Unchecked inputs use the settings in the other sections. Match the sender’s ports.",
    "Easy Reality Send（SND）": "Easy Reality Send (SND)",
    "Easy Reality Send / UDP": "Easy Reality Send / UDP",
    "音频接收端口": "Audio receive port",
    "DJ 数据接收端口": "DJ data receive port",
    "发送端 IP（可留空）": "Sender IP (optional)",
    "从另一台电脑的 Easy Reality Send 接收音频（默认 UDP 47811）；无需本机声卡。": "Receive audio from Easy Reality Send on another PC over UDP (default 47811); no local sound card needed.",
    "从另一台电脑的 Easy Reality Send 接收音频；填写接收端口与发送端 IP，点「应用」后开始接收。": "Receive audio from Easy Reality Send on another PC. Enter the receive port and sender IP, then click Apply.",
    "从另一台电脑的 Easy Reality Send 接收音频（默认 UDP 47811）；填写端口和 IP 后点「应用」。": "Receive audio from Easy Reality Send on another PC (default UDP 47811). Enter the port and IP, then click Apply.",
    "选择 Easy Reality Send（SND）后填写接收端口和发送端 IP。": "Select Easy Reality Send (SND) to receive DJ data over UDP.",
    "分析与电平": "Analysis & Levels",
    "仅使用左侧音频信号；需要跟随 DJ 软件或 Easy Reality Send 时选择来源。": "Uses the audio source on the left only. Select a source to follow DJ software or Easy Reality Send.",
    "VirtualDJ 直连需要 HTTP 端口与 OSC 发送/接收端口，保持默认即可。": "VirtualDJ direct needs HTTP plus OSC send/receive ports; defaults usually work.",
    "djay Pro 只需一个 OSC 接收端口（默认 10000）。": "djay Pro only needs one OSC receive port (default 10000).",
    "从 Easy Reality Send 接收 DJ 数据；端口需与发送端一致（默认 47812）。": "Receive DJ data from Easy Reality Send; match the sender's port (default 47812).",
    "Easy Reality Send / UDP 接收端口（默认 47812）。": "Easy Reality Send / UDP receive port (default 47812).",
    "OSC 端口": "OSC port",
    "OSC Back 端口": "OSC Back port",
    "HTTP 端口": "HTTP port",
})

ZH2EN.update({
    "{}扫描算法已更新至 {}，有 {} 项使用旧版算法。": "{} scan algorithm updated to {}. Items scanned with an older version: {}.",
    "{}有 {} 项旧扫描结果未记录算法版本，建议空闲时重新扫描。": "{} has {} results with no scan version recorded. Rescan when convenient.",
    "扫描版本提醒": "Scan version notice",
    "已有分析结果仍可使用，本次不会自动重扫。": "Existing results are still usable. No automatic rescan will run.",
    "本地歌曲": "Local songs",
    "LIB 导入歌曲": "Songs imported from LIB",
    "视频素材": "Video clips",
    "{}（算法 {}）：旧版 {}，未记录版本 {}，较新版 {}": "{} (algorithm {}): older {}, unknown {}, newer {}",
    "建议在演出结束后重新扫描旧版或未记录版本的项目。": "After the show, rescan items with older or unknown versions.",
    "从 LIB 导入的歌曲请在 LIB 中重新分析，再导入更新后的曲库。": "Reanalyze imported songs in LIB, then reimport the updated library.",
    "较新版数据请保留，请先确认对应的扫描算法版本。": "Keep newer results and check the associated algorithm version first.",
})

ZH2EN.update({
    "经典闪白": "Classic white flash",
    "能量联动": "Energy sync",
    "节奏脉冲": "Rhythm pulse",
    "能量震荡": "Energy shake",
    "视觉失焦": "Defocus",
    "色彩分离": "RGB split",
    "万花镜": "Kaleidoscope",
    "旋涡扭转": "Vortex",
    "像素崩解": "Pixel breakup",
    "信号撕裂": "Signal tear",
    "多屏裂变": "Screen tiles",
    "参与 Build Up 效果": "Apply Build Up to this layer",
    "Build Up 效果": "Build Up effect",
    "按歌曲的 Build Up 演出标记触发。随机模式每段选一次，所有屏幕同步。": "Triggered by Build Up performance markers. Random selects one effect per section across all screens.",
})

ZH2EN.update({
    "开启「锁定画面」后，本层不随能量脉冲缩放、不随氛围漂移，也不参与 Build Up 效果。素材选择不受影响。": "Locking this layer disables pulse scaling, drift and Build Up effects. Clip selection is unaffected.",
    "本层已开启「锁定画面」，无法参与 Build Up。请先在图层栏关闭锁定，解锁后恢复原来的选择。": "This layer is locked. Turn off Lock Motion in the layer bar to restore its previous Build Up selection.",
    "Build Up 应用图层": "Build Up layers",
    "随机效果": "Random effect",
    "试听音量": "Preview volume",
    "仅调整歌曲试听音量，所有歌曲共用。": "Controls preview audio only. The same volume is used for all songs.",
    "段落演出": "Section effects",
    "作用范围：全局（普通演出台）": "Scope: global (single screen)",
    "跟随来源屏「{}」，请在来源屏设置 Drop 段交替。": "Follows “{}”. Set Drop alternation on that source screen.",
    "「{}」没有自动前景图层，Drop 段交替不会生效。": "“{}” has no automatic foreground layers. Drop alternation has no effect.",
    "主屏「{}」与单屏共用设置，自动前景图层 {} 个。": "Main screen “{}” shares single-screen settings. Automatic foreground layers: {}.",
    "当前屏幕「{}」，自动前景图层 {} 个。": "Current screen “{}”. Automatic foreground layers: {}.",
    "Build Up 演出 · {}拍（点击确定）": "Build Up performance section · {} beats (click to confirm)",
    "转码后，复制或移动入库的文件会被覆盖，仅引用或正在使用的文件会另存代理。转码后文件可能更大，可分批选择或仅打标。": "Converting replaces files copied or moved into the library. Linked files and files in use get separate proxies. Converted files may be larger. You can select batches or just tag the clips.",
    "Build Up 演出": "Build Up performance section",
    "Build Up 演出 · {}拍": "Build Up performance section · {} beats",
    "Build Up 演出：{} · {}拍": "Build Up performance section: {} · {} beats",
    "Build Up 演出：{} 个标记（{} … {}）": "Build Up performance section: {} markers ({} … {})",
    "启用 Build Up 演出（所有屏幕）": "Enable Build Up effects (all screens)",
    "仅在有 Build Up 演出标记时触发。悬停效果名称可预览。": "Only marked Build Up performance sections trigger effects. Hover over an effect to preview it.",
    "选择随机效果": "Choose random effects",
    "选择随机效果（{}/{}）": "Choose random effects ({}/{})",
    "悬停预览。每段随机选一种，所有屏幕同步。": "Hover to preview. One effect is chosen per section for all screens.",
    "经典闪白 · 仅展示静态示意": "Classic white flash · Still preview",
    "{} · 加速预览 · 第 {} / 32 拍": "{} · Fast preview · Beat {} / 32",
    "已选 {} 种 · 下一段生效": "{} selected · Applies from the next section",
    "请至少选择一种效果": "Select at least one effect",
    "跟随「{}」，勾选会同时修改来源屏的图层。": "Follows “{}”. Changes also apply to the source screen.",
    "当前屏幕没有可用图层。": "No layers on this screen.",
    "仅列出当前屏幕的图层。所有效果都只应用于勾选且未锁定的图层。": "Only layers on this screen are listed. Effects apply only to checked, unlocked layers.",
    "应用图层": "Layers",
    "普通": "Manual",
    "完成": "Done",
    "默认只选自动匹配的前景和背景。勾选后立即生效。": "Only automatic foreground and background layers are selected by default. Changes take effect immediately.",
})

ZH2EN.update({
    "扫描失败 {} 个，少量缺帧 {} 个。失败项保留原数据。": "{} failed, {} with minor frame loss. Previous data kept for failed items.",
    "素材扫描结果": "Video scan results",
    "重试失败项": "Retry failed items",
    "无法解码或有效帧不足": "Cannot decode or too few usable frames",
    "缺帧过多，已读取 {} / {} 帧，未更新": "Too many frames missing. Read {} / {} frames. No changes made.",
    "已读取 {} / {} 帧，使用可读部分": "Read {} / {} frames. Usable frames analyzed.",
})


# --- 2026-12-20: fill missing English UI strings (151 entries from i18n_coverage) ---
ZH2EN.update({
    "  |  距下一段 {} 拍": "  |  {} beats to next section",
    "Build Up 演出：未标记": "Build Up performance section: not marked",
    "Build Up 演出：移动鼠标选起点，单击波形确定；Esc 取消": "Build Up performance section: move the mouse to choose the start, click the waveform to confirm; Esc to cancel",
    "Ctrl+滚轮 缩放 · Shift+滚轮 / 普通滚轮 平移 · 拖动可移动播放头（播放从这里开始） · 右键编辑 BPM 分段": "Ctrl+wheel zoom · Shift+wheel / wheel pan · drag to move the playhead (playback starts here) · right-click to edit BPM segments",
    "Spout/NDI 输出 Alpha（透明通道）": "Spout/NDI output alpha (transparency)",
    "logo 等固定素材：不参与自动匹配": "Fixed clips such as logos: excluded from auto-matching",
    "{} 段能量段落（蓝=低 / 黄=中 / 红=高）": "{} energy sections (blue = low / yellow = mid / red = high)",
    "▶ 播放": "▶ Play",
    "▶ 播放中": "▶ Playing",
    "⚠ 输入已削波：请降低声卡输入增益；软件增益无法恢复": "⚠ Input is clipping: lower the sound-card input gain; software gain cannot recover it",
    "✂ 裁切…": "✂ Crop…",
    "✓ 已把「{}」绑到图层「{}」。": "✓ Bound “{}” to layer “{}”.",
    "✓ 已绑定到图层。": "✓ Bound to layer.",
    "「{}」列宽按内容自适应": "“{}” column width fits the content",
    "【固定开启】多路下每块屏都按预乘 Alpha 发送；\nOBS 的 Spout2 源把 Composite mode 选 Premultiplied Alpha。": "[Always on] In multi-route mode, every screen is sent with premultiplied alpha;\nset the Spout2 source in OBS to Composite mode: Premultiplied Alpha.",
    "丢弃本次裁切并恢复打开窗口时的 UV/尺寸": "Discard this crop and restore the UV/size from when the window was opened",
    "仅打标（不转码）": "Tag only (no transcode)",
    "从列表移除，清理解压临时文件（保留 .ercue）": "Remove from the list and clean up the extracted temp files (.ercue is kept)",
    "从播放头竖线所在位置开始播放；播放中再点就是暂停": "Play from the playhead line; click again while playing to pause",
    "以下设置作用于主屏幕（= 全局设置，单屏 / 多屏共用）": "These settings apply to the main screen (global settings, shared by single- and multi-screen)",
    "位置 / mapping": "Position / Mapping",
    "位置 0.00s": "Position 0.00s",
    "使用的图层": "Layers used",
    "停止 VJ 后才能切换": "Stop VJ before switching",
    "八拍（乐句）": "8 beats (phrase)",
    "关闭 = 不弹出输出窗口（默认；开始 VJ 时仍会自动显示，可在这里关掉）\n窗口模式 = 可拖动的独立窗口；显示器 N = 全屏到该显示器（适合双屏演出）": "Off = don't pop up an output window (default; it still shows automatically when VJ starts, and can be turned off here)\nWindow mode = a movable standalone window; Display N = fullscreen on that display (good for dual-screen shows)",
    "关闭（不弹出输出窗口）": "Off (don't pop up an output window)",
    "关闭：普通演出台（原图层/预览/素材库）\n打开：多屏输出工作区 + 同一套图层和素材库": "Off: regular Live workspace (original layers / preview / library)\nOn: multi-screen output workspace + the same layers and library",
    "关闭：画面不随低频能量脉冲缩放（其余效果不受影响）": "Off: the picture no longer pulses with low-end energy (other effects unaffected)",
    "切分屏幕取源屏幕的一块：创建后在右侧「屏幕设置」里填 UV（左/上/右/下），或直接拖动裁切框；图层与分辨率跟随源屏。": "A screen slice takes part of the source screen: after creating it, fill in the UV (left / top / right / bottom) under Screen settings on the right, or drag the crop box directly; layers and resolution follow the source screen.",
    "切分屏幕取源屏的一块：点「裁切…」拖框，或直接改 UV。": "A screen slice takes part of the source screen: click Crop… to drag a box, or edit the UV directly.",
    "切分屏的画面来自源屏，切换节奏请在源屏上调": "A screen slice shows the source screen's picture; adjust the switching rhythm on the source screen",
    "删除选中段": "Delete selected section",
    "削波": "Clipping",
    "削波（原始）": "Clipping (raw)",
    "削波（增益后）": "Clipping (after gain)",
    "勾选后分辨率/性能跟随主屏幕；图层集合仍可单独选择。": "When checked, resolution/performance follow the main screen; layers can still be chosen separately.",
    "勾选后，点「下一素材」时本层不会切换。\n只对手动图层生效；Kv 图层有自己的切换速度设置，不受影响。": "When checked, Next Clip does not switch this layer.\nOnly applies to manual layers; the Kv layer has its own switch rate setting and is unaffected.",
    "包内标题：{}": "Title in package: {}",
    "单路 · 主屏幕：{}（Kv / 演出行为 / 画面效果 = 全局设置，与普通演出台共用；性能与输出设置也是全局的）": "Single route · Main screen: {} (Kv / performance behavior / visual effects = global settings, shared with the regular Live workspace; performance and output settings are also global)",
    "单路 · 当前屏幕：{}（Kv / 演出行为 / 画面效果只作用于这块屏；性能与输出设置是全局的）": "Single route · Current screen: {} (Kv / performance behavior / visual effects apply to this screen only; performance and output settings are global)",
    "单路模式：切分屏幕可直接拖动裁切框或在这里输入 UV；导出 JSON+PNG。": "Single-route mode: drag the crop box directly on a screen slice or enter its UV here; export JSON+PNG.",
    "单路：多屏拼成一张大画布，只发一路；上方布局会影响 mapping/最终输出。": "Single route: multiple screens form one large canvas and are sent as a single route; the layout above affects Mapping / final output.",
    "原始峰值 0% · 补偿后 0%": "Raw peak 0% · after compensation 0%",
    "原始峰值 {:.0f}% · 补偿后 {:.0f}%": "Raw peak {:.0f}% · after compensation {:.0f}%",
    "只有「切分屏幕」需要裁切。先在预览里选中一块切分屏，或新建一块切分屏。": "Only Screen slice needs cropping. First select a screen slice in the preview, or create a new screen slice.",
    "只看收藏夹": "Current collection only",
    "含已扫过的一起重扫（动态三档 / 频闪 / 铺满度 + 角色）": "Include already-scanned clips in the rescan (3 motion tiers / flicker / coverage + role)",
    "启用逐拍交替": "Enable Beat Alternation",
    "吸附": "Snap",
    "回退自动": "Revert to Auto",
    "固定名字。OBS 用 Spout2 Capture 插件时选它。": "Fixed name. Pick this when using the Spout2 Capture plugin in OBS.",
    "在资源管理器里打开并选中该文件": "Show and select this file in Explorer",
    "增益": "Gain",
    "声卡采集后的数字增益：-12 ~ +12 dB。\n只影响软件分析/表头，不改现场 PA；已削波无法恢复。": "Digital gain after sound-card capture: -12 to +12 dB.\nAffects software analysis/meters only, not the live PA; clipped audio cannot be restored.",
    "复制/切分/主屏不单独选图层：复制跟随主屏，切分跟随源屏。": "Mirrored / Screen slice / Main screen do not choose layers separately: Mirrored follows the main screen, Screen slice follows the source screen.",
    "复制屏幕只跟随主屏幕：没有独立图层，内容/分辨率/颜色/性能全部跟主屏，名称可改。": "A mirrored screen only follows the main screen: it has no independent layers; content/resolution/color/performance all follow the main screen, and its name can be edited.",
    "多屏单路输出": "Multi-screen single-route output",
    "多屏多路输出": "Multi-screen multi-route output",
    "多屏输出已开启": "Multi-screen output enabled",
    "多路模式不显示 mapping；每块屏幕按自身分辨率独立输出。": "Multi-route mode does not show Mapping; each screen outputs independently at its own resolution.",
    "多路：每块屏幕独立 NDI/Spout 输出\n单路：多屏拼成一张大画布，只发一路（在「输出画布…」里排布）": "Multi-route: each screen has its own NDI/Spout output\nSingle route: multiple screens form one large canvas sent as a single route (arrange them in Output Canvas…)",
    "多路：每块屏幕独立 NDI/Spout；上方棋盘格是监看工作区，拖动/缩放不改输出。": "Multi-route: each screen has its own NDI/Spout output; the checkerboard above is a monitoring workspace, so dragging/scaling does not change the output.",
    "多锚 {}BPM · 锚{}": "Multi-anchor {} BPM · anchor {}",
    "定位": "Locate",
    "导入前的重复检测没跑起来：{}": "Pre-import duplicate check failed to start: {}",
    "导入完成：新增 {} 个，跳过 {} 个（全部已打标）": "Import finished: {} added, {} skipped (all already tagged)",
    "导入完成：新增 {} 个，跳过 {} 个；还有 {} 个视频未打标，点「扫描素材」处理": "Import finished: {} added, {} skipped; {} video(s) still untagged — click Scan Media to process them",
    "导入码表包": "Import cue sheet package",
    "导出 mapping（JSON + PNG）": "Export Mapping (JSON + PNG)",
    "小节（4 拍）": "Bar (4 beats)",
    "屏幕设置 · 性能（全局）": "Screen settings · Performance (Global)",
    "已切换到普通演出台": "Switched to the regular Live workspace",
    "已移除 {} 张码表；临时解压目录已清理，.ercue 原文件保留。": "Removed {} cue sheet(s); temporary extraction folders cleaned up, original .ercue files kept.",
    "已装表（{} 首编排）。现在没有在播放的曲目，放歌后会自动绑定对应的那首。": "Cue sheet loaded ({} tracks arranged). No track is playing right now; the matching track will bind automatically once you play it.",
    "布局 X": "Layout X",
    "布局 Y": "Layout Y",
    "开关声卡采集后的数字增益补偿；不开启时滑块不可用": "Enable digital gain compensation after sound-card capture; the slider is disabled when off",
    "当前选中的屏幕（点击切换）": "Currently selected screen (click to switch)",
    "恢复默认列宽": "Reset column widths",
    "恢复默认四段模板": "Restore default 4-section template",
    "打开多屏输出：上方棋盘格预览，下方保留演出台图层和素材库": "Open multi-screen output: checkerboard preview above, Live layers and library kept below",
    "打开文件所在位置": "Show in folder",
    "打开歌曲详情失败：{}": "Failed to open song details: {}",
    "打开裁切窗口：在源屏画面上拖框选区域，自动换算 UV 与分辨率（双向同步）": "Open the crop window: drag a box on the source-screen picture to select an area; UV and resolution are converted automatically (two-way sync)",
    "扫描前检测": "Pre-scan check",
    "把所有列宽恢复成默认比例，并重新铺满窗口": "Restore all column widths to the default proportions and refill the window",
    "拖动调整图层上下顺序\n多屏多路：也可以拖到另一个屏幕的图层栈里": "Drag to reorder layers\nMulti-screen multi-route: you can also drag into another screen's layer stack",
    "拖动调整左列宽度（图层头 ↔ 素材格）": "Drag to adjust the left column width (layer header ↔ clip grid)",
    "按 BPM 重新分段": "Re-segment by BPM",
    "收藏夹": "Collection",
    "改动这个值即为手动覆盖（与自动值相同则仍走自动）": "Changing this value creates a manual override (if it matches the auto value, auto still applies)",
    "整合画布": "Combined canvas",
    "文件不存在（可能已被移动或删除）。": "File does not exist (it may have been moved or deleted).",
    "曲目：{} 首": "Tracks: {}",
    "未选中屏幕：设置不可修改（先在预览里点一块屏）": "No screen selected: settings cannot be changed (click a screen in the preview first)",
    "本机曲库为空，已取消清理（避免误删本机指纹）。": "Local library is empty; cleanup cancelled (to avoid deleting local fingerprints by mistake).",
    "标记 Build Up 演出": "Mark Build Up performance section",
    "检查重复失败：{}": "Duplicate check failed: {}",
    "歌曲详情": "Song Details",
    "歌曲详情…": "Song Details…",
    "正在取消重新分段…": "Cancelling re-segmentation…",
    "正在播放的是「{}」，但这张表里没有它的编排 ⇒ 图层暂不接管（画面仍走普通自动调度）。": "“{}” is playing, but this sheet has no arrangement for it ⇒ this layer is not taken over yet (normal auto scheduling continues).",
    "正在检测素材编码（GPU 解码需要）": "Detecting clip codecs (needed for GPU decoding)",
    "正在重新分段…": "Re-segmenting…",
    "段{} {}BPM · 锚{}": "Section {} {} BPM · anchor {}",
    "没有重复：导入库里没有与本机同名同长的曲目。": "No duplicates: the imported library has no tracks with the same name and duration as local tracks.",
    "波形": "Waveform",
    "清理与本机重复的导入曲目…（{} 首）": "Clean up imported tracks that duplicate local tracks… ({} track(s))",
    "清理失败：{}": "Cleanup failed: {}",
    "清理重复导入曲目": "Clean up duplicate imported tracks",
    "源屏幕": "Source screen",
    "点一下后在波形上移动：洋红色 32 拍段落会跟随鼠标并吸附八拍线；\n在波形上单击确定（一次只放一个）；要标多个就再点一次按钮；\n双击已标记的段落可取消该段；点其他位置或 Esc 取消。\n只有带 Build Up 演出标记的段落才会触发所选效果。": "After clicking, move over the waveform: a magenta 32-beat section follows the mouse and snaps to 8-beat lines;\nclick the waveform to confirm (places one at a time); to mark more, click the button again;\ndouble-click a marked section to remove it; click elsewhere or press Esc to cancel.\nOnly sections with a Build Up performance marker trigger the selected effect.",
    "点击波形确定…": "Click the waveform to confirm…",
    "点这里选中这块屏幕": "Click here to select this screen",
    "独立屏幕初始图层为空、不显示任何图层，创建后可单独修改分辨率/颜色/图层。": "An independent screen starts with no layers and shows nothing; after creating it you can set its resolution/color/layers separately.",
    "用上面 BPM 框里的值重算能量段落（前奏/中段/Drop/尾奏）。\n只重算这一首，不重扫曲库；会同时把这个 BPM 记为手动值。\n自动 BPM 差半拍、或半速/倍速判错导致分段碎掉时点它。": "Recalculate the energy sections (Intro / Mid / Drop / Outro) using the value in the BPM box above.\nOnly this track is recalculated (the library is not rescanned); this BPM is also saved as a manual value.\nUse this when auto BPM is half a beat off or half/double-tempo errors break the sections apart.",
    "等同于直接双击这条分隔线": "Same as double-clicking this divider",
    "能量段落 — 让段落切换踩在八拍上": "Energy Sections — make section switches land on the 8-beat grid",
    "自动 BPM：—": "Auto BPM: —",
    "行高": "Row height",
    "裁切": "Crop",
    "裁切…": "Crop…",
    "裁切（拖框选择源屏上的区域）": "Crop (drag a box to select an area on the source screen)",
    "要清理这 {} 首导入副本吗？\n\n{}\n\n这些歌本机已有同名同长的文件，移除导入副本后将只保留本机记录。\n仅从软件的导入记录中移除，不会删除你的音乐文件（操作前会自动备份导入记录）。": "Clean up these {} imported copies?\n\n{}\n\nThese tracks already exist locally with the same name and duration; removing the imported copies leaves only the local records.\nThey are removed from the app's imported records only — your music files are not deleted (imported records are backed up automatically first).",
    "触发方式（常驻/事件）、音频驱动等详细设置": "Advanced settings such as trigger mode (continuous / event) and audio driver",
    "该屏没有可显示的图层（在「⋯ → 使用的图层」里勾选）": "This screen has no layers to show (select them under “⋯ → Layers used”)",
    "该屏还没有图层 —— 点「+ 新建图层」建一个": "This screen has no layers yet — click “+ New Layer” to create one",
    "读取本机曲库失败，已取消清理（避免误删本机指纹）。": "Failed to read the local library; cleanup cancelled (to avoid deleting local fingerprints by mistake).",
    "跟随主屏幕设置": "Follow main screen settings",
    "转码并打标（推荐）": "Transcode & Tag (Recommended)",
    "转码并打标（未选素材）": "Transcode & Tag (no clips selected)",
    "输入偏小：可打开「输入增益」适当补偿": "Input level is low: open “Input Gain” to compensate",
    "输入增益": "Input Gain",
    "输出画布…": "Output Canvas…",
    "输出路由": "Output Routing",
    "边界吸附：": "Snap boundary:",
    "还没有分析段落": "No analyzed sections yet",
    "这台机器暂时用不了 GPU 加速，已自动回退软解：\n{}": "GPU acceleration is unavailable on this machine; fell back to software decoding:\n{}",
    "选择颜色…": "Choose Color…",
    "逐拍交替（仅前景 · 仅 Drop）": "Beat Alternation (Foreground · Drop only)",
    "配置": "Profile",
    "配置管理：新建 / 复制当前 / 重命名 / 删除当前": "Profile management: New / Duplicate Current / Rename / Delete Current",
    "重新分段失败": "Re-segmentation failed",
    "重新分段失败：写盘失败": "Re-segmentation failed: could not write to disk",
    "重新分段失败：算不出段落": "Re-segmentation failed: could not determine sections",
    "静音时停止显示本层（无声音时隐藏）": "Hide this layer while silent (hidden when there is no audio)",
    "（双击标记可取消）": "(double-click a mark to remove it)",
    "（还没有收藏夹）": "(no collections yet)",
    "＋ 在播放头加段": "＋ Add section at playhead",
    "📚 打开素材库": "📚 Open Library",
})

# Video scan issue review
ZH2EN.update({
    "原路径已变化，请重新打开异常素材。": "The file has changed. Reopen Scan Issues.",
    "请选择可用的视频文件。": "Choose an existing video file.",
    "该文件已在素材库中，请选择其他文件。": "This file is already in the library. Choose another file.",
    "异常素材管理": "Review Scan Issues",
    "扫描失败会保留原标签，少量缺帧使用可读部分。按 Ctrl 或 Shift 可多选。": "Failed scans keep previous tags. Small gaps use readable frames. Use Ctrl or Shift to select multiple clips.",
    "异常原因": "Issue",
    "读取帧数": "Frames read",
    "保留": "Keep",
    "忽略提醒": "Mute Alerts",
    "移入回收站": "Move to Recycle Bin",
    "本次不处理，保留文件和现有标签。": "Leave files and tags unchanged for now.",
    "同一文件的相同异常不再弹窗，可在异常素材中恢复。": "Hide recurring alerts for the same file and issue. Restore them in Scan Issues.",
    "仅移除库和图层中的引用，原文件不变。": "Remove library and layer references only. Original files are kept.",
    "仅限素材库目录内的本地视频。无法回收时保留文件。": "Only local videos inside the library folder can be recycled. Files are kept if recycling fails.",
    "少量缺帧，已更新": "Minor gaps, updated",
    "缺帧过多，未更新": "Too many gaps, unchanged",
    "已忽略": "Muted",
    "播放": "Play",
    "重新关联": "Relink",
    "异常素材 {} 个 · 已选 {} 个": "{} scan issues · {} selected",
    "暂无异常素材": "No scan issues",
    "恢复提醒": "Restore Alerts",
    "请在演出、扫描和转码结束后再处理。": "Wait until the show, scan and conversion have finished.",
    "无法播放，请检查文件和默认播放器。": "Cannot play this video. Check the file and default player.",
    "视频文件": "Video files",
    "将 {} 个原视频移入回收站，并从素材库、收藏夹和图层移除？": "Move {} original videos to the Recycle Bin and remove them from the library, favorites and layers?",
    "从素材库、收藏夹和图层移除 {} 个素材？原文件不会删除。": "Remove {} clips from the library, favorites and layers? Original files will be kept.",
    "\n另有 {} 个文件": "\nAnd {} more files",
    "以下文件未处理，已保留原记录。": "These files and their records were kept.",
    "异常素材": "Scan Issues",
    "发现 {} 个异常素材，可到素材库查看。": "{} scan issues found. Review them in the library."
})

ZH2EN.update({
    "选择旧数据目录": "Select previous data folder",
    "首次启动": "First launch",
    "创建空白数据": "Start with empty data",
    "选择要升级的数据": "Select data to upgrade",
    "检测到多个来源，请选择一个。其他数据会原样保留。": "Multiple sources found. Select one. Other sources will remain unchanged.",
    "{} · {} · 曲目 {} · 素材 {}": "{} · {} · Tracks {} · Clips {}",
    "主配置无法读取，是否使用备份？\n{}": "Cannot read the main configuration. Use the backup?\n{}",
    "未检测到可识别的旧数据。请选择其他目录。": "No recognizable previous data found. Choose a different folder.",
    "关闭正在运行的 AutoVJ 后再试。": "Close the running AutoVJ instance and try again.",
    "数据已升级，原始文件已保留。": "Data upgraded. Original files have been preserved.",
    "查看报告": "View report",
    "进入工程": "Open project",
    "旧指纹与当前识别器不兼容。旧记录已保留，请重新扫描曲库以恢复识别。": "Previous fingerprints are incompatible with this recognizer. Old records have been kept. Rescan the music library to restore recognition."
})

ZH2EN.update({
    "演出强度": "Intensity",
    "柔和": "Soft",
    "标准": "Standard",
    "强烈": "Strong",
    "所有屏幕共用。只改变 Build Up 效果强度，不改变拍数和图层选择。": "Applies to all screens. Changes Build Up intensity only. Timing and layer selection stay the same."
})

ZH2EN.update({
    "距下一次 Build Up 演出还有 {} 拍": "{} beats until the next Build Up performance",
    "Build Up 演出中": "Build Up in progress",
    "已标记 Build Up 演出：{} 段": "Build Up performance markers: {}",
    "曲库扫描完成": "Music library scan complete",
    "本次成功扫描 {} 首，其中 {} 首带有 Build Up 演出标记。": "Scanned {} songs successfully, including {} with Build Up performance markers.",
})

ZH2EN.update({
    "该屏还没有图层 —— 点「+ 图层」新建，或点「复用」引用已有图层": "This screen has no layers yet — click “+ Layer” to create one, or “Reuse” to reference existing layers",
    "初始图层": "Initial layers",
    "空图层（不显示任何图层）": "Empty (show no layers)",
    "复用主屏图层（不含码表）": "Reuse main screen layers (without cue sheet)",
    "复用主屏全部图层": "Reuse all main screen layers",
    "复用表示与主屏幕共享同一批图层（同帧同步、零额外解码），创建后仍可单独增删差异层。": "Reuse shares the same layers with the main screen (frame-synced, no extra decoding); after creation you can still add or remove individual layers.",
    "独立屏幕可从空图层开始，或一键复用主屏图层后再单独增删（如去掉码表、叠加副屏专属文字）。": "An independent screen can start with no layers, or reuse the main screen's layers in one click and then adjust them (for example, remove the cue sheet or overlay extra text).",
    "复用": "Reuse",
    "从其他屏幕复用已有图层（共享画面与素材进度，零额外解码）": "Reuse existing layers from another screen (shares visuals and clip progress, no extra decoding)",
    "显示/隐藏（点亮=显示中；多屏复用图层按屏幕独立控制）": "Show/hide (lit = visible; reused layers are controlled per screen)",
    "Solo：只显示本图层（多屏模式下按当前屏幕独立控制）": "Solo: show only this layer (per-screen in multi-screen mode)",
    "已复用到 {} 个屏幕：{}\n共享同一图层实例与显存纹理，修改素材/透明度/混合模式将同步生效。": "Reused on {} screens: {}\nShares the same layer instance and GPU texture; changes to clips, opacity, or blend mode apply everywhere.",
    "复用图层到「{}」": "Reuse layers on “{}”",
    "勾选要在本屏显示的图层（与原屏共享同一图层，切换素材与进度严格同步、零额外解码）：": "Check the layers to show on this screen (shared with the original screen, clips and progress stay in sync, no extra decoding):",
    "同步主屏（不含码表）": "Sync main screen (without cue sheet)",
    "同步主屏全部": "Sync all main screen layers",
    "未挂载": "Not attached",
    "显示到屏幕（图层复用）": "Show on screen (layer reuse)",
    "勾选后本图层将同步显示在该屏幕（共享同一实例、零额外解码）": "When checked, this layer will also show on that screen (shared instance, no extra decoding)",
    "仅从本屏移除": "Remove from this screen only",
    "只把本图层从当前屏幕隐藏移除，其他复用此图层的屏幕不受影响": "Hide/remove this layer from the current screen only; other screens reusing it are unaffected",
    "只显示本层（多屏模式下仅对当前屏幕生效）": "Show only this layer (applies to the current screen only in multi-screen mode)",
    "彻底删除图层（影响 {} 屏）": "Delete layer permanently (affects {} screens)",
    "确认彻底删除共享图层": "Confirm permanent deletion of shared layer",
    "图层「{}」当前被 {} 个屏幕共用（{}）。\n彻底删除后所有屏幕都会失去该图层；如果只想从某一块屏隐藏，请用右键「仅从本屏移除」。\n\n确定要彻底删除吗？": "Layer “{}” is shared by {} screens ({}).\nDeleting it permanently removes it from all screens; to hide it on one screen only, use “Remove from this screen only”.\n\nDelete permanently?",
})


ZH2EN.update({
    "选一个目标屏后，本屏画面叠到它的输出上（本屏仍保留自己的输出）；位置/透明度等可在下方或「输出画布」调整。": "Pick a target screen: this screen is also drawn onto its output while keeping its own output; adjust position/opacity below or in Output Canvas.",
    "切分/复制屏由源屏派生，不单独设置叠加；主屏和独立屏可互相叠加。": "Split/copy screens derive from their source and do not set overlays; main and independent screens can overlay each other.",
    "选「叠加到」把本屏画面盖到目标输出上（本屏仍保留自己的输出）；需开启本屏透明背景。": "Choose “Overlay onto” to draw this screen onto a target output (this screen keeps its own output); enable a transparent background for this screen.",
    "叠加到「%s」（本屏仍保留自己的输出）；尺寸 0 表示用源屏尺寸。": "Overlay onto “%s” (this screen keeps its own output); size 0 uses the source screen size.",
})
