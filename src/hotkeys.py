# -*- coding: utf-8 -*-
"""快捷键：局部（窗口激活时）+ 全局（Windows RegisterHotKey，默认关闭）"""
from PySide6.QtCore import QObject, QEvent, QTimer, QAbstractNativeEventFilter, Qt
from PySide6.QtWidgets import (QApplication, QAbstractSpinBox, QComboBox, QLineEdit,
                               QPlainTextEdit, QTextEdit, QKeySequenceEdit, QWidget)
from PySide6.QtGui import QShortcut, QKeySequence

import ctypes
import ctypes.wintypes as wt

WM_HOTKEY = 0x0312
MOD_ALT, MOD_CTRL, MOD_SHIFT, MOD_WIN = 0x1, 0x2, 0x4, 0x8

# 键名 → Windows VK。用「QKeySequence.toString() 出来的名字」查表，
# 刻意不走 Qt 枚举：这个版本（PySide6 6.11 / Qt 6.11）把 Qt 枚举做成了纯 Python enum，
# `int(Qt.ControlModifier)` 会抛 TypeError，`QKeySequence[0]` 也不再是 int 而是 QKeyCombination。
VK_MAP = {
    "Space": 0x20, "Return": 0x0D, "Enter": 0x0D, "Esc": 0x1B, "Escape": 0x1B,
    "Tab": 0x09, "Backspace": 0x08, "Del": 0x2E, "Delete": 0x2E, "Ins": 0x2D, "Insert": 0x2D,
    "Home": 0x24, "End": 0x23, "PgUp": 0x21, "PgDown": 0x22, "PageUp": 0x21, "PageDown": 0x22,
    "Up": 0x26, "Down": 0x28, "Left": 0x25, "Right": 0x27,
    "Plus": 0xBB, "Minus": 0xBD, "Comma": 0xBC, "Period": 0xBE, "Slash": 0xBF,
    "Semicolon": 0xBA, "Quote": 0xDE, "Backquote": 0xC0,
    "BracketLeft": 0xDB, "BracketRight": 0xDD, "Backslash": 0xDC,
}
VK_MAP.update(dict(zip("=,-./;`[]'"+chr(92), (0xBB,0xBC,0xBD,0xBE,0xBF,0xBA,0xC0,0xDB,0xDD,0xDE,0xDC))))
for _i in range(1, 25):                      # VK_F1 = 0x70
    VK_MAP["F%d" % _i] = 0x6F + _i

_MOD_WORDS = {"ctrl": MOD_CTRL, "control": MOD_CTRL, "alt": MOD_ALT,
              "shift": MOD_SHIFT, "meta": MOD_WIN, "win": MOD_WIN, "windows": MOD_WIN}


def _parse_key_string(txt):
    """'Ctrl+Shift+R' → (MOD_CTRL|MOD_SHIFT, VK_R)。纯字符串解析，不碰 Qt 枚举。

    ⚠ 历史坑（2026-09-24 导致「软件启动失败」）：旧实现用
    `combo & Qt.ControlModifier`，而 PySide6 6.x 的 `QKeySequence[0]` 是 QKeyCombination
    → `TypeError: unsupported operand type(s) for &: 'QKeyCombination' and 'KeyboardModifier'`。
    这段代码以前从没被执行过，是因为**从来没有任何全局热键**；
    把「下一素材」默认改成全局后，启动时第一次调用就崩（软件打不开）。
    """
    text = str(txt).strip()
    if text.endswith("+"):
        text = text[:-1] + "Plus"
    parts = [p.strip() for p in text.split("+") if p.strip()]
    if not parts:
        return 0, 0
    mods = 0
    for p in parts[:-1]:
        if p.lower() not in _MOD_WORDS:
            return 0, 0
        mods |= _MOD_WORDS[p.lower()]
    key = parts[-1]
    vk = VK_MAP.get(key) or VK_MAP.get(key.capitalize()) or VK_MAP.get(key.upper())
    if not vk and len(key) == 1 and key.isascii() and key.isalnum():
        vk = ord(key.upper())
    return mods, int(vk or 0)


