# -*- coding: utf-8 -*-
"""左列三段（① 码表包 / ② 曲目 / ③ 素材）+ 右块底部 ④ 片段属性的展开与折叠。

★ 2026-11-03 01:42 用户改的布局：**整窗两栏** ——
  「码表包 / 曲目 / 素材 共一列占左边整个左边的位置，
    时间轴 / 片段属性 / 预览 占右边一块」。
  所以这里断言的是 **3 + 1** 两处 SectionStack，而不是原来的 4 段一摞。

背景（用户 2026-11-03）：原来是 QTabWidget —— 一次只看一块，等于"三块被折叠在标签后面"；
改成可折叠竖排后，要保证：
  · **默认四段全展开**；
  · 折叠后只剩标题条（26px），不是"缩成一半"；
  · 再展开能回到原来的比例（Qt 会在折叠→展开的下一帧把空间**四等分**，
    这是本文件最容易被忽略的一条，实测 510px → 128/127/128/127）；
  · 保留 `indexOf / tabText / setCurrentWidget` 这些原来 QTabWidget 的接口。

跑：venv\\Scripts\\python.exe -u tests\\test_sections.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# 隔离配置/自动保存，别碰用户真实工作区
_TMP = tempfile.mkdtemp(prefix="cuesec_")
os.environ["LOCALAPPDATA"] = _TMP

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "src"))

from PySide6.QtWidgets import QApplication                        # noqa: E402

from ercue.ui.section_stack import COLLAPSED_H, SectionStack      # noqa: E402
from ercue.ui.window import MainWindow                            # noqa: E402

_APP = QApplication.instance() or QApplication([])
_fail = 0


def check(cond, name, detail=""):
    global _fail
    if not cond:
        _fail += 1
    print("  %s %s%s" % ("✓" if cond else "✗", name, ("  " + str(detail)) if detail else ""))


def pump(ms=250):
    """跑事件循环 `ms` 毫秒（`QTimer.singleShot(30, ...)` 需要**真实时间**才会到点）。"""
    t0 = time.time()
    while (time.time() - t0) * 1000 < ms:
        _APP.processEvents()
        time.sleep(0.005)


def main():
    w = MainWindow()
    w.resize(1500, 950)
    w.move(-20000, -20000)
    w.show()
    pump(600)
    tabs = w.tabs
    sp = tabs.split

    print("=" * 76)
    print("【A】结构与默认状态")
    print("=" * 76)
    check(tabs.count() == 3, "(a1) 码表包、曲目、素材独立分区", tabs.count())
    titles = [tabs.tabText(i) for i in range(tabs.count())]
    check(titles == ["① 码表包", "② 曲目", "③ 素材"], "(a2) 左列标题", titles)
    check(tabs.indexOf(w.pkg_panel) == 0 and tabs.indexOf(w.track_panel) == 1,
          "(a2c) 第一和第二段可同时使用")
    button = w.track_panel.btn_import
    check(button.isVisible() and not button.visibleRegion().isEmpty() and tabs._secs[0].header.isVisible(),
          "(a2d) 无需切换即可导入音频")
    check(w.guide_action.isVisible() and "导入音频" in w.guide_action.text(),
          "(a2e) 空白预览直接引导导入歌曲")
    pstack = w.props_stack
    check(pstack.count() == 1 and pstack.tabText(0) == "④ 片段属性",
          "(a2b) 右块底部是 ④ 片段属性（独立一段）",
          (pstack.count(), pstack.tabText(0) if pstack.count() else ""))
    check([s.expanded for s in tabs._secs] == [False, True, True] and pstack._secs[0].expanded, "(a3) 默认只收起码表包",
          [s.expanded for s in tabs._secs] + [pstack._secs[0].expanded])
    tabs._secs[0].header.click()
    pump(200)
    check(w.pkg_panel.isVisible(), "展开码表包后可管理工程")
    sz = sp.sizes()
    check(all(v >= 60 for v in sz) and sum(sz) > 300,
          "(a4) 每段都有实际高度（不是挤成一条缝）", sz)
    check(sum(sz) <= tabs.height() + 2,
          "(a5) 四段总高不超过容器（不溢出）", (sum(sz), tabs.height()))

    print()
    print("=" * 76)
    print("【B】折叠 / 展开")
    print("=" * 76)
    before = list(sp.sizes())
    tabs.collapse_all()
    pump(200)
    check(all(v <= COLLAPSED_H + 1 for v in sp.sizes()),
          "(b1) 全部折叠 ⇒ 只剩标题条 %dpx" % COLLAPSED_H, sp.sizes())

    tabs.expand_all()
    pump(350)
    after = list(sp.sizes())
    check(all(v >= 60 for v in after), "(b2) 再展开 ⇒ 都恢复", after)
    # 关键：不能被"四等分"（Qt 在折叠→展开的下一帧会这么干）
    spread = max(abs(a - b) for a, b in zip(before, after))
    check(spread <= 40, "(b3) 展开后比例与折叠前接近（不是四等分）",
          "差 %dpx  before=%s after=%s" % (spread, before, after))

    # 单独折一段
    tabs._secs[1].header.setChecked(False)
    pump(300)
    s2 = sp.sizes()
    check(s2[1] <= COLLAPSED_H + 1, "(b4) 单独折叠第 2 段 ⇒ 26px", s2)
    # 左列现在只有三段（④ 在右块顶部）
    rest = [v for i, v in enumerate(s2) if i != 1]
    check(all(v >= 60 for v in rest), "(b5) 其余两段把空间吃掉", s2)
    tabs._secs[1].header.setChecked(True)
    pump(300)
    check(all(v >= 60 for v in sp.sizes()), "(b6) 再单独展开也正常", sp.sizes())

    print()
    print("=" * 76)
    print("【C】QTabWidget 兼容接口（主窗口 / 旧脚本还在用）")
    print("=" * 76)
    check(pstack.indexOf(w.props_panel) == 0, "(c1) props_stack.indexOf(props) == 0",
          pstack.indexOf(w.props_panel))
    check(tabs.indexOf(w.pkg_panel) == 0, "(c2) tabs.indexOf(pkg_panel) == 0")
    check(tabs.indexOf(w.props_panel) == -1, "(c2b) ④ 已不在左列")
    pstack.collapse_all()
    pump(200)
    pstack.setCurrentWidget(w.props_panel)     # 主窗口里就这么调
    pump(300)
    check(pstack._secs[0].expanded, "(c3) setCurrentWidget 会把折叠的那段展开",
          [s.expanded for s in pstack._secs])

    print()
    print("=" * 76)
    print("【C2】顶栏「展开全部 / 折叠全部」要同时管两处")
    print("=" * 76)
    tabs.collapse_all()
    pstack.collapse_all()
    pump(200)
    w._expand_all_sections()
    pump(300)
    check(all(s.expanded for s in tabs._secs) and pstack._secs[0].expanded,
          "(c4) 展开全部 ⇒ 左列两段 + ④ 都展开")
    w._collapse_all_sections()
    pump(300)
    check(not any(s.expanded for s in tabs._secs) and not pstack._secs[0].expanded,
          "(c5) 折叠全部 ⇒ 两处都收起")
    w._expand_all_sections()
    pump(300)

    print()
    print("=" * 76)
    print("【D】说明文字：不占版面，但别丢")
    print("=" * 76)
    for i, p in enumerate((w.pkg_panel, w.track_panel, w.media_panel)):
        lb = getattr(p, "lbl_how", None)
        if lb is None:
            check(False, "(d1) 第 %d 块找不到 lbl_how" % i)
            continue
        check(not lb.isVisible() and len(lb.text()) > 10,
              "(d1) 第 %d 块说明文字已收起但内容还在（%d 字）" % (i, len(lb.text())))
        gi = tabs.indexOf(p)
        tt = tabs._secs[gi].header.toolTip() if gi >= 0 else ""
        check(len(tt) > 10, "(d2) 第 %d 块所在段（第 %d 段）标题条有 tooltip" % (i, gi))

    print()
    print("=" * 76)
    for number in range(24):
        w.add_track("曲目 %02d" % number, duration_sec=160, bpm=120)
    panel = w.track_panel
    pump(80)
    check(panel.details.isHidden(), "曲目信息默认收起")
    panel.info_toggle.click()
    pump(120)
    old_height = panel.lst.height()
    tabs._secs[0].header.setChecked(False)
    pump(160)
    expanded = panel.lst.height()
    check(expanded > old_height and expanded > 76, "收起码表包时列表获得额外空间", (old_height, expanded))
    check(panel.id_caption.isHidden() and panel.lbl_id.isHidden(), "无识别消息时隐藏整行")
    panel.info_toggle.click()
    pump(80)
    check(panel.lst.height() > expanded and panel.details.isHidden(), "收起详情后增加可见曲目")
    panel.lst.setCurrentRow(2)
    panel.info_toggle.click()
    pump(80)
    check(panel.details.isVisible() and panel.le_title.text() == "曲目 02", "折叠期间换歌，展开显示新曲目")
    panel.fill_identity(w._track().identity, id_status="正在分析")
    check(panel.id_caption.isVisible() and panel.lbl_id.isVisible(), "识别状态按需显示")

    try:
        w.shutdown()
    except Exception:                                          # noqa: BLE001
        pass
    if _fail:
        print("结果：%d 项失败 ✗" % _fail)
        return 1
    print("结果：全部通过 ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
