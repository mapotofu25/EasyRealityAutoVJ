# -*- coding: utf-8 -*-
r"""打包 erlib 独立小软件（DJ 端曲库分析器）。

## 体积的关键一招
主程序包里最大的单项是 **`assets/models/chinese_clip`（330 MB）** ——
那是"给素材自动打标签"用的，**erlib 完全不需要**。
erlib 只要两个小模型：
- `discogs`（17 MB）—— 曲风识别
- `beat_this`（10 MB）—— 小节头（`phrase_bt`）

⇒ 光是这一刀就省掉 330 MB。

## 为什么用 spec 文件而不是一串命令行
与发送端同一个理由：`--exclude-module` 只能拦 Python 模块，
**拦不住顺着 Qt 插件自动跟随进来的 DLL 本体**（实测白带过 45 MB）。
要对 `a.binaries` / `a.datas` 动手，只有 spec 能做。

## 用法
    venv\Scripts\python.exe tools/build_erlib_exe.py
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "src")
ENTRY = os.path.join(ROOT, "erlib_main.pyw")
# ★ 2026-10-09（用户要求）：软件显示名统一为「Easy Reality Library」
#   （窗口标题见 src/erlib/app.py 的 APP_TITLE；这里只管**打包产物名**）
OUT_NAME = "EasyRealityLibrary"
# 对外只交付单文件，排查临时目录解压问题时可显式构建目录版。
ONEDIR = os.environ.get("ERLIB_ONEDIR") == "1"

# ★ 2026-10-30「大砍刀」：曲风模型（discogs）已删除 ⇒ 只带节拍模型。
#   `_model_datas()` 对不存在的目录只打警告，但留着会让每次打包都刷一行"不存在"。
_MODELS = ("beat_this", "build_voice")

_HIDDEN = [
    "erlib", "erlib.format", "erlib.scanner", "erlib.app", "erlib.transfer",
    "erlib.cover", "erlib.duplicates", "erlib.theme",
    # ★ 2026-10-27：详情页对话框 —— app.py 里 `_open_detail` 是**函数内延迟 import**
    #   (`from erlib.detail import ErlibDetailDialog`)，静态分析看不到 ⇒ 不显式声明打包后
    #   一点右键「歌曲详情」就 ImportError。
    "erlib.detail", "erlib.auto_build",
    # ★ 2026-10-31：主表新增「封面 / 波形」列（`erlib.wavecol` 是**延迟 import**，
    #   静态分析看不到 ⇒ 不显式声明，打包后两列会静默变空）。
    "erlib.wavecol",
    "appicon",                                     # ★ 应用图标定位（惰性 import）
    "fp", "beatgrid", "phrase_bt", "structure_seg", "timbre_seg",
    # ★★ 2026-10-31：`scanner.scan_one` 里 `import sections` 是**函数内延迟导入**
    #   （算能量段落用）⇒ 静态分析看不到 ⇒ 不显式声明的话，打包后扫描出来的歌
    #   **sections 恒为空**（导入到演出机就没有段落色带/不按段落切素材）。
    "sections",
    "phrase_struct",
    "type_model",
    "type_grammar",
    "scan_core",
    "app_paths",
    # ★ 2026-10-27：波形数据层 + 标记控件（ERALIB 经 pathex=[AutoVJ/src] 复用共享模块）。
    #   detail.py 里 `from waveform_mark import WaveformMarkWidget` 是延迟 import；
    #   scanner/format/imported_lib 里 `import waveform` 也是延迟 import ⇒ 必须显式声明。
    "waveform", "waveform_mark",
    # ★★ 2026-10-31：详情页整份照搬 ERAVJ 后，`erlib.detail` 在**模块顶层**就
    #   `from section_ui import EnergySectionDialog`（能量段落编辑框）。
    #   不显式声明 ⇒ 打包后 import erlib.detail 直接失败 ⇒ 右键「歌曲详情」打不开。
    "section_ui",
    # ★ 2026-10-27 详情页试听（sounddevice 播放，ERALIB 仍然**不引 PyAV**）
    "audio_playback", "sounddevice",
    # ★ 2026-10-31：曲风那四个模块（music_meta/audio_genre/genre_lookup/
    #   genre_keywords/genre_visual_default）已随「大砍刀」删除 ⇒ 从 hiddenimports 移除，
    #   否则每次打包都报 "hidden import not found"（不影响产物，但会掩盖真的缺失）。
    "config", "soundfile", "mutagen", "onnxruntime",
    # ★★ 这些是**函数内延迟 import** 的（`erlib.cover` / `music_meta` 里），
    #    PyInstaller 的静态分析**看不到** ⇒ 不显式声明就会打出一个
    #    "能启动但读不了封面" 的残包（而且不会报错，极难发现）。
    "PIL", "PIL.Image", "PIL.ImageFile", "PIL.JpegImagePlugin",
    "mutagen.flac", "mutagen.id3", "mutagen.mp4", "mutagen.aiff",
    "mutagen.oggvorbis", "mutagen.wave",
]

# 主程序专用的东西一律不要（erlib 既不播放也不渲染）
_EXCLUDES = [
    "engine", "ui_main", "panels", "glctx", "ndi_out", "asio_engine",
    "lan_audio", "lan_audio_recv", "lan_audio_send", "SpoutGL", "dxvnative",
    "postprocess", "colorfx", "match_engine", "charge_engine", "beatgrid_ui",
    # ★★ 体积杀手：这三个只为"读封面"而存在，而 erlib 用的是自带的轻量版
    #   （`erlib/cover.py`：mutagen + PIL）⇒ 砍掉 cv2(97MB) + av/FFmpeg(63MB)
    "cv2", "av", "music_cover", "media_manager",
    "torch", "matplotlib", "scipy", "pandas", "jupyter", "IPython",
    "PIL.ImageQt",
    "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtPdf", "PySide6.QtSvg",
    "PySide6.QtNetwork", "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
    "PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtCharts",
    "PySide6.QtDataVisualization", "PySide6.QtBluetooth", "PySide6.QtNfc",
    "PySide6.QtSerialPort", "PySide6.QtTest", "PySide6.QtSql",
]


def _model_datas():
    """逐文件列出要带的模型（PyInstaller 的 datas 不吃通配符）。"""
    out = []
    base = os.path.join(ROOT, "assets", "models")
    for sub in _MODELS:
        d = os.path.join(base, sub)
        if not os.path.isdir(d):
            print("★ 警告：模型目录不存在 %s" % d)
            continue
        for dirpath, _dn, fns in os.walk(d):
            rel = os.path.relpath(dirpath, base)
            dest = os.path.join("assets", "models", rel)
            for fn in fns:
                if fn.endswith(".bak"):
                    continue
                out.append((os.path.join(dirpath, fn), dest))
    # Shipped 6-class phrase-type model (numpy-only runtime; ~8 KB).
    local = os.path.join(SRC, "models")
    if os.path.isdir(local):
        for dirpath, _dn, fns in os.walk(local):
            rel = os.path.relpath(dirpath, local)
            dest = os.path.join("models", rel)
            for fn in fns:
                if fn.endswith(".bak"):
                    continue
                out.append((os.path.join(dirpath, fn), dest))
    return out


def _make_splash():
    """生成启动画面（onefile 模式启动要解压，没有画面用户会以为"点了没反应"）。"""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:                                            # noqa: BLE001
        return None
    W, H = 420, 190
    im = Image.new("RGB", (W, H), (22, 26, 34))
    d = ImageDraw.Draw(im)

    def _f(sz):
        for n in ("msyh.ttc", "simhei.ttf", "msyhbd.ttc"):
            try:
                return ImageFont.truetype("C:/Windows/Fonts/" + n, sz)
            except Exception:                                    # noqa: BLE001
                pass
        return ImageFont.load_default()

    d.text((26, 32), "Easy Reality Library", font=_f(27), fill=(236, 240, 248))
    d.text((26, 96), "曲库分析", font=_f(18), fill=(120, 190, 230))
    d.text((26, 126), "首次启动需解压，请稍候几秒…", font=_f(13),
           fill=(140, 148, 162))
    p = os.path.join(ROOT, "tools", "_erlib_splash.png")
    im.save(p)
    return p


def _spec_text(datas, splash_png=None, icon_lit="None"):
    ds = ",\n        ".join("(%r, %r)" % (p.replace("\\", "/"),
                                          d.replace("\\", "/"))
                            for p, d in datas)
    hs = ",\n        ".join("'%s'" % h for h in _HIDDEN)
    es = ",\n        ".join("'%s'" % e for e in _EXCLUDES)
    sp = ""
    sp_arg = ""          # ⚠ 留空即可；**别写 "[]"** —— 后面紧跟 a.binaries 会缺逗号报语法错
    if splash_png:
        sp = '''
splash = Splash(
    %r,
    binaries=a.binaries,
    datas=a.datas,
    text_pos=(26, 156),
    text_size=11,
    always_on_top=True,
)
''' % splash_png.replace("\\", "/")
        sp_arg = "splash, splash.binaries,"
    return '''# -*- mode: python ; coding: utf-8 -*-
a = Analysis(
    [%r],
    pathex=[%r],
    binaries=[],
    datas=[
        %s
    ],
    hiddenimports=[
        %s
    ],
    excludes=[
        %s
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)
%s# ★ 单文件：**不调 COLLECT** ⇒ 所有东西打进一个 exe
exe = EXE(
    pyz,
    a.scripts,
    %s
    a.binaries,
    a.datas,
    [],
    name=%r,
    icon=%s,
    version=SPECPATH + "/version.txt",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    # Use the Windows temporary directory even when the launch folder is read-only.
    runtime_tmpdir=None,
)
''' % (ENTRY.replace("\\", "/"), SRC.replace("\\", "/"), ds, hs, es,
       sp, sp_arg, OUT_NAME, icon_lit)


def _to_onedir(spec):
    """把 _spec_text() 生成的 onefile spec 改成 EXE + COLLECT。"""
    i = spec.index("exe = EXE(")
    return spec[:i] + """exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=""" + repr(OUT_NAME) + """,
    icon=""" + repr(os.path.join(ROOT, "assets", "erlib.ico")) + """,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=""" + repr(OUT_NAME) + """,
)
"""


def main():
    from pathlib import Path
    datas = _model_datas()
    for model in ("dj809","dj2106"):
        model_files = sorted((Path(SRC)/"erlib"/model).glob("*.npz"))
        if not model_files:
            raise FileNotFoundError(model)
        datas.extend((str(p), "erlib/"+model) for p in model_files)
    tot = sum(os.path.getsize(p) for p, _d in datas)
    print("模型：%d 个文件 / %.1f MB（只带 %s，**不含 chinese_clip**）"
          % (len(datas), tot / 1e6, "/".join(_MODELS)))
    splash = _make_splash()
    # ⚠⚠ 启动画面**用不了**：PyInstaller 的 `Splash` 依赖 **tkinter**，而这个 venv
    #   没装（实测报 "Your platform does not support the splash screen feature,
    #   since tkinter is not installed"）。为它去装 tkinter 不划算 ——
    #   onefile 的解压发生在 Python 起来**之前**，所以"程序内自己弹个窗"也没用。
    #   ⇒ 改为在**使用说明**里写明"首次启动要等几秒"。
    print("启动画面：跳过（PyInstaller Splash 需要 tkinter，本 venv 没有）"
          if splash else "启动画面：跳过（PIL 不可用）")

    spec = os.path.join(ROOT, "tools", "_erlib.spec")
    # ★ 应用图标（仅图标相关）：exe 文件图标 + 随包资源（供运行时 setWindowIcon）。
    icon = os.path.join(ROOT, "assets", "erlib.ico")
    if os.path.isfile(icon):
        datas = datas + [(icon, "assets")]
        icon_lit = repr(icon.replace("\\", "/"))
        print("图标：%s" % icon)
    else:
        icon_lit = "None"
        print("★ 图标缺失，跳过（%s）" % icon)
    text = _spec_text(datas, None, icon_lit)
    if ONEDIR:
        text = _to_onedir(text)
    with open(spec, "w", encoding="utf-8") as f:
        f.write(text)

    build = os.environ.get("AUTOVJ_BUILD",
                           "build_erlib_onedir" if ONEDIR else "build_erlib")
    dist = os.environ.get("AUTOVJ_DIST",
                          "dist_erlib_onedir" if ONEDIR else "dist_erlib")
    # ⚠ onefile 模式：输出 exe 若已存在，PyInstaller 删旧文件会撞安全删除钩子
    #   （项目里为这个踩过 4 次）⇒ 先把它挪走。
    old_exe = (os.path.join(ROOT, dist, OUT_NAME, OUT_NAME + ".exe")
               if ONEDIR else os.path.join(ROOT, dist, OUT_NAME + ".exe"))
    if os.path.isfile(old_exe):
        try:
            os.replace(old_exe, old_exe + ".old")
            print("已把旧 exe 挪成 %s.old" % os.path.basename(old_exe))
        except Exception as e:                                   # noqa: BLE001
            print("★ 挪旧 exe 失败（%s），可能被占用" % e)
    # ⚠ 给了 .spec 文件就不能再传 `--specpath`（PyInstaller 会报
    #   "makespec options not valid when a .spec file is given"）
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm",
           "--workpath", build, "--distpath", dist, spec]
    print("运行：%s" % " ".join(cmd))
    r = subprocess.run(cmd, cwd=ROOT)
    if r.returncode != 0:
        print("★ 打包失败（exit=%d）" % r.returncode)
        return r.returncode
    if os.path.isfile(old_exe):
        sz = os.path.getsize(old_exe)
        print("\n构建完成（%s）：%s" % ("目录版" if ONEDIR else "单文件", old_exe))
        print("  体积：%.1f MB" % (sz / 1e6))
        if not ONEDIR:
            print("  ! onefile：每次启动会先解压到临时目录，请等待主窗口出现")
    else:
        print("\n★ 产物缺失：%s" % old_exe)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
