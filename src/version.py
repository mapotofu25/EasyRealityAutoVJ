# -*- coding: utf-8 -*-
"""软件版本与作者信息（「关于」界面读取这里）。

版本号规则（用户 2026-09-23 定）：**日期 + 当日序号**，每生成一次新文件序号 +1。
    exe 内显示：2026.09.23.07（= 2026-09-23 当天第 7 次生成）
    压缩包名  ：EasyRealityAutoVJ_测试版092307.zip（与上面同一个号）
序号由 `tools/build_version.py` 在打包前递增并写成 `src/_build_ver.py`，
这里读它；**源码直接运行（没打包过）时显示「开发版」**。
想知道现在是第几次：`venv\\Scripts\\python tools\\build_version.py show`
"""

try:
    from _build_ver import BUILD_DATE, BUILD_SEQ, BUILD_VER, ZIP_NAME
except Exception:                      # 源码模式 / 未经打包
    BUILD_DATE, BUILD_SEQ, BUILD_VER, ZIP_NAME = "", 0, "dev", ""

# ★ 2026-11-30：1.4 正式版（大重构合入 + 单屏输出收敛 + 切素材错峰 +
#   倍频只对曲库识别不到的曲目生效 + 原生输出/窗口生命周期修复）。
#   对外显示「1.4 正式版」；内部兼容比较（码表包 min_app_version）用
#   APP_VERSION_NUM（仍是构建日期号）。
# ★ 2026-11-30：1.5 Beta1（1.4 正式版之后的第一版）：新增「网络 WAV 拉流」音源
#   （EngineX-OS 碟机「设置 → 服务 → 直播推流」→ http://<碟机IP>:8080/live.wav，
#   也兼容任意 HTTP WAV / 裸 PCM 流），现场可以用无线网把碟机声音直接喂给 AutoVJ，
#   省掉一条音频线；其余沿用 1.4 的行为。
# ★ 2026-12-01：1.5 正式版 —— 1.4 之后的正式版本：新增网络 WAV 拉流音源，并收尾
#   码表逐层绑定、切分屏输出/Spout、HUD 倒数、扫描与悬停预览性能等修复。
# ★ 2026-12-06：1.5 fix3 —— 同步 ERLIB 段落类型模型/自动层频闪规则，
#   修正 mid/low drop、breakdown 能量上限、intro/outro/build 禁闪等。
# ★ 2026-12-06：1.5 fix —— 右下角状态栏段落显示优先读取曲库段表
#   （与 ERLIB/引擎同一份 type/name），无段表/位置时回退实时音源估计。
# ★ 2026-12-07：1.5 fix2 —— 修正 144 BPM 曲目被 8 分音符踢腿误判成 288 BPM；
#   扫描完成/演出中扫描后立即可见波形，不再需要重启。
# ★ 2026-12-23：1.6 fix —— 显卡能解的视频全部交给显卡解码，双色调调色和减去混合
#   也在显卡上合成；转码规则改为只列显卡解不了的素材。
# ★ 2027-01-02：1.6 fix2 —— NDI 改为独立发送子进程并优化多屏/Spout/GPU 稳定性与
#   曲库外识别防误认；多屏多路新增输出画布与屏间叠加（C 叠到 A，B 切分屏不受影响）；
#   新增多屏图层复用与分屏独立显隐/Solo；DJ 数据源新增 ProDJ Link（CDJ / XDJ）。
# ★ 2027-01-03：1.7 —— 多路叠加屏保留独立输出、主屏/独立屏/切分屏可互相叠加与链式、
#   切分屏可接收叠加、叠加旋转保持比例、逐屏速度跟随/径向频谱、重置叠加与尺寸跟随、
#   右侧设置排布统一、W/H 显示源屏尺寸、新屏幕继承输出开关等。
APP_OFFICIAL = True
APP_CHANNEL = ""
APP_VERSION = "1.7"
APP_VERSION_NUM = BUILD_VER or "dev"     # 仅供版本比较/日志，不直接展示
APP_BUILD = BUILD_DATE or ""
APP_SEQ = BUILD_SEQ
APP_ZIP_NAME = ZIP_NAME

TAGLINE = ("把音乐变成画面的实时 VJ 引擎。",
           "A real-time VJ engine that turns music into visuals.")

INTRO = ("它听正在放的歌，认出是哪一首，再按提前做好的码表，以及曲库里预分析的节拍和"
         "能量段落，决定“现在该是什么画面”。素材切换、跟拍、跟情绪都由它自己完成——"
         "DJ 只管放歌，你不用整场盯着电脑点下一首。",
         "It listens to the track that is playing, recognizes it, and uses your cue sheet "
         "together with the pre-analyzed beat grid and energy sections to decide what should "
         "be on screen. Clip changes, beat sync and mood are handled for you — the DJ just "
         "plays, and you are not glued to the laptop cueing the next clip.")

