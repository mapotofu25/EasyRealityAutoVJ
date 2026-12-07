# -*- coding: utf-8 -*-
"""ERLIB 曲库分析 —— 独立小 exe 的入口。

⚠ 这个文件曾经丢过一次（git 从未跟踪），导致 `tools/build_erlib_exe.py` 直接报
  `script 'erlib_main.pyw' not found`、exe 无法重建。**新增入口脚本必须立刻 git add。**

职责只有一个：把 `src` 放进 sys.path（源码运行时用；打包后由 spec 的 `pathex` 处理），
然后调用 `erlib.app.main()`。真正的界面/业务全在 `src/erlib/app.py`。
"""

import os
import sys

# ★ macOS：ERLIB 各模块的数据目录都写作 `%LOCALAPPDATA%\AutoVJ`（工作库、界面设置、
#   启动日志、波形缓存、seg_mode 设置）。macOS 没有这个变量 ⇒ 在任何模块导入前指到
#   `~/Library/Application Support`，数据落在 `~/Library/Application Support/AutoVJ`，
#   分析与读写代码保持与 Windows exe 逐字一致。显式设置过的变量（测试隔离）不覆盖。
if sys.platform == "darwin" and not os.environ.get("LOCALAPPDATA"):
    os.environ["LOCALAPPDATA"] = os.path.join(
        os.path.expanduser("~"), "Library", "Application Support")

# 源码运行：项目根/erlib_main.pyw → 项目根/src
if not getattr(sys, "frozen", False):
    _here = os.path.dirname(os.path.abspath(__file__))
    _src = os.path.join(_here, "src")
    if os.path.isdir(_src) and _src not in sys.path:
        sys.path.insert(0, _src)


def _parity_selftest():
    """打包验收用：`ERLIB_PARITY_ARGS='["<曲库>", "<参考包>", "--out", "<目录>"]'` 时不开窗口，
    用包内自带的 Python/numpy/onnxruntime 跑 `tools/erlib_parity_check.py` 并退出。"""
    import json
    args = json.loads(os.environ["ERLIB_PARITY_ARGS"])
    if not getattr(sys, "frozen", False):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools"))
    import erlib_parity_check
    sys.argv = ["erlib_parity_check"] + [str(a) for a in args]
    return erlib_parity_check.main()


if __name__ == "__main__":
    if os.environ.get("ERLIB_PARITY_ARGS"):
        sys.exit(_parity_selftest())
    from erlib.app import main                                    # noqa: E402
    sys.exit(main())
