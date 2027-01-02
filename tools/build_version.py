# -*- coding: utf-8 -*-
"""构建版本号 = 日期 + 当日序号（单一来源，exe 内显示与压缩包命名共用）。

规则（用户 2026-09-23 定）：
    每生成一次新文件，当日序号 +1；当天第 5 次生成 → 05。
    版本号  2026.09.23.05
    压缩包  EasyRealityAutoVJ_<应用版本>_2026.09.23.05.zip

实现：
    - 计数器落盘在项目根的 build_seq.json（{"2026-09-23": 5}），跨天自动从 01 重新开始。
    - 打包前由 build_exe.py 调 `bump()` 递增，并把结果写成 src/_build_ver.py
      （version.py 读它 → 打包进 exe 的就是这个版本号）。
    - 压缩包脚本只调 `read_build_info()` 读同一个号，保证「包」与「exe 内显示」永远一致。

命令行：
    python tools/build_version.py show     # 只看当前（不递增）
    python tools/build_version.py next     # 递增一次并写 _build_ver.py（打包脚本自己会调）
    python tools/build_version.py set 5    # 手动把当日序号设为 5（改错时用）
"""
import json
import os
import re
import runpy
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
SEQ_FILE = os.path.join(ROOT, "build_seq.json")
BUILD_INFO = os.path.join(SRC, "_build_ver.py")

DEV_VER = "dev"          # 源码直接运行（没打包过）时的版本号


# ---------------------------------------------------------------- 基础
def today_key():
    return time.strftime("%Y-%m-%d")