# 「关于」里的 5 条能力：(中文标题, 英文标题, 中文说明, 英文说明)
ABOUT_FEATURES = [
    ("跟着歌走", "Follows the track",
     "用音频指纹认出正在播放的曲目，读出 BPM、八拍网格和能量段落。进 Drop 的那一帧就换"
     "素材池，不用等能量慢慢爬，也不用你手动卡点；歌中途变速也跟得住。",
     "Identifies the playing track by audio fingerprint and reads its BPM, 8-beat grid and "
     "energy sections. The clip pool switches on the exact frame you enter the drop — no "
     "waiting for measured energy, no manual cueing — and tempo changes are followed."),
    ("自动选素材", "Picks clips for you",
     "素材先按动态强弱、前景/背景、铺满度打好标。现场按当前能量和角色自动挑：高动态留给 "
     "Drop，背景素材铺底，前景元素叠在上面，不用提前给每首歌排片。",
     "Clips are tagged by motion level, foreground/background role and coverage. At show time "
     "the right pool is chosen from the current energy and role: high-motion for drops, "
     "backgrounds as a base, foreground elements on top — no per-track programming needed."),
    ("稳定输出", "Solid output",
     "画面作为 NDI 源或 Spout 源直出，OBS、Resolume 里直接选，不用采集卡。DXV 素材走 GPU "
     "解码，4K 也不靠 CPU 硬扛；带透明通道的素材保留 Alpha，多屏输出各走各的分辨率。",
     "Publishes the picture as an NDI or Spout source — pick it directly in OBS or Resolume, "
     "no capture card. DXV clips are decoded on the GPU, so 4K does not hammer the CPU; alpha "
     "is preserved, and each screen in multi-screen mode keeps its own resolution."),
    ("现场可控", "Stay in control",
     "自动之外，KV 主视觉、调色、多屏、黑场/冻结/下一素材、手动接管都在。想自己来的时候"
     "随时接手，松手再交回自动。",
     "Beyond automation: KV main visual, color grading, multi-screen, blackout/freeze/next "
     "clip and manual takeover are all there. Step in whenever you want, hand it back to "
     "auto when you are done."),
    ("素材准备", "Prep tools",
     "导入、扫描打标、实时悬停预览、码表、曲库 BPM 与段落分析都在一个软件里。哪些素材参与"
     "自动匹配、哪些只当 logo 固定不动，也能单独设。",
     "Import, scanning/tagging, live hover previews, cue sheets, library BPM and "
     "section analysis — all in one app. You can also choose which clips join auto matching "
     "and which stay as fixed logos."),
]

# 作者与反馈渠道
AUTHOR = "麻婆豆腐"
CONTACT = "QQ 1793170435"
# 项目主页（「关于」界面显示为可点击链接）
PROJECT_URL = "https://github.com/mapotofu25/EasyRealityAutoVJ"
# 测试群（关于界面显示，链接可点击直接拉起 QQ 加群）
GROUP_NAME = "ERAVJ测试"
GROUP_NO = "543643838"
GROUP_URL = "https://qm.qq.com/q/o5m9jjmkIC"

