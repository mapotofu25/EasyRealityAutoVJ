# -*- coding: utf-8 -*-
"""打测试压缩包（版本号与 exe 内显示严格同步）。

包名 = EasyRealityAutoVJ_测试版 + 月日 + 当日序号，例如 EasyRealityAutoVJ_测试版092307.zip
序号来自 `tools/build_version.py` 写在 `src/_build_ver.py` 里的那一份 ——
也就是**当前 exe 里显示的版本号**，所以「包名 == 软件内版本」，不会对不上。

用法：
    venv\\Scripts\\python tools\\make_zip.py            # 打包当前 dist
    venv\\Scripts\\python tools\\make_zip.py 2026.09.23.07   # 只校验版本是否一致

包内容：
    EasyRealityAutoVJ/            整个 dist 目录（exe + _internal）
    使用说明.html / 使用说明.txt / 使用说明_EN.txt   放在压缩包顶层，方便直接看到
"""
import os
import shutil
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
import build_version          # noqa: E402

DIST = os.path.join(ROOT, os.environ.get("AUTOVJ_DIST", "dist"), "EasyRealityAutoVJ")
MANUALS = ["使用说明.txt", "使用说明_EN.txt"]
# 许可与第三方署名：随二进制一起分发（MIT 要求附许可全文；NOTICE 是第三方署名）
LEGAL = ["LICENSE", "NOTICE.md"]
# 「更新内容.txt / _EN.txt」只放在项目根，**不打进压缩包**（用户 2026-09-23 要求）


def _is_cyndilib_junk(path):
    """cyndilib 里运行时用不上的文件（打包时直接跳过，见 main 里的说明）。"""
    low = os.path.basename(path).lower()
    if "/cyndilib/" not in path.replace("\\", "/").lower():
        return False
    return (low.endswith((".cpp", ".pyx", ".pxd", ".html", ".lib", ".so", ".a"))
            or "directshow" in low or "uwp" in low)


# 更新检查需要 QtNetwork、networkinformation 和 TLS 插件，必须随包保留。
# 为什么要在「写包时跳过」而不是 build_exe 里 --exclude-module：
#   这些 Qt6*.dll 是 **Qt 插件**（qsvgicon / qsvg / qpdf / qtvirtualkeyboard）的
#   **二进制依赖**，PyInstaller 会沿 PE 导入表自动跟随收进 dist；--exclude-module 只拦得住
#   Python 绑定（如 QtSvg.pyd），拦不住 DLL 本体。跳过的每一份都经「临时改名 + 冒烟 +
#   界面渲染」实测确认用不到（tools/_qt_reach.md 有完整证据链）。
_QT_UNUSED_TOP = {
    "qt6quick.dll", "qt6qml.dll", "qt6qmlmodels.dll", "qt6qmlmeta.dll",
    "qt6qmlworkerscript.dll",      # QML/Quick 家族：无绑定、无插件依赖
    "qt6pdf.dll",                  # 仅 imageformats/qpdf.dll 用
    "qt6svg.dll",                  # 仅 qsvgicon / qsvg 插件用
    "qt6virtualkeyboard.dll",      # 仅 qtvirtualkeyboardplugin 用
    # ★ 2026-11-20.23：**不能再跳过 qt6opengl.dll** —— 输出窗口的 GPU 缩放用
    #   `PySide6.QtOpenGLWidgets.QOpenGLWidget`，Qt6OpenGLWidgets.dll 的 PE
    #   延迟加载依赖 Qt6OpenGL.dll。以前剔掉它 ⇒ 用户包里 import 失败 ⇒
    #   QOpenGLWidget=None ⇒ 启动即 TypeError（112010/112022 实测崩）。
}
# 相对 PySide6/plugins/ 的 (插件类型目录, 文件名)
_QT_UNUSED_PLUGINS = {
    ("platforminputcontexts", "qtvirtualkeyboardplugin.dll"),   # ★ 根因：拉进整个 Qml/Quick/OpenGL 家族
    ("imageformats", "qpdf.dll"),
    ("imageformats", "qsvg.dll"),
    ("iconengines", "qsvgicon.dll"),
    # ★ 2026-10-01：TUIO 多点触控设备输入插件（触摸桌/交互墙用），桌面鼠标场景永不加载。
    ("generic", "qtuiotouchplugin.dll"),
}


def _is_qt_unused(path):
    """PySide6 里项目用不到的 Qt 模块/插件（写包时跳过，约 23MB）。"""
    p = path.replace("\\", "/").lower()
    if "/pyside6/" not in p:
        return False
    base = os.path.basename(p)
    if base in _QT_UNUSED_TOP:
        return True
    return (os.path.basename(os.path.dirname(p)), base) in _QT_UNUSED_PLUGINS


def slim_cyndilib():
    """cyndilib 自带 3 平台 NDI 运行库 + 源码文件，只用得上 x64 → 省约 80MB。"""
    internal = os.path.join(DIST, "_internal", "cyndilib")
    removed = 0
    if not os.path.isdir(internal):
        return 0
    for root, dirs, files in os.walk(internal):
        for f in files:
            low = f.lower()
            if (low.endswith((".cpp", ".pyx", ".pxd", ".html", ".lib", ".so", ".a"))
                    or "directshow" in low or "uwp" in low):
                try:
                    os.remove(os.path.join(root, f))
                    removed += 1
                except Exception:
                    pass
    for root, dirs, files in os.walk(internal, topdown=False):
        if not os.listdir(root) and root != internal:
            try:
                os.rmdir(root)
            except Exception:
                pass
    return removed


