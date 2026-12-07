# -*- coding: utf-8 -*-
"""打包 ERLIB 曲库分析的原生 macOS 版（`ERLIB曲库分析.app`）。

与 Windows 版 `tools/build_erlib_exe.py` 共用同一份 hiddenimports / excludes / 模型清单
（直接从那边导入），保证两边打进去的代码和模型一致；区别只在 macOS 的产物形态：
- onedir + `.app` 包（macOS 没有 onefile 解压到临时目录那一步，启动更快）；
- 图标由 `assets/erlib.ico` 转成 `.icns`；
- PyInstaller 自动做 ad-hoc 签名（不需要开发者证书，也不需要 Xcode）；
- 产物架构 = 构建用的 Python 架构。Intel Mac 上构建得到 x86_64 版；Apple Silicon 版请在
  Apple Silicon Mac 上用同一脚本构建（numpy/onnxruntime 的 wheel 是分架构的，做不了 universal2）。

用法（在 Mac 上）：
    ~/.local/bin/uv venv -p 3.12 .venv-mac
    ~/.local/bin/uv pip install -p .venv-mac/bin/python -r requirements-erlib-macos.txt
    .venv-mac/bin/python tools/build_erlib_mac.py
产物：`dist_erlib_mac/ERLIB曲库分析.app` 与同目录的 `ERLIB曲库分析-macOS-<arch>.zip`。
"""
from __future__ import annotations

import os
import platform
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "src")
ENTRY = os.path.join(ROOT, "erlib_main.pyw")
sys.path.insert(0, HERE)
import build_erlib_exe as W                                        # noqa: E402

APP_NAME = "ERLIB曲库分析"
EXE_NAME = "ERLIB"                       # 包内可执行文件用 ASCII 名，Finder 里显示 APP_NAME
BUNDLE_ID = "com.easyreality.erlib"
VERSION = "1.5.2"                        # = Windows「1.5 fix2」（APP_CHANNEL）
MIN_MACOS = "15.0"                       # PySide6 6.11 的 Qt 库实际要求 macOS 15（CI 产物 LC_BUILD_VERSION minos=15.0）


def _make_icns(build_dir):
    """`assets/erlib.ico` → `.icns`（Pillow 可直接写 ICNS）。失败返回 None（用默认图标）。"""
    ico = os.path.join(ROOT, "assets", "erlib.ico")
    if not os.path.isfile(ico):
        return None
    try:
        from PIL import Image
        im = Image.open(ico)
        sizes = sorted(im.info.get("sizes") or [im.size])
        im.size = sizes[-1]                                     # 取 ico 里最大的一张
        im = im.convert("RGBA")
        if im.size[0] < 512:
            im = im.resize((512, 512), Image.LANCZOS)
        out = os.path.join(build_dir, "erlib.icns")
        os.makedirs(build_dir, exist_ok=True)
        im.save(out, format="ICNS")
        return out
    except Exception as e:                                       # noqa: BLE001
        print("★ 图标转换失败（用默认图标）：%r" % (e,))
        return None


def _spec_text(datas, icns):
    ds = ",\n        ".join("(%r, %r)" % (p, d) for p, d in datas)
    hs = ",\n        ".join(repr(h) for h in W._HIDDEN + ["erlib_parity_check", "unicodedata"])
    es = ",\n        ".join(repr(e) for e in W._EXCLUDES)
    plist = {
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSMinimumSystemVersion": MIN_MACOS,
        "LSApplicationCategoryType": "public.app-category.music",
        "NSHighResolutionCapable": True,
        "NSHumanReadableCopyright": "Easy Reality AutoVJ · MIT（mutagen 为 GPL-2.0-or-later，见 NOTICE）",
    }
    return '''# -*- mode: python ; coding: utf-8 -*-
# 由 tools/build_erlib_mac.py 生成，勿手改。
a = Analysis(
    [%r],
    pathex=[%r, %r],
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
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=%r,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=%r)
app = BUNDLE(
    coll,
    name=%r,
    icon=%r,
    bundle_identifier=%r,
    version=%r,
    info_plist=%r,
)
''' % (ENTRY, SRC, HERE, ds, hs, es, EXE_NAME, APP_NAME, APP_NAME + ".app", icns,
       BUNDLE_ID, VERSION, plist)


def _run(cmd, **kw):
    print("运行：%s" % " ".join(cmd))
    return subprocess.run(cmd, **kw)


def main():
    if sys.platform != "darwin":
        print("只能在 macOS 上构建（当前 %s）" % sys.platform)
        return 2
    arch = platform.machine()
    build = os.environ.get("AUTOVJ_BUILD", "build_erlib_mac")
    dist = os.environ.get("AUTOVJ_DIST", "dist_erlib_mac")
    datas = W._model_datas()
    ico = os.path.join(ROOT, "assets", "erlib.ico")
    if os.path.isfile(ico):
        datas.append((ico, "assets"))                           # 运行时 setWindowIcon 用
    print("模型/资源：%d 个文件 / %.1f MB" % (
        len(datas), sum(os.path.getsize(p) for p, _d in datas) / 1e6))
    icns = _make_icns(os.path.join(ROOT, build))
    spec = os.path.join(ROOT, build, "_erlib_mac.spec")
    os.makedirs(os.path.dirname(spec), exist_ok=True)
    with open(spec, "w", encoding="utf-8") as f:
        f.write(_spec_text(datas, icns))
    r = _run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
              "--workpath", build, "--distpath", dist, spec], cwd=ROOT)
    if r.returncode != 0:
        print("★ 打包失败（exit=%d）" % r.returncode)
        return r.returncode
    app = os.path.join(ROOT, dist, APP_NAME + ".app")
    if not os.path.isdir(app):
        print("★ 产物缺失：%s" % app)
        return 1
    v = _run(["codesign", "--verify", "--deep", "--strict", app])
    print("签名校验：%s" % ("通过（ad-hoc）" if v.returncode == 0 else "失败"))
    zip_path = os.path.join(ROOT, dist, "%s-macOS-%s.zip" % (APP_NAME, arch))
    if os.path.exists(zip_path):
        os.remove(zip_path)
    # ditto 保留签名、符号链接和扩展属性（zip 命令会弄坏 .app 里的框架符号链接）
    _run(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", app, zip_path])
    size = sum(os.path.getsize(os.path.join(dp, f))
               for dp, _dn, fns in os.walk(app) for f in fns
               if not os.path.islink(os.path.join(dp, f)))
    print("\n构建完成：%s（%s，%.1f MB）" % (app, arch, size / 1e6))
    print("压缩包：%s（%.1f MB）" % (zip_path, os.path.getsize(zip_path) / 1e6))
    return 0 if v.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