# 用到的开源项目（「关于」界面展示，链接可点击直接打开浏览器）
#   (名称, 用途中文, 用途英文, 项目地址, 许可)
# 链接取自各包安装元数据里的官方 Homepage/Repository 字段，不用手猜。
PROJECTS = [
    ("PySide6 (Qt for Python)", "界面框架", "GUI framework",
     "https://github.com/qtproject/pyside-pyside-setup", "LGPL v3"),
    ("OpenCV (opencv-python)", "视频解码、图像处理", "video decoding, image processing",
     "https://github.com/opencv/opencv-python", "Apache 2.0"),
    ("NumPy", "数值计算、频谱分析", "numerical & spectral math",
     "https://github.com/numpy/numpy", "BSD 3-Clause"),
    ("PyAV (FFmpeg)", "带 alpha 通道的视频解码", "alpha-channel video decoding",
     "https://github.com/PyAV-Org/PyAV", "BSD 3-Clause / LGPL"),
    ("FFmpeg", "PyAV 内置的底层多媒体库", "underlying media library for PyAV",
     "https://github.com/FFmpeg/FFmpeg", "LGPL / GPL"),
    ("SoundCard", "系统回环、麦克风采集", "system loopback & mic capture",
     "https://github.com/bastibe/SoundCard", "BSD 3-Clause"),
    ("sounddevice (PortAudio)", "详情页试听播放", "preview playback in the detail page",
     "https://github.com/spatialaudio/python-sounddevice", "MIT"),
    ("PySoundFile (libsndfile)", "音频读写", "audio file I/O",
     "https://github.com/bastibe/python-soundfile", "BSD 3-Clause / LGPL"),
    ("onnxruntime", "Beat This! 小节检测的推理后端",
     "inference backend for Beat This! downbeat detection",
     "https://github.com/microsoft/onnxruntime", "MIT"),
    ("mutagen", "音乐元数据（歌名 / 曲风）", "music metadata (title / genre)",
     "https://github.com/quodlibet/mutagen", "GPL v2+"),
    ("cyndilib", "NDI 输出", "NDI output",
     "https://github.com/cyndilib/cyndilib", "Apache 2.0"),
    ("SpoutGL (Spout SDK)", "Spout 输出（发给 OBS / Resolume）",
     "Spout output (to OBS / Resolume)",
     "https://github.com/jlai/Python-SpoutGL", "BSD 3-Clause"),
    ("GLFW", "GPU 解码用的离屏 OpenGL 上下文",
     "offscreen OpenGL context for GPU decoding",
     "https://github.com/glfw/glfw", "MIT (zlib/libpng)"),
    ("Pillow", "缩略图处理", "thumbnail processing",
     "https://github.com/python-pillow/Pillow", "MIT-CMU"),
    ("cffi", "底层库绑定（SoundCard 依赖）", "C bindings (SoundCard dependency)",
     "https://github.com/python-cffi/cffi", "MIT"),
    ("PyInstaller", "打包为可执行程序", "packaging into an executable",
     "https://github.com/pyinstaller/pyinstaller", "GPL v2+ (packaging exception)"),
    ("NDI® SDK (Vizrt)", "NDI 收发运行库（非 GitHub，官方站点）",
     "NDI runtime (not on GitHub — official site)",
     "https://ndi.video/for-developers/ndi-sdk/", "NDI SDK License"),
]

# AI 模型（随软件分发，放在 assets/models）
MODELS = [
    ("Beat This! (CPJKU)", "小节头（downbeat）判定：给没有 VDJ 数据的曲目补小节相位",
     "downbeat detection for tracks without VDJ data",
     "https://github.com/CPJKU/beat_this", "MIT"),
]

# 贡献者（「关于」界面单独一节显示；与 CREDITS 的第三方来源区分开）
#   (名字, 中文贡献说明, 英文贡献说明, 主页/账号地址)
CONTRIBUTORS = [
    ("SAGUMEDREAM（稀神灵梦）",
     "1.4 主程序大重构：原生输出与窗口生命周期、自动素材池、数据管理新架构、BPM 倍频修正",
     "1.4 main-app refactor: native output & window lifecycle, automatic clip pool, "
     "data-management architecture, BPM octave correction",
     "https://github.com/SAGUMEDREAM"),
]

# 来源与致谢：代码或思路的来源项目（MIT 署名要求，须保留）
CREDITS = [
    ("VJVision (ichiryu)", "音乐电池 ChargeBar 决策状态机、音频指纹峰值检测"
     "（本项目 charge_engine.py / fp.py 的来源）",
     "Music Battery (ChargeBar) decision engine & fingerprint peak detection "
     "(origin of charge_engine.py / fp.py)",
     "https://github.com/ichiryu0021/VJVision", "MIT"),
    ("KVJ / KDJ (kumoSleeping)", "变速与「能不能作准」的思路参考：白化频带相关打分、"
     "互不重叠的多次印证、按倍率档位检索。<b>仅参考思路，未取用任何代码</b>"
     "（对方为 GPL-3.0，本项目独立实现）",
     "design reference only for tempo handling and acceptance: whitened spectral-band "
     "scoring, corroboration across non-overlapping windows, rate-candidate search. "
     "<b>No code taken</b> (upstream is GPL-3.0; implemented independently here)",
     "https://github.com/kumoSleeping/KVJ", "GPL-3.0 (reference only)"),
    ("Genre Police AutoVJ (lbnandy)", "「演出前分析曲库 + 现场识别曲目 + Spout / NDI 输出」"
     "的整体思路参考",
     "overall reference: pre-show library analysis + live track ID + Spout / NDI output",
     "https://github.com/lbnandy/genre-police-autovj", "MIT"),
]

# 兼容旧引用（与 PROJECTS 同源的简表：名称, 许可）
COMPONENTS = [(p[0], p[4]) for p in PROJECTS]

