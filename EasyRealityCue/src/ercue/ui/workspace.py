"""工作区恢复、保存、失败重试和关窗确认。"""
import logging
import os
import time
from PySide6.QtWidgets import QApplication
from ercue.model import session_store
from ercue.model.cuesheet import CueSheet
from ercue.model.sheet_session import SheetSession
from . import theme

AUTOSAVE_DEBOUNCE_MS = 1500

log = logging.getLogger(__name__)


class WorkspaceMixin:
    def _mark_dirty(self):
        s = self.session
        if s is not None:
            s.dirty = True
        self._schedule_autosave()                      # ★ T02：唯一挂钩点（所有改动都会走到这）

    # ==================================================================
    # ★ T02（#5）自动保存 —— 独立目录、防抖 + 安全网 + 关键点强制 flush
    #   红线：**绝不写用户的 `.ercue`**（只写 `session_store` 的 autosave 目录）
    # ==================================================================
    def _schedule_autosave(self):
        """把一个 session 标记为"待落盘"并**重启 1.5s 防抖**（编辑期间不落盘，停顿才落）。"""
        if not self._autosave_enabled:
            return
        s = self.session
        if s is None:
            return
        self._autosave_pending.add(s.key)
        try:
            if not self._save_error:
                self.save_state.setText("等待保存…")
            self._autosave_timer.start(AUTOSAVE_DEBOUNCE_MS)
        except Exception:                              # noqa: BLE001
            log.exception("启动自动保存定时器失败")

    def _autosave_touch(self, *keys):
        """★ T02：把这些 key 标记为"待落盘"并**立刻 flush**（关键点用，不等 1.5s 防抖）。

        用于"新建 / 导入 / 切曲目"等**必须马上进工作区**的时刻 —— `_flush_autosave()` 只写
        `_autosave_pending` 里的 session，故这里先把 key 塞进 pending 再 flush。
        **绝不抛**（`_flush_autosave` 自身吞异常）。`_autosave_enabled=False` ⇒ no-op。
        """
        if not self._autosave_enabled:
            return
        for k in keys:
            k = str(k or "")
            if k:
                self._autosave_pending.add(k)
        self._flush_autosave()

    def _flush_autosave(self):
        """把 pending 的 session 快照 + workspace 索引**立刻**落盘（关键点 / 定时器 / 关窗都调）。

        **绝不抛**：任何失败只记一条日志（自动保存失败不该打断用户编辑）。
        """
        if not self._autosave_enabled:
            return False
        self._autosave_timer.stop()
        try:
            if self.sessions:
                self._remember_view()
            for key in list(self._autosave_pending):
                session = self.sessions.get(key)
                if session is None or session_store.write_session(key, session.workspace_snapshot()):
                    self._autosave_pending.discard(key)
            ok = not self._autosave_pending and (
                not self.sessions or session_store.write_workspace(self._autosave_index()))
        except Exception:
            log.exception("自动保存失败")
            ok = False
        self._save_error = not ok
        if ok:
            self.save_state.setText("已保存  " + time.strftime("%H:%M:%S"))
        else:
            self.save_state.setText("保存失败 · 等待重试")
            self._log("工作区写入失败，请检查磁盘空间或另存码表。")
            self._autosave_timer.start(5000)
        self.save_state.setStyleSheet("color:%s;" % theme.c("accent2" if ok else "missing"))
        return ok

    def _autosave_index(self) -> dict:
        """workspace 索引（有哪些码表 / 当前哪张 / 顺序 / 标题 / 时间）。"""
        return {
            "version": session_store.WORKSPACE_VERSION,
            "current": str(self.current_key or ""),
            "order": [str(k) for k in self.sessions.keys()],
            "titles": {str(k): (s.sheet.title or k) for k, s in self.sessions.items()},
            "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }

    def _restore_workspace(self) -> bool:
        """启动时从 autosave 目录恢复上次工作区（多码表）。

        返回是否真的恢复了内容。**失败/为空一律返回 False**（调用方回落 `new_sheet`），
        **绝不抛** —— 自动保存坏了也绝不能让人打不开软件。
        """
        try:
            if not session_store.available():
                return False
            idx = session_store.read_workspace()
            if not isinstance(idx, dict):
                return False
            order = idx.get("order")
            if not isinstance(order, list) or not order:
                order = list((idx.get("titles") or {}).keys())
            n = 0
            damaged = []
            for key in order:
                key = str(key or "")
                if not key:
                    continue
                if key.startswith("sheet") and key[5:].isdigit():
                    self._key_seq = max(self._key_seq, int(key[5:]))
                for suffix in ("", ".bak"):
                    try:
                        snap = session_store.read_backup(key) if suffix else session_store.read_session(key)
                        if snap:
                            sess = SheetSession(key, CueSheet())
                            sess.load_snapshot(snap)
                            if suffix:
                                damaged.append(key + "（已恢复上一版）")
                                sess.dirty = True
                            break
                    except Exception:
                        log.exception("快照读取失败 %s%s", key, suffix)
                else:
                    damaged.append(key + "（已跳过）")
                    continue
                self.sessions[key] = sess
                n += 1
            if damaged:
                msg = "部分工作区快照异常，原文件保留在 " + session_store.base_dir() + "：" + "、".join(damaged)
                self._log(msg)
                if self._interactive and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
                    from PySide6.QtWidgets import QMessageBox
                    QMessageBox.warning(self, "工作区恢复", msg)
            if n <= 0:
                return False
            cur = str(idx.get("current") or "")
            self.current_key = cur if cur in self.sessions else list(self.sessions.keys())[0]
            # 推进 key 序号，避免与恢复出来的 key 相撞
            used = [int(k[5:]) for k in self.sessions
                    if k.startswith("sheet") and k[5:].isdigit()]
            self._key_seq = max([self._key_seq] + used)
            self._ti = min(self.session.ti, max(0, len(self.session.sheet.tracks)-1))
            self.last_import_warnings = []
            self._push_history_clean()
            self._refresh_all()
            self._restore_view(layout=True)
            self._ratio_invalidate()
            self._log("已从自动保存恢复 %d 张码表（目录：%s）"
                      % (n, session_store.base_dir()))
            return True
        except Exception:                              # noqa: BLE001
            log.exception("恢复工作区失败（将新建空码表）")
            return False

    def _warn_unsaved(self, sess_list, action_label="退出", note="") -> bool:
        """★ T02（Q5 裁定）：**非阻断**的"有改动未导出"提醒。返回 True = 允许继续（跳过）。

        · **先 flush 自动保存**（R7：必须"先 flush 再提醒"，否则崩溃窗口期可能丢最后一次改动）；
        · 有改动**且未导出** ⇒ 一句提示，**默认按钮 =「跳过并{action_label}」**；「取消」= 不继续；
        · 无改动 / `prompt_export_on_close=False` / 非交互 ⇒ **静默放行**。
        ⇒ 因 autosave 兜底（**关窗**场景改动不会丢），不再强制"保存/丢弃/取消"三选。
        """
        if self._autosave_enabled and self.session:
            self._autosave_pending.add(self.current_key)
        saved = self._flush_autosave()
        if not self._interactive or QApplication.instance() is None:
            return True
        from PySide6.QtWidgets import QMessageBox
        dirty = [s for s in sess_list if s and s.dirty]
        if not saved and (dirty or self._save_error):
            while True:
                box = QMessageBox(self)
                box.setWindowTitle("工作区尚未保存")
                box.setText("自动保存失败或已关闭。退出可能丢失未导出的修改。")
                retry = box.addButton("重试", QMessageBox.ActionRole)
                retry.setEnabled(self._autosave_enabled)
                export = box.addButton("另存码表…", QMessageBox.ActionRole)
                discard = box.addButton("放弃并退出", QMessageBox.DestructiveRole)
                cancel = box.addButton("取消", QMessageBox.RejectRole)
                box.setDefaultButton(cancel)
                box.exec()
                if box.clickedButton() is retry:
                    if self._flush_autosave():
                        return True
                    continue
                if box.clickedButton() is export:
                    if dirty:
                        self._switch_to(dirty[0].key)
                    self._export_dialog()
                return box.clickedButton() is discard
        if not dirty or not self.cfg.get("prompt_export_on_close", True):
            return True
        names = "、".join((s.sheet.title or s.key) for s in dirty[:8])
        if len(dirty) > 8:
            names += "…"
        box = QMessageBox(self)
        box.setWindowTitle("有改动还没导出")
        box.setIcon(QMessageBox.Information)
        box.setText("这些码表自上次导出后有改动：\n%s" % names)
        box.setInformativeText(note or "工作区已保存到本机，下次启动会恢复。"
                                       "若想现在就导出，点「取消」再导出。")
        b_skip = box.addButton("跳过并%s" % action_label, QMessageBox.AcceptRole)
        b_cancel = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(b_skip)
        box.setEscapeButton(b_cancel)
        box.exec()
        return box.clickedButton() is not b_cancel

    def _confirm_quit(self) -> bool:
        """★ T02（Q5 裁定）：关窗 = **非阻断**提醒（取代原"保存/丢弃/取消"三选，见 `_warn_unsaved`）。"""
        if not self._warn_unsaved(list(self.sessions.values()), "退出"):
            self._log("已取消退出（可继续导出）。")
            return False
        return True