def _load():
    try:
        with open(SEQ_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(d):
    try:
        with open(SEQ_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print("!! 计数器写入失败:", e)


def version_str(date_key, seq):
    y, m, d = date_key.split("-")
    return "%s.%s.%s.%02d" % (y, m, d, seq)


def zip_name(date_key, seq):
    # 直接读取本次构建目录，避免同名模块或其他检出的版本号混入包名。
    version = runpy.run_path(os.path.join(SRC, "version.py"))["APP_VERSION"]
    label = re.sub(r'\s+|[<>:"/\\|?*]', '', version.replace("测试版", "-test"))
    return "EasyRealityAutoVJ_%s_%s.zip" % (label, version_str(date_key, seq))


# ---------------------------------------------------------------- 读写
def read_build_info():
    """读「当前 exe 的版本」= src/_build_ver.py（没有则退回计数器/开发版）。"""
    if os.path.exists(BUILD_INFO):
        ns = {}
        try:
            with open(BUILD_INFO, encoding="utf-8") as f:
                exec(compile(f.read(), BUILD_INFO, "exec"), ns)
            date_key = ns.get("BUILD_DATE") or today_key()
            seq = int(ns.get("BUILD_SEQ") or 0)
            if seq > 0:
                return date_key, seq, ns.get("BUILD_VER") or version_str(date_key, seq)
        except Exception:
            pass
    d = _load()
    date_key = today_key()
    seq = int(d.get(date_key) or 0)
    if seq > 0:
        return date_key, seq, version_str(date_key, seq)
    return date_key, 0, DEV_VER


def bump():
    """当日序号 +1，写 src/_build_ver.py，返回 (date_key, seq, ver)。"""
    d = _load()
    date_key = today_key()
    seq = int(d.get(date_key) or 0) + 1
    d = {date_key: seq}          # 只保留当天，避免文件无限膨胀
    _save(d)
    write_build_info(date_key, seq)
    return date_key, seq, version_str(date_key, seq)


def write_build_info(date_key, seq):
    ver = version_str(date_key, seq)
    with open(BUILD_INFO, "w", encoding="utf-8") as f:
        f.write(
            "# -*- coding: utf-8 -*-\n"
            "# 由 tools/build_version.py 自动生成，请勿手改（每次打包会覆盖）。\n"
            "# 版本号规则：年份.月.日.当日第几次生成（两位数）。\n"
            'BUILD_DATE = "%s"\n'
            "BUILD_SEQ = %d\n"
            'BUILD_VER = "%s"\n'
            'ZIP_NAME = "%s"\n' % (date_key, seq, ver, zip_name(date_key, seq))
        )
    stamp_docs(ver)
    return ver


# ---------------------------------------------------------------- 说明书版本号
# 说明书随压缩包一起发，版本号必须和 exe 内显示的一致。
# 手写必然过期（实际踩过：exe 已经是 2026.09.26.15，说明书还写着「版本 1.0.0 · 2026-09-23」）。
# ⇒ 由打包流程在递增版本号时同步改写头部那一行，只认前 8 行里的「版本 …」「Version …」。
DOC_HEAD = os.path.join(ROOT, "使用说明.txt")
DOC_HEAD_EN = os.path.join(ROOT, "使用说明_EN.txt")


def stamp_docs(ver):
    """把 `ver` 写进说明书的标题、头部版本行与 HTML 角标（正文一律不动）。"""
    import re
    try:
        app_ver = str(runpy.run_path(os.path.join(SRC, "version.py")).get("APP_VERSION") or "")
    except Exception:                                          # noqa: BLE001
        app_ver = ""
    pat = re.compile(r"^(版本|Version)\s+[0-9]")
    for path, tmpl, title in (
            (DOC_HEAD, "版本 %s", "Easy Reality AutoVJ %s 使用说明"),
            (DOC_HEAD_EN, "Version %s", "Easy Reality AutoVJ %s — User Guide")):
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", newline="") as f:
                lines = f.read().splitlines(keepends=True)
        except Exception as e:                                    # noqa: BLE001
            print("!! 说明书读取失败 %s: %s" % (os.path.basename(path), e))
            continue
        hit = False
        if lines and app_ver and lines[0].startswith("Easy Reality AutoVJ "):
            body0 = lines[0].rstrip("\r\n")
            lines[0] = (title % app_ver) + lines[0][len(body0):]
        for i in range(min(8, len(lines))):
            body = lines[i].rstrip("\r\n")
            if pat.match(body.strip()):
                lines[i] = (tmpl % ver) + lines[i][len(body):]
                hit = True
                break
        if not hit:
            continue
        try:
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write("".join(lines))
            print("   说明书版本号 → %s（%s）" % (ver, os.path.basename(path)))
        except Exception as e:                                    # noqa: BLE001
            print("!! 说明书写入失败 %s: %s" % (os.path.basename(path), e))
    # 新版使用说明.html 的版本角标
    if app_ver:
        for fn in os.listdir(ROOT):
            if not fn.lower().endswith(".html"):
                continue
            path = os.path.join(ROOT, fn)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    s = f.read()
                tag = "AutoVJ %s · %s" % (app_ver, "-".join(ver.split(".")[:3]))
                s2, n = re.subn(r'("tag":\s*")AutoVJ[^"]*(")',
                                lambda m: m.group(1) + tag + m.group(2), s)
                if n:
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(s2)
                    print("   说明书 HTML 角标 → %s（%s）" % (tag, fn))
            except Exception as e:                            # noqa: BLE001
                print("!! 说明书 HTML 更新失败 %s: %s" % (fn, e))


def set_seq(n):
    date_key = today_key()
    _save({date_key: int(n)})
    write_build_info(date_key, int(n))
    return date_key, int(n), version_str(date_key, int(n))


if __name__ == "__main__":
    import sys
    arg = (sys.argv[1] if len(sys.argv) > 1 else "show").lower()
    if arg == "next":
        k, s, v = bump()
        print("版本 %s（%s 第 %d 次生成）" % (v, k, s))
    elif arg == "set" and len(sys.argv) > 2:
        k, s, v = set_seq(int(sys.argv[2]))
        print("已设为 %s（%s 第 %d 次）" % (v, k, s))
    elif arg == "stamp":
        k, s, v = read_build_info()
        print("把当前版本 %s 写进说明书…" % v)
        stamp_docs(v)
    else:
        k, s, v = read_build_info()
        print("当前版本 %s（%s%s）" % (v, k, "" if s else " 未打包过"))
        print("压缩包名 %s" % (zip_name(k, s) if s else "——"))
