"""ERLIB macOS `.app` 冒烟测试（CI 和本机都能用）。

    python tools/erlib_mac_smoke.py <ERLIB曲库分析.app> --work <临时目录>

1. 无界面扫描：生成一段合成音频（128 BPM 底鼓 + 噪声），用包内自带的 Python/onnxruntime 走
   「扫描 → 导出」（`ERLIB_PARITY_ARGS ... --scan-only`），检查扫描成功、导出包里有节拍网格和段落。
   这一步证明模型、解码库和分析模块都打进了包里；和 Windows 的数据一致性仍需用真实曲库跑
   `tools/erlib_parity_check.py`。
2. 界面启动：直接运行包内可执行文件，等启动日志出现「进入事件循环」后结束进程。

退出码：0 通过，1 失败。数据全部写在 --work 目录里，不碰用户的 Application Support。
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time


def _synth(path, seconds=96, bpm=128.0, sr=44100):
    import numpy as np
    import soundfile as sf
    rng = np.random.default_rng(0)
    n = int(seconds * sr)
    y = 0.02 * rng.standard_normal(n).astype(np.float32)
    beat = 60.0 / bpm
    k = int(0.12 * sr)
    t = np.arange(k) / sr
    kick = (np.sin(2 * np.pi * (50 + 80 * np.exp(-t * 30)) * t) * np.exp(-t * 18)).astype(np.float32)
    i = 0
    while True:
        s = int(i * beat * sr)
        if s + k >= n:
            break
        y[s:s + k] += 0.8 * kick
        i += 1
    sf.write(path, np.stack([y, y], axis=1), sr, format="FLAC")


def _env(work):
    env = dict(os.environ)
    env["LOCALAPPDATA"] = os.path.join(work, "appdata")
    env["AUTO_VJ_DATA_DIR"] = os.path.join(work, "appdata", "AutoVJ")
    env["ERLIB_BOOT_LOG"] = os.path.join(work, "erlib_boot.log")
    return env


def scan_smoke(exe, work):
    music = os.path.join(work, "music")
    out = os.path.join(work, "scan")
    os.makedirs(music, exist_ok=True)
    _synth(os.path.join(music, "synth_128bpm.flac"))
    env = _env(work)
    env["ERLIB_PARITY_ARGS"] = json.dumps([music, "-", "--out", out, "--scan-only"])
    t0 = time.time()
    r = subprocess.run([exe], env=env, timeout=900)
    rep = os.path.join(out, "report.txt")
    text = open(rep, encoding="utf-8").read() if os.path.exists(rep) else "(没有 report.txt)"
    print(text)
    print("退出码 %d，用时 %.1fs" % (r.returncode, time.time() - t0))
    frozen_ok = "frozen=True" in text or os.environ.get("ERLIB_SMOKE_SOURCE") == "1"   # 1：用源码自测本脚本
    if r.returncode != 0 or '"ok": 1' not in text or not frozen_ok:
        print("★ 无界面扫描失败")
        return False
    con = sqlite3.connect(os.path.join(out, "export.eravjlib"))
    row = con.execute("select grid, sections from songs").fetchone()
    con.close()
    grid = json.loads(row[0] or "{}")
    bpm = float(grid.get("bpm") or 0)
    secs = json.loads(row[1] or "[]")
    print("导出：bpm=%.3f  段落=%d" % (bpm, len(secs)))
    if not secs or abs(bpm - 128.0) > 1.0:
        print("★ 导出内容不对（期望 128 BPM、有网格和段落）")
        return False
    return True


def gui_smoke(exe, work, wait=90):
    env = _env(work)
    env.pop("ERLIB_PARITY_ARGS", None)
    log = env["ERLIB_BOOT_LOG"]
    if os.path.exists(log):
        os.remove(log)
    p = subprocess.Popen([exe], env=env)
    ok = False
    t0 = time.time()
    try:
        while time.time() - t0 < wait:
            if p.poll() is not None:
                break
            if os.path.exists(log) and "进入事件循环" in open(log, encoding="utf-8").read():
                ok = True
                time.sleep(3)                      # 进事件循环后再活几秒，排除立即崩溃
                ok = p.poll() is None
                break
            time.sleep(1)
    finally:
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
    print(open(log, encoding="utf-8").read() if os.path.exists(log) else "(没有启动日志)")
    print("界面启动：%s（%.1fs）" % ("通过" if ok else "失败", time.time() - t0))
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("app")
    ap.add_argument("--work", required=True)
    a = ap.parse_args()
    exe = os.path.join(a.app, "Contents", "MacOS", "ERLIB")
    if not os.path.isfile(exe):
        print("找不到可执行文件：%s" % exe)
        return 1
    os.makedirs(a.work, exist_ok=True)
    ok1 = scan_smoke(exe, os.path.abspath(a.work))
    ok2 = gui_smoke(exe, os.path.abspath(a.work))
    print("\n结果：无界面扫描 %s · 界面启动 %s" % ("通过" if ok1 else "失败", "通过" if ok2 else "失败"))
    return 0 if ok1 and ok2 else 1


if __name__ == "__main__":
    sys.exit(main())
