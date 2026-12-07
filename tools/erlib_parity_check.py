# -*- coding: utf-8 -*-
"""ERLIB 跨平台一致性检查：无界面扫描一个曲库文件夹并导出，再与参考 `.eravjlib` 逐字段比对。

与界面「导入文件夹 → 全选 → 导出」走同一条代码路径（`Scanner.scan_paths` →
`LibWriter` → `transfer.export_subset`），只是不开窗口。用来确认 macOS 版导出的包与
Windows exe 导出的包内容一致。

    python tools/erlib_parity_check.py <曲库目录> <参考包.eravjlib> --out <输出目录>
        [--copy-build-up]   # 把参考包里手动标的 Build Up 写进本次工作库再导出
        [--scan-only]       # 只扫描导出，不比对

按 `file_name` 配对（`song_id` 是对本机绝对路径取 md5，换机器/换目录本来就会变）。
退出码：0 = 全部一致；1 = 有差异；2 = 运行失败。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# 与包内容无关、每次导出必然不同的字段
SKIP_SONG_COLS = {"song_id", "scanned_at", "src_path"}
SKIP_META_KEYS = {"created_at", "updated_at"}


def _isolate(out_dir):
    """数据目录与设置文件全部指向 out_dir，不碰用户真实的 AutoVJ / ERLIB 数据。"""
    data = os.path.join(out_dir, "data")
    os.makedirs(data, exist_ok=True)
    os.environ["AUTO_VJ_DATA_DIR"] = data
    os.environ["LOCALAPPDATA"] = data
    src = os.path.join(ROOT, "src")
    if src not in sys.path:
        sys.path.insert(0, src)


def scan_and_export(music_dir, out_dir, ref=None, copy_build_up=False):
    from erlib.format import LibReader, LibWriter
    from erlib.scanner import Scanner, find_audio
    from erlib.transfer import export_subset

    work = os.path.join(out_dir, "work.eravjlib")
    out = os.path.join(out_dir, "export.eravjlib")
    for p in (work, out):
        for suf in ("", "-wal", "-shm", "-journal"):
            if os.path.exists(p + suf):
                os.remove(p + suf)
    root = os.path.abspath(music_dir)
    paths = find_audio(root)
    if not paths:
        raise SystemExit("没有找到音频文件：%s" % root)
    t0 = time.time()
    w = LibWriter(work, root=root, resume=True, app_ver="erlib")
    sc = Scanner(root=root, on_progress=lambda d, n, p: print(
        "  [%d/%d] %s" % (d, n, os.path.basename(p)), flush=True))
    st = sc.scan_paths(paths, w)
    w.close()
    print("扫描完成 %.1fs  %s" % (time.time() - t0, json.dumps(
        {k: v for k, v in st.items() if not k.startswith("t_")}, ensure_ascii=False)))
    if copy_build_up and ref:
        ref_bu = {}
        with LibReader(ref) as r:
            for s in r.songs():
                if s.get("build_up"):
                    ref_bu[s["file_name"]] = s["build_up"]
        w = LibWriter(work, root=root, resume=True, app_ver="erlib")
        with LibReader(work) as r:
            for s in r.songs():
                if s["file_name"] in ref_bu:
                    w.update_build_up(s["song_id"], ref_bu[s["file_name"]])
        w.close()
        print("已从参考包复制 %d 首的 Build Up 标记" % len(ref_bu))
    with LibReader(work) as r:
        sids = [int(s["song_id"]) for s in r.songs()]
    export_subset(work, out, sids, app_ver="erlib")
    return out


def _rows(path):
    c = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    c.row_factory = sqlite3.Row
    meta = {r["key"]: r["value"] for r in c.execute("SELECT key, value FROM meta")}
    songs = {}
    for r in c.execute("SELECT * FROM songs"):
        d = dict(r)
        sid = d["song_id"]
        d["_fingerprints"] = hashlib.sha256(b"\n".join(
            ("%s,%d" % (h, o)).encode() for h, o in sorted(tuple(x) for x in c.execute(
                "SELECT hash, offset FROM fingerprints WHERE song_id=?", (sid,))))).hexdigest()
        for tbl in ("covers", "waveforms"):
            b = c.execute("SELECT data FROM %s WHERE song_id=?" % tbl, (sid,)).fetchone()
            d["_" + tbl] = hashlib.sha256(bytes(b[0])).hexdigest() if b and b[0] is not None else None
        songs[d["file_name"]] = d
    tables = sorted(r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"))
    c.close()
    return meta, songs, tables


def _norm(v):
    """JSON 文本列按解析后的值比较（键顺序/空白不算差异），其它原样。"""
    if isinstance(v, str) and v[:1] in "[{":
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


# 浮点相对误差上限（float32 量级）。段落类型模型的 `model_conf` 走 numpy/OpenBLAS 的
# float32 矩阵乘，OpenBLAS 按 CPU 选内核、求和顺序不同 ⇒ 末几位不同（同一 exe 换一台
# CPU 不同的 Windows 机器也会这样）。这类差异单独统计；段落边界/类型/档位/名称、
# BPM 网格、指纹、波形、封面等其它字段必须逐值相等。
FLOAT_RTOL = 1e-6


def _walk(a, b, path, out):
    """递归比较 JSON 值：非浮点必须完全相等；浮点记录误差。返回是否结构一致。"""
    if isinstance(a, float) and isinstance(b, float):
        d = abs(a - b)
        out["max_abs"] = max(out["max_abs"], d)
        out["max_rel"] = max(out["max_rel"], d / max(abs(a), abs(b), 1e-300) if d else 0.0)
        if d:
            out["n_float"] += 1
        return d <= FLOAT_RTOL * max(abs(a), abs(b), 1.0)
    if isinstance(a, dict) and isinstance(b, dict):
        if set(a) != set(b):
            out["where"] = "%s 键不同" % path
            return False
        return all(_walk(a[k], b[k], "%s.%s" % (path, k), out) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out["where"] = "%s 长度 %d ≠ %d" % (path, len(a), len(b))
            return False
        return all(_walk(x, y, "%s[%d]" % (path, i), out) for i, (x, y) in enumerate(zip(a, b)))
    if a != b:
        out["where"] = "%s：%r ≠ %r" % (path, a, b)
        return False
    return True


def compare(mine, ref):
    m_meta, m_songs, m_tables = _rows(mine)
    r_meta, r_songs, r_tables = _rows(ref)
    diffs = []
    floats = []          # (歌, 列, 有差的浮点个数, 最大绝对误差, 最大相对误差)
    n_exact = n_cols = 0
    if m_tables != r_tables:
        diffs.append("表集合不同：%s vs %s" % (m_tables, r_tables))
    for k in sorted((set(m_meta) | set(r_meta)) - SKIP_META_KEYS):
        if m_meta.get(k) != r_meta.get(k):
            diffs.append("meta.%s：%r ≠ 参考 %r" % (k, m_meta.get(k), r_meta.get(k)))
    for fn in sorted(set(m_songs) | set(r_songs)):
        a, b = m_songs.get(fn), r_songs.get(fn)
        if a is None or b is None:
            diffs.append("%s：只在%s" % (fn, "参考包" if a is None else "本次导出"))
            continue
        for col in sorted((set(a) | set(b)) - SKIP_SONG_COLS):
            n_cols += 1
            va, vb = _norm(a.get(col)), _norm(b.get(col))
            if va == vb and a.get(col) == b.get(col):
                n_exact += 1
                continue
            st = {"max_abs": 0.0, "max_rel": 0.0, "n_float": 0, "where": ""}
            if _walk(va, vb, col, st):
                if st["n_float"]:
                    floats.append((fn, col, st["n_float"], st["max_abs"], st["max_rel"]))
                else:
                    n_exact += 1         # 仅 JSON 文本排版不同
            else:
                diffs.append("%s · %s" % (fn, st["where"] or "%s：\n    本次 %s\n    参考 %s" % (
                    col, str(a.get(col))[:300], str(b.get(col))[:300])))
    print("比对：%d 首 · %d 个字段/块；逐字节一致 %d" % (len(r_songs), n_cols, n_exact))
    for fn, col, n, ma, mr in floats:
        print("  ≈ %s · %s：%d 个浮点末位不同（最大绝对误差 %.3g，相对 %.3g）" % (fn, col, n, ma, mr))
    for d in diffs:
        print("  ✗ " + d)
    print("结果：%s" % (
        "%d 处结构性差异" % len(diffs) if diffs else
        ("一致（%d 个字段仅浮点末位差异 ≤ %.0e）" % (len(floats), FLOAT_RTOL) if floats else "逐字节一致")))
    return not diffs


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("music_dir")
    ap.add_argument("reference")
    ap.add_argument("--out", required=True, help="工作库/导出包/隔离数据目录的存放位置")
    ap.add_argument("--copy-build-up", action="store_true")
    ap.add_argument("--scan-only", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    # 报告同时写进 <out>/report.txt：打包后的 .app 没有控制台，靠它看结果。
    rep = open(os.path.join(a.out, "report.txt"), "w", encoding="utf-8")

    class _Tee:
        def __init__(self, *streams):
            self.streams = [s for s in streams if s is not None]

        def write(self, x):
            for s in self.streams:
                s.write(x)

        def flush(self):
            for s in self.streams:
                s.flush()

    sys.stdout = _Tee(sys.stdout, rep)
    sys.stderr = _Tee(sys.stderr, rep)
    print("ERLIB 一致性检查  python=%s  frozen=%s  platform=%s" % (
        sys.version.split()[0], getattr(sys, "frozen", False), sys.platform))
    _isolate(os.path.abspath(a.out))
    try:
        import numpy
        import onnxruntime
        import soundfile
        print("numpy %s · onnxruntime %s · libsndfile %s" % (
            numpy.__version__, onnxruntime.__version__, soundfile.__libsndfile_version__))
    except Exception as e:                                        # noqa: BLE001
        print("依赖版本读取失败：%r" % (e,))
    try:
        out = scan_and_export(a.music_dir, a.out, a.reference, a.copy_build_up)
    except Exception as e:                                        # noqa: BLE001
        import traceback
        traceback.print_exc()
        print("运行失败：%s" % e)
        return 2
    print("导出：%s" % out)
    if a.scan_only:
        return 0
    return 0 if compare(out, a.reference) else 1


if __name__ == "__main__":
    sys.exit(main())