def _split_combo(combo):
    """（调试/自测用）QKeyCombination / QKeySequence 项 / 字符串 → (修饰键掩码, VK)。
    用 .value 取枚举整数（int(枚举) 在本版本会抛），再回退到字符串解析。"""
    if isinstance(combo, str):
        return _parse_key_string(combo)
    try:
        if hasattr(combo, "keyboardModifiers") and hasattr(combo, "key"):
            mods = getattr(combo.keyboardModifiers(), "value", None)
            key = getattr(combo.key(), "value", None)
            if isinstance(mods, int) and isinstance(key, int):
                mods_map = 0
                if mods & int(getattr(Qt.ControlModifier, "value", 0)):
                    mods_map |= MOD_CTRL
                if mods & int(getattr(Qt.AltModifier, "value", 0)):
                    mods_map |= MOD_ALT
                if mods & int(getattr(Qt.ShiftModifier, "value", 0)):
                    mods_map |= MOD_SHIFT
                if mods & int(getattr(Qt.MetaModifier, "value", 0)):
                    mods_map |= MOD_WIN
                vk = _parse_key_string(QKeySequence(combo).toString())[1]
                if vk:
                    return mods_map, vk
    except Exception:
        pass
    return _parse_key_string(QKeySequence(combo).toString())


def _vk_of(qkey) -> int:
    """（保留旧接口）键名/键码 → Windows VK"""
    if isinstance(qkey, str):
        return _parse_key_string(qkey)[1]
    return _parse_key_string(QKeySequence(qkey).toString())[1]


class _NativeFilter(QAbstractNativeEventFilter):
    def __init__(self, manager):
        super().__init__()
        self.manager = manager

    def nativeEventFilter(self, eventType, message):
        if eventType == b"windows_generic_MSG":
            msg = wt.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam in self.manager.callbacks:
                from PySide6.QtWidgets import QApplication
                if QApplication.activeModalWidget() is None:
                    self.manager.callbacks[msg.wParam]()
                return True, 0
        return False, 0


