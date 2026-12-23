# -*- coding: utf-8 -*-
"""ERLIB 曲库分析 —— 独立小 exe 的入口。

⚠ 这个文件曾经丢过一次（git 从未跟踪），导致 `tools/build_erlib_exe.py` 直接报
  `script 'erlib_main.pyw' not found`、exe 无法重建。**新增入口脚本必须立刻 git add。**

职责只有一个：把 `src` 放进 sys.path（源码运行时用；打包后由 spec 的 `pathex` 处理），
然后调用 `erlib.app.main()`。真正的界面/业务全在 `src/erlib/app.py`。
"""

import os
import sys

# ★ 2026-11-12（用户反馈「打包后打开是空的」）：限制 OpenBLAS/OpenMP 线程数。
#   本机 32 逻辑核 + 32 GB 内存（commit 上限 47.9 GB），实测默认线程数下
#   numpy 导入会触发 `OpenBLAS error: Memory allocation still failed after 10 retries,
#   giving up.` —— 进程直接卡死/静默退出。这里必须在 import numpy 之前设置。
#   本项目不跑 BLAS 重活（FFT/逐元素为主），4 线程足够且内存开销小得多。
for _k, _v in (("OPENBLAS_NUM_THREADS", "4"), ("OMP_NUM_THREADS", "4"),
               ("MKL_NUM_THREADS", "4"), ("NUMEXPR_NUM_THREADS", "4")):
    os.environ.setdefault(_k, _v)

# 源码运行：项目根/erlib_main.pyw → 项目根/src
if not getattr(sys, "frozen", False):
    _here = os.path.dirname(os.path.abspath(__file__))
    _src = os.path.join(_here, "src")
    if os.path.isdir(_src) and _src not in sys.path:
        sys.path.insert(0, _src)

from erlib.app import main                                        # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