def main():
    date_key, seq, ver = build_version.read_build_info()
    if seq <= 0:
        print("!! 还没打包过（src/_build_ver.py 里没有版本号），先跑 tools/build_exe.py")
        return 1
    zip_name = build_version.zip_name(date_key, seq)
    # ★ 2026-10-22：发布包默认落到「该软件自己的发行版目录」，
    #   不再堆在源码工程根目录（用户要求：每个软件一个文件夹）。
    _rel = os.environ.get("AUTOVJ_RELEASE_DIR") or os.path.join(ROOT, "发行版")
    if not os.path.isdir(_rel):
        _rel = ROOT
    zip_path = os.path.join(_rel, zip_name)

    if len(sys.argv) > 1 and sys.argv[1] != ver:
        print(f"!! 包内版本 {ver} 与参数 {sys.argv[1]} 不一致，已按 exe 实际版本命名")
    if not os.path.isdir(DIST):
        print("!! 找不到 dist/EasyRealityAutoVJ，先打包 exe")
        return 1
    exe = os.path.join(DIST, "EasyRealityAutoVJ.exe")
    if not os.path.exists(exe):
        print("!! dist 里没有 EasyRealityAutoVJ.exe")
        return 1

    # 提示「exe 是否比源码旧」（漏打包最常见的坑）
    stale = [f for f in os.listdir(os.path.join(ROOT, "src"))
             if f.endswith(".py") and os.path.getmtime(os.path.join(ROOT, "src", f)) > os.path.getmtime(exe)]
    if stale:
        print(f"!! 注意：以下源文件比 exe 新，包内可能不是最新代码 → {stale}")

    print(f"版本 {ver}（{date_key} 第 {seq} 次生成）")
    print(f"包名 {zip_name}")
    # ★ 2026-09-28：cyndilib 的无用文件改由「**写包时跳过**」（见 _is_cyndilib_junk）。
    #   **不再删 dist 里的文件** —— 逐文件删除会被 safe-delete 钩子拦
    #   （SAFE_DELETE_BULK_CONFIRM_REQUIRED），拦下来还会终止整个进程、连累打包失败。
    #   slim_cyndilib() 保留着（手动需要时可以在允许删除的环境里调），主流程不再调它。
    print("cyndilib 无用文件：写包时跳过（dist 里不删）")

    # 2026-12-18：说明/许可只在压缩包顶层放一份；不再复制进 dist 的
    # EasyRealityAutoVJ/ 子目录，避免解压后出现「外面一份、点进去又一份」。
    top_sources = []
    for name in ("使用说明.html", "使用说明.txt", "使用说明_EN.txt", "LICENSE", "NOTICE.md"):
        src = os.path.join(ROOT, name)
        if os.path.isfile(src):
            top_sources.append((src, name))

    n = 0
    skipped = 0
    qt_skipped = 0
    t0 = time.time()
    # compresslevel=6：与之前几版包大小一致（约 470MB）；用 1 会大 15MB 左右
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, dirs, files in os.walk(DIST):
            for f in files:
                p = os.path.join(root, f)
                # ★ 2026-09-28：**打包时直接跳过 cyndilib 的无用文件**（3 平台 NDI 运行库源码、
                #   DirectShow / UWP 那两份 DLL，约 80MB，运行时全用不上）。
                #   为什么不再靠 "先删掉再打包"：slim_cyndilib() 的逐文件删除**会被 safe-delete
                #   钩子拦**（SAFE_DELETE_BULK_CONFIRM_REQUIRED），拦下来还会**终止整条进程**，
                #   连累打包直接失败。改成写包时跳过就完全不碰删除，包大小与原来一致。
                if _is_cyndilib_junk(p):
                    skipped += 1
                    continue
                # ★ 2026-10-01：同样在写包时跳过 PySide6 里用不到的 Qt 模块/插件（约 23MB）。
                if _is_qt_unused(p):
                    qt_skipped += 1
                    continue
                rel = os.path.relpath(p, os.path.dirname(DIST))   # 保留 EasyRealityAutoVJ/ 前缀
                # 旧 dist 可能残留说明/许可：不进子目录，顶层只写一份
                if (root == DIST and f in (
                        "使用说明.html", "使用说明.txt", "使用说明_EN.txt",
                        "LICENSE", "NOTICE.md")):
                    skipped += 1
                    continue
                z.write(p, rel)
                n += 1
        # 离线网页内嵌所有截图；所有说明/许可只在包顶层写一份。
        for src, name in top_sources:
            z.write(src, name)
            n += 1
    print(f"完成：{zip_path}")
    print(f"      {n} 条目 / {os.path.getsize(zip_path) / 1048576:.1f} MB / 用时 {time.time() - t0:.0f}s"
          + (f"（另跳过 cyndilib 无用文件 {skipped} 个）" if skipped else "")
          + (f"（跳过未用 Qt 文件 {qt_skipped} 个）" if qt_skipped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