class GlobalHotkeys(QObject):
    """ctypes RegisterHotKey 实现的全局快捷键（默认关闭，需手动开启）"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.callbacks = {}   # id -> callable
        self._next_id = 1
        self._filter = _NativeFilter(self)
        from PySide6.QtCore import QAbstractEventDispatcher
        QAbstractEventDispatcher.instance().installNativeEventFilter(self._filter)

    def register(self, key_seq: str, cb, repeat=True) -> bool:
        ks = QKeySequence(key_seq)
        if not ks.count():
            return False
        # 走字符串解析（ks.toString() 规范化成 "Ctrl+Right"），不碰 Qt 枚举 —— 见 _parse_key_string
        mods, vk = _parse_key_string(ks.toString())
        if not repeat:
            mods |= 0x4000  # MOD_NOREPEAT: holding sync must not keep resetting the beat.
        if not vk:
            return False
        hid = self._next_id
        self._next_id += 1
        ok = ctypes.windll.user32.RegisterHotKey(None, hid, mods, vk)
        if ok:
            self.callbacks[hid] = cb
        return bool(ok)

    def clear(self):
        for hid in list(self.callbacks):
            ctypes.windll.user32.UnregisterHotKey(None, hid)
        self.callbacks.clear()


def canonical_hotkey(text):
    # QKeySequence only accepts one non-modifier per stroke.
    pair = str(text).upper().replace(" ", "")
    if pair in ("B+N", "N+B"):
        return "B+N"
    if pair in ("CTRL+B+N", "CTRL+N+B"):
        return "Ctrl+B+N"
    return QKeySequence(text).toString(QKeySequence.PortableText)


class _BuildKeys(QObject):
    """Handle overlapping B/N presses without firing the Ctrl+B blackout first."""

    def __init__(self, manager):
        super().__init__(manager)
        self.win = manager.win
        self.bindings = {}
        self.down = {}
        self.used = False
        self.enabled = False
        self.wait_for_release = False
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.poll_global)
        self.win.installEventFilter(self)
        QApplication.instance().focusChanged.connect(self._focus_changed)
        self._focus_changed(None, QApplication.focusWidget())

    def reset(self):
        self.down.clear()
        self.used = False

    def enable(self, active):
        self.reset()
        self.wait_for_release = True
        self.enabled = active and bool(self.bindings)
        if self.enabled and any(glob for cb, glob in self.bindings.values()):
            self.timer.start()
        else:
            self.timer.stop()

    def _focus_changed(self, old, new):
        self.reset()
        # Avoid a process-wide Python event filter in the render loop.
        if old is not None and old is not self.win:
            try:
                old.removeEventFilter(self)
            except RuntimeError:
                pass
        if new is not None and new is not self.win:
            try:
                _top = QWidget.window(new) if isinstance(new, QWidget) else None
                if _top is self.win:
                    new.installEventFilter(self)
            except RuntimeError:
                pass

    def _change(self, key, pressed, prefix, external=False):
        if pressed:
            if key in self.down:
                return
            self.down[key] = prefix + key
            if len(self.down) != 2 or self.used:
                return
            binding = self.bindings.get(prefix + "B+N")
            self.used = True
        else:
            single = self.down.pop(key, None)
            binding = None if self.used else self.bindings.get(single)
            if not self.down:
                self.used = False
        if binding and (not external or binding[1]):
            binding[0]()

    def eventFilter(self, obj, ev):
        if not self.enabled:
            return False
        kind = ev.type()
        if kind == QEvent.WindowDeactivate:
            self.wait_for_release = True
            self.reset()
            return False
        if kind not in (QEvent.ShortcutOverride, QEvent.KeyPress, QEvent.KeyRelease):
            return False
        if ev.key() not in (Qt.Key_B, Qt.Key_N):
            return False
        focus = QApplication.focusWidget()
        if (not self.win.isActiveWindow() or QApplication.activeModalWidget() is not None
                or QApplication.activePopupWidget() is not None
                or isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit,
                                      QAbstractSpinBox, QKeySequenceEdit))
                or (isinstance(focus, QComboBox) and focus.isEditable())):
            self.reset()
            return False
        key = chr(ev.key())
        mods = ev.modifiers()
        prefix = "Ctrl+" if mods == Qt.ControlModifier else ""
        if key not in self.down and (mods not in (Qt.NoModifier, Qt.ControlModifier)
                                     or prefix + "B+N" not in self.bindings):
            return False
        ev.accept()
        if kind != QEvent.ShortcutOverride and not ev.isAutoRepeat():
            self._change(key, kind == QEvent.KeyPress, prefix)
        return True

    def poll_global(self):
        # RegisterHotKey cannot register two ordinary letters. Only poll these
        # keys if explicitly enabled globally and another application is active.
        if QApplication.activeWindow() is not None:
            self.wait_for_release = True
            return
        if QApplication.activeModalWidget() is not None or not self.enabled:
            self.reset()
            return
        def held(vk):
            return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)
        current = {k for k in "BN" if held(ord(k))}
        if self.wait_for_release:
            # A local chord may still be physically held when switching windows.
            self.wait_for_release = bool(current)
            self.reset()
            return
        if any(held(vk) for vk in (0x10, 0x12, 0x5B, 0x5C)):
            self.wait_for_release = bool(current)
            self.reset()
            return
        prefix = "Ctrl+" if held(0x11) else ""
        for k in self.down.keys() - current:
            self._change(k, False, prefix, external=True)
        for k in current - self.down.keys():
            self._change(k, True, prefix, external=True)


class HotkeyManager(QObject):
    """统一管理：局部 QShortcut + 全局 RegisterHotKey，含冲突检测"""

    def __init__(self, window, actions, config, parent=None):
        super().__init__(parent or window)
        self.win = window
        self.actions = actions      # dict name -> callable
        self.cfg = config
        self.global_hk = GlobalHotkeys(self)
        self._build_keys = _BuildKeys(self)
        self.shortcuts = []
        self.global_failed = []     # 本轮注册失败的全局热键名（多为被别的程序占用/无修饰键被系统拒）
        # ⚠ 2026-10-10（审计 P2）：是否在检测到重复键时弹窗告知。
        #   __init__ 里的首次 apply() 不弹（启动时不该弹模态框）；之后
        #   （用户在快捷键对话框点「应用」→ ui_main.HotkeyDialog._apply）才弹。
        self.interactive = False
        self.apply()
        self.interactive = True

    def pause_capture(self):
        self._build_keys.enable(False)
        # Release our Windows registrations so the editor sees existing chords too.
        self.global_hk.clear()
        for shortcut in self.shortcuts:
            shortcut.setEnabled(False)

    def resume_capture(self):
        self._build_keys.enable(True)
        for shortcut in self.shortcuts:
            shortcut.setEnabled(True)
        self.global_failed = []
        for name, key, callback in self._global_bindings:
            if not self.global_hk.register(key, callback, repeat=name not in ("sync_beat", "panic_reset", "blackout")):
                self.global_failed.append(name)

    def apply(self):
        # 清理旧绑定
        for s in self.shortcuts:
            try:
                s.setEnabled(False)
                s.deleteLater()
            except Exception:
                pass
        self.shortcuts = []
        self.global_hk.clear()
        self.global_failed = []

        self._global_bindings = []
        self._build_keys.enable(False)
        self._build_keys.bindings.clear()
        pairs = {canonical_hotkey(spec["key"]) for name, spec in self.cfg["hotkeys"].items()
                 if self.actions.get(name) and spec.get("enabled", True) and spec.get("key")}
        shared = set()
        for prefix in ("", "Ctrl+"):
            if prefix + "B+N" in pairs:
                shared.update(prefix + key for key in ("B", "N", "B+N"))
        used = {}                   # key -> name（先到先得；后到同键的被丢弃并记入 conflicts）
        conflicts = []              # [(key, name, other_name)] 供交互路径弹窗告知
        for name, spec in self.cfg["hotkeys"].items():
            if name not in self.actions or not spec.get("enabled", True) or not spec.get("key"):
                continue
            key = canonical_hotkey(spec["key"])
            if not key:
                continue
            if key in used:
                # ⚠ 2026-10-10（审计 P2）：重复键过去在这里被静默 `continue` ⇒
                #   第二个动作的快捷键无声失效。现在记下来（复用一直没被调用的
                #   find_conflict），用户交互路径会据此弹窗告知。
                other = self.find_conflict(self.cfg, name, key) or used.get(key, "")
                conflicts.append((key, name, other))
                continue
            used[key] = name
            cb = self.actions.get(name)
            if not cb:
                continue
            if key in shared:
                self._build_keys.bindings[key] = (cb, bool(spec.get("global")))
                continue
            sc = QShortcut(QKeySequence(key), self.win)
            sc.setContext(Qt.WindowShortcut)
            sc.setAutoRepeat(name not in ("sync_beat", "panic_reset", "blackout"))
            sc.activated.connect(cb)
            self.shortcuts.append(sc)
            if spec.get("global"):
                # 注册失败要能看见：全局热键会被其它程序抢占（尤其无修饰键的字母/方向键），
                # 静默失败会让人以为「按了没反应」—— 设置面板会据此弹提示。
                self._global_bindings.append((name, key, cb))
                if not self.global_hk.register(key, cb, repeat=name not in ("sync_beat", "panic_reset", "blackout")):
                    self.global_failed.append(name)
        self._build_keys.enable(True)
        if conflicts and self.interactive:
            self._warn_conflicts(conflicts)

    def _warn_conflicts(self, conflicts):
        """把检测到的重复键告知用户（否则第二个动作的快捷键会静默失效）。

        ⚠ 由 apply() 在**用户交互路径**调用（`self.interactive` 为 True）；启动时
          `__init__` 的首次 apply() 不会弹窗。
        ⚠ 这里只做**告知**，无法"取消保存"：配置在进入 apply() 前已由
          `ui_main.HotkeyDialog._apply` 写盘。若要"仍然保存 / 取消"二选一，需在
          ui_main 写盘前插校验（超出本次可改文件范围）。
        """
        try:
            from PySide6.QtWidgets import QMessageBox
            from i18n import T, Tf
        except Exception:                                          # noqa: BLE001
            return
        keys = "、".join(str(k) for k, _n, _o in conflicts)
        try:
            QMessageBox.warning(
                self.win, T("快捷键冲突"),
                Tf("检测到 {} 组重复快捷键（{}）；只有先配置的那个会生效，"
                   "请在快捷键设置里改成不同的键。", len(conflicts), keys))
        except Exception:                                          # noqa: BLE001
            pass

    @staticmethod
    def find_conflict(cfg, name, key):
        for n, spec in cfg["hotkeys"].items():
            if n != name and canonical_hotkey(spec.get("key") or "") == key and spec.get("enabled", True):
                return n
        return None
