# -*- coding: utf-8 -*-
"""核对源码与 Windows ERLIB exe 是否同一份代码（逐函数比较 Python 字节码）。

    python tools/erlib_bytecode_check.py "ERLIB曲库分析_1.5fix2.exe"

需要 Python 3.12（与 exe 内置解释器同版本，字节码才可比）和 PyInstaller（读 exe 里的 PYZ）。
比较的是代码、名字、常量（含文档字符串），不含行号和注释。
ALLOW 里是有意保留的差异，均已注明原因；其余函数必须完全一致。退出码 0 = 通过。
"""
from __future__ import annotations

import hashlib
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# exe 里打包的项目模块（PyInstaller 依赖分析得到的全集）
MODULES = [
    "app_paths", "appicon", "audio_playback", "beatgrid", "config", "erlib", "erlib.app",
    "erlib.cover", "erlib.detail", "erlib.format", "erlib.scanner", "erlib.transfer",
    "erlib.wavecol", "fp", "phrase_bt", "phrase_struct", "scan_core", "section_ui",
    "sections", "structure_seg", "timbre_seg", "type_grammar", "type_model", "waveform",
    "waveform_mark",
]

ALLOW = {
    # AutoVJ 专用的纯增量接口，ERLIB 从不调用；fp.match 在 lock_sid=None 时走 exe 同一路径。
    "fp": {"<module>", "FingerprintDB", "FingerprintDB.match",
           "FingerprintDB.match.<locals>.<lambda>"},
    "sections": {"<module>", "section_allows_flicker", "section_flash_policy",
                 "section_material_tier"},
    # ERLIB 只调用 config.app_base_dir()；打包后两版都落在 %LOCALAPPDATA%\AutoVJ，
    # 其余是 AutoVJ 的设置项（沿用 HEAD，避免本分支的 AutoVJ 读不到新设置）。
    "config": {"<module>", "Config", "Config.__init__", "Config._cancel_pending_flush",
               "Config._flush_from_timer", "Config._migrate", "Config._schedule_flush",
               "Config.flush", "Config.load", "Config.quiesce", "Config.request_save",
               "Config.save", "app_base_dir", "exe_dir"},
    # 波形缓存：HEAD 多了 cache_dir 参数（AutoVJ recognition_bundle 要用）并经 storage_join 取目录；
    # 没有 AutoVJ 的 layout.json 时 storage_join 返回 <数据目录>/waveforms，与 exe 相同。
    "waveform": {"<module>", "_base_dir", "waveform_cache_path", "waveform_load", "waveform_save"},
    # macOS 移植的有意改动：错误提示显示真实日志路径；导出包文件名/相对路径对齐 Windows 写法。
    "erlib.app": {"ErlibWindow._load_existing"},
    # 导入侧（import_into 等）只有 AutoVJ 演出端调用，沿用 HEAD 的事务式导入；
    # ERLIB 用的 export_subset 与 exe 相同，仅加了 _portable_names。
    "erlib.transfer": {"<module>", "_portable_names", "export_subset", "import_into",
                       "_import_prepared", "_import_fingerprints"},
}


def _h(c):
    consts = [x for x in c.co_consts if not hasattr(x, "co_code")]
    return hashlib.md5(c.co_code + repr(c.co_names).encode() + repr(c.co_varnames).encode()
                       + repr(consts).encode()).hexdigest()


def _funcs(co, d=None):
    d = {} if d is None else d
    d.setdefault("<module>", _h(co))
    for c in co.co_consts:
        if hasattr(c, "co_code"):
            d[c.co_qualname] = _h(c)
            _funcs(c, d)
    return d


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__)
        return 2
    if sys.version_info[:2] != (3, 12):
        print("需要 Python 3.12（当前 %s）" % sys.version.split()[0])
        return 2
    from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader
    import tempfile
    car = CArchiveReader(argv[0])
    with tempfile.TemporaryDirectory() as td:
        pyz_path = os.path.join(td, "PYZ.pyz")
        with open(pyz_path, "wb") as f:
            f.write(car.extract("PYZ.pyz"))
        pyz = ZlibArchiveReader(pyz_path)
        bad = 0
        for m in MODULES:
            co = pyz.extract(m)
            co = co[1] if isinstance(co, tuple) else co
            p = os.path.join(ROOT, "src", *m.split("."))
            p = os.path.join(p, "__init__.py") if os.path.isdir(p) else p + ".py"
            with open(p, "rb") as f:
                mine = compile(f.read(), p, "exec")
            e, d = _funcs(co), _funcs(mine)
            diff = sorted(set(e) ^ set(d)) + sorted(k for k in set(e) & set(d) if e[k] != d[k])
            allowed = [x for x in diff if x in ALLOW.get(m, ())]
            diff = [x for x in diff if x not in ALLOW.get(m, ())]
            tag = "DIFF " if diff else ("ALLOW" if allowed else "OK   ")
            print(tag, m, diff or allowed or "")
            bad += bool(diff)
    print("结果：%s" % ("全部一致" if not bad else "%d 个模块不一致" % bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
