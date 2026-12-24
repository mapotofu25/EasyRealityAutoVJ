"""Asynchronous official release checks and user-confirmed GitHub issue drafts."""
from __future__ import annotations

from dataclasses import dataclass
import html as _html
import json
import os
import platform
import re
import sys
import xml.etree.ElementTree as ET
from urllib.parse import quote, unquote, urlencode

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, qVersion
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QVBoxLayout,
)

from i18n import T, Tf, lang
from app_paths import data_root, runtime_root
from diagnostic_privacy import redact
from release_i18n import TRANSLATIONS  # re-export for consumers of the feature
from version import APP_VERSION

REPOSITORY = "mapotofu25/EasyRealityAutoVJ"
HOME = "https://github.com/" + REPOSITORY
ATOM = HOME + "/releases.atom"
EXPANDED_ASSETS = HOME + "/releases/expanded_assets/"
MAX_BYTES = 2 * 1024 * 1024
MAX_RELEASE_TAGS = 12
REQUEST_TIMEOUT = 8000
DISPLAY_NAMES = {"ERLIB": "Easy Reality Library", "ERSND": "Easy Reality Send",
                 "Cue": "Easy Reality Cue", "AutoVJ": "Easy Reality AutoVJ",
                 "Tools": "Easy Reality Tools"}
PRODUCTS = {
    "AutoVJ": ("easyrealityautovj", "autovj", "eravj"),
    "Cue": ("easyrealitycue", "ercue"),
    "ERLIB": ("easyrealitylibrary", "erlib曲库分析", "erlib"),
    "ERSND": ("easyrealitysend", "easyreality音频发送端", "easyreality发送端", "ersnd"),
    "Tools": ("easyrealitytools",),
}


def version_key(value):
    """Reject build dates, prerelease suffixes and ambiguous tags."""
    if not isinstance(value, str):
        return None
    match = re.fullmatch(
        r"v?(\d{1,3})\.(\d{1,3})(?:\.(\d{1,3}))?(?:[\s_-]*(fix)[\s_-]*(\d{1,4})?)?\s*(?:正式版)?",
        value.strip(), re.I)
    if not match:
        return None
    major, minor, patch, fix, number = match.groups()
    # "1.6 fix" is the first fix of 1.6.
    return int(major), int(minor), int(patch or 0), int(number or 1) if fix else 0


@dataclass(frozen=True)
class Release:
    version: str
    page: str
    notes: str


def _stable_release(row):
    if not isinstance(row, dict) or row.get("draft") or row.get("prerelease"):
        return False
    tag = row.get("tag_name")
    if not isinstance(tag, str) or not tag or not row.get("published_at"):
        return False
    if re.search(r"(?:alpha|beta|preview|rc(?=\d|$)|测试版)", tag, re.I):
        return False
    return True


def _html_text(value):
    text = _html.unescape(str(value or ""))
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(?:p|li|h[1-6]|tr|div)>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)[:800]


def parse_atom_feed(raw):
    """Parse public releases.atom without using the unauthenticated API quota."""
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise ValueError("Response too large")
    low = raw[:2048].lower()
    if b"<!doctype" in low or b"<!entity" in low:
        raise ValueError("Unsafe XML")
    root = ET.fromstring(raw)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    rows = []
    for entry in root.findall("a:entry", ns):
        link = entry.find("a:link[@rel='alternate']", ns)
        href = link.get("href") if link is not None else ""
        tag = unquote(str(href or "").rstrip("/").rsplit("/", 1)[-1])
        if not tag:
            continue
        updated = entry.findtext("a:updated", default="", namespaces=ns)
        content = entry.find("a:content", ns)
        body = _html_text(content.text if content is not None else "")
        rows.append({"tag_name": tag, "published_at": updated or "",
                     "body": body, "draft": False, "prerelease": False,
                     "assets": None})
    return rows


def parse_asset_page(raw):
    """Extract uploaded release asset names from GitHub expanded_assets HTML."""
    if isinstance(raw, bytes):
        if len(raw) > MAX_BYTES:
            raise ValueError("Response too large")
        text = raw.decode("utf-8", "replace")
    else:
        text = str(raw or "")
    names = []
    for match in re.finditer(r"/releases/download/[^/\"']+/([^/\"'?#]+)", text):
        name = _html.unescape(unquote(match.group(1)))
        if name.lower().endswith((".zip", ".exe")) and name not in names:
            names.append(name)
    return [{"name": name, "size": 1, "state": "uploaded"} for name in names]


def published_versions(rows):
    """Only accept uploaded product assets. A tag alone may lack executable files."""
    if not isinstance(rows, list):
        raise ValueError("Expected a list of releases")
    latest = {}
    for row in rows:
        if not _stable_release(row):
            continue
        tag = row.get("tag_name")
        if not isinstance(row.get("assets"), list):
            continue
        for asset in row["assets"]:
            if not isinstance(asset, dict) or asset.get("state") != "uploaded" or not asset.get("size"):
                continue
            filename = asset.get("name")
            if not isinstance(filename, str) or not filename.lower().endswith((".zip", ".exe")):
                continue
            stem = re.sub(r"[\s_-]+", "", filename[:-4].lower())
            for product, aliases in PRODUCTS.items():
                prefix = next((alias for alias in aliases if stem.startswith(alias)), None)
                if prefix is None:
                    continue
                version = stem[len(prefix):]
                # Never infer a companion's version from the AutoVJ release tag.
                if not version and product == "AutoVJ":
                    version = tag
                key = version_key(version)
                if key and (product not in latest or key > version_key(latest[product].version)):
                    latest[product] = Release(
                        version, HOME + "/releases/tag/" + quote(tag, safe=""),
                        str(row.get("body") or "").strip()[:800])
                break
    return latest


def available_updates(latest, installed, skipped):
    result = {}
    for product, item in latest.items():
        # Only the local build can be a test edition. GitHub assets and skipped
        # versions still go through the stable-only parser.
        local = installed.get(product)
        testing = isinstance(local, str) and local.rstrip().endswith("测试版")
        current = version_key(local.rstrip().removesuffix("测试版") if testing else local)
        version = version_key(item.version)
        if not current or not version or version == version_key(skipped.get(product)):
            continue
        if version > current or (testing and version == current):
            result[product] = item
    return result


def issue_url(category, content):
    body = content.strip()
    if not body:
        raise ValueError("Empty issue")
    title = f"[{category}] {body.splitlines()[0][:70]}"
    page = HOME + "/issues/new?"
    query = page + urlencode({"title": title, "body": body})
    if len(query) <= 1900:
        return query, True
    return page + urlencode({"title": title}), False


def _label(text):
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setText(text)
    return label


def environment_summary():
    """No hostname, account, directories, hardware IDs or configured devices."""
    system = platform.system()
    release = platform.release()
    if system not in ("Windows", "Linux", "Darwin"):
        system = "Other"
    if not re.fullmatch(r"\d+(?:\.\d+){0,4}", release):
        release = ""
    return (f"Easy Reality AutoVJ {APP_VERSION} · {system} {release} · Qt {qVersion()} · "
            f"Python {sys.version_info.major}.{sys.version_info.minor}")


def log_summary():
    """Only small tails of fixed diagnostic files, never configuration or an archive."""
    names = ("crash.log", "engine_error.log", "error.log", "ui_stall.log",
             "gpu_render.log", "capture.log", "startup_error.log", "startup_time.log")
    root = data_root()
    files = []
    for folder in dict.fromkeys((runtime_root(), root, root / "logs")):
        try:
            if not folder.resolve().is_relative_to(root.resolve()) or not folder.is_dir():
                continue
            for name in names:
                path = folder / name
                if path.is_file() and not path.is_symlink():
                    stat = path.stat()
                    if stat.st_size:
                        files.append((stat.st_mtime, path))
        except OSError:
            continue
    rows = []
    for _, path in sorted(files, reverse=True)[:3]:
        try:
            with path.open("rb") as stream:
                stream.seek(max(0, stream.seek(0, 2) - 4096))
                lines = stream.read(4096).decode("utf-8", "replace").splitlines()
        except OSError:
            continue
        rows.extend(f"{path.name}  {redact(line)[:180]}" for line in lines[-4:] if line.strip())
    return "\n".join(rows)


class FeedbackDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.language = lang()
        self.setWindowTitle(T("问题与建议反馈"))
        self.resize(540, 440)
        layout = QVBoxLayout(self)
        self.category = QComboBox()
        self.category.addItems([T("Bug 反馈"), T("功能建议"), T("其他")])
        self.content = QPlainTextEdit()
        self.content.setPlaceholderText(T("请填写反馈内容"))
        self.notice = _label("")
        self.open_button = QPushButton(T("确认并打开 GitHub"))
        layout.addWidget(self.category)
        layout.addWidget(self.content)
        options = QHBoxLayout()
        self.environment = QCheckBox(T("附上运行环境"))
        self.logs = QCheckBox(T("附上近期脱敏日志摘要"))
        options.addWidget(self.environment)
        options.addWidget(self.logs)
        layout.addLayout(options)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMaximumHeight(112)
        layout.addWidget(self.preview)
        self.copy_button = QPushButton(T("复制完整反馈"))
        self.copy_button.clicked.connect(self._copy)
        layout.addWidget(self.copy_button)
        layout.addWidget(_label(Tf("将在浏览器打开 {} 的公开 Issue 草稿。请勿填写隐私信息，最终由你在 GitHub 发布。", REPOSITORY)))
        layout.addWidget(self.notice)
        layout.addWidget(self.open_button)
        self.open_button.clicked.connect(self._open)
        self.content.textChanged.connect(self._refresh)
        self.category.currentIndexChanged.connect(self._refresh)
        self.environment.toggled.connect(self._options)
        self.logs.toggled.connect(self._options)
        self._options()

    def hideEvent(self, event):
        # Keep the draft, never reuse a previous decision to share diagnostics.
        self.logs.setChecked(False)
        self.environment.setChecked(False)
        super().hideEvent(event)

    def _options(self):
        parts = []
        if self.environment.isChecked():
            parts.append(environment_summary())
        if self.logs.isChecked():
            try:
                summary = log_summary()
            except (OSError, ValueError, RuntimeError):
                summary = ""
            parts.append(summary or T("未找到可用的日志摘要。"))
        self.preview.setPlainText("\n\n".join(parts))
        self.preview.setVisible(bool(parts))
        self._refresh()

    def _copy(self):
        text = self.content.toPlainText().strip()
        extra = self.preview.toPlainText()
        if text:
            QGuiApplication.clipboard().setText(text + ("\n\n" + extra if extra else ""))
            self.notice.setText(T("已复制，请在 GitHub 正文中粘贴并检查后发布。"))

    def _refresh(self):
        body = self.content.toPlainText().strip()
        self.open_button.setEnabled(bool(body))
        complete = not body or issue_url(self.category.currentText(), body)[1]
        extra = bool(self.preview.toPlainText())
        self.copy_button.setVisible(extra or not complete)
        self.copy_button.setEnabled(bool(body))
        self.notice.setText(T("诊断信息仅在本机预览。请复制完整反馈，在 GitHub 粘贴并确认。")
                            if extra else "" if complete else T("内容过长，打开 GitHub 后请自行复制正文。"))

    def _open(self):
        url, complete = issue_url(self.category.currentText(), self.content.toPlainText())
        if self.preview.toPlainText():
            # Do not put optional diagnostics in browser history, requests or referrer URLs.
            url, complete = url.split("&body=", 1)[0], False
        opened = QDesktopServices.openUrl(QUrl(url))
        message = T("已请求打开浏览器，尚未提交。") if opened else T("无法打开浏览器，请检查默认浏览器设置。")
        if opened and not complete:
            message += "\n" + T("请复制完整反馈并粘贴到 GitHub 正文。")
        self.notice.setText(message)


def _valid_version_text(value):
    text = str(value or "").strip()
    if not text:
        return ""
    if version_key(text) or text.endswith("测试版"):
        return text
    return ""


def _text_version(text, product=""):
    patterns = [
        r"^\s*(?:版本|Version)\s+([0-9][^\r\n（(]*)",
        r"APP_VERSION\s*=\s*[\"']([^\"']+)[\"']",
        r"PRODUCT_VERSION\s*=\s*[\"']([^\"']+)[\"']",
        r"工具集\s+v?([0-9]+(?:\.[0-9]+)*(?:\s*fix\d+)?)",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, str(text or ""), re.M | re.I):
            found = _valid_version_text(match.group(1).strip().rstrip("）)").strip())
            if found:
                return found
    return ""


def _probe_local_version(path, product=""):
    try:
        root = path if os.path.isdir(path) else os.path.dirname(path)
    except (TypeError, ValueError, OSError):
        return ""
    candidates = [
        os.path.join(root, "version.json"),
        os.path.join(root, "VERSION"),
        os.path.join(root, "version.txt"),
        os.path.join(root, "使用说明.txt"),
        os.path.join(root, "使用说明_EN.txt"),
        os.path.join(root, "使用说明_工具集.txt"),
        os.path.join(root, "src", "version.py"),
        os.path.join(root, "src", "ercue", "ui", "window.py"),
        os.path.join(root, "erlib_main.pyw"),
    ]
    for candidate in candidates:
        try:
            if candidate.lower().endswith(".json"):
                if not os.path.isfile(candidate):
                    continue
                with open(candidate, "r", encoding="utf-8") as stream:
                    data = json.load(stream)
                if isinstance(data, dict):
                    value = data.get(product) or data.get("version") or data.get("product_version")
                else:
                    value = data
                found = _valid_version_text(value)
                if found:
                    return found
                continue
            if not os.path.isfile(candidate):
                continue
            with open(candidate, "r", encoding="utf-8", errors="replace") as stream:
                found = _text_version(stream.read(4096), product)
            if found:
                return found
        except (OSError, ValueError, TypeError):
            continue
    if os.path.isfile(path):
        match = re.search(r"[_-]v?(\d+\.\d+(?:\.\d+)?(?:fix\d+)?)\.(?:exe|zip)$",
                          os.path.basename(path), re.I)
        if match:
            return _valid_version_text(match.group(1))
    return ""


def detect_companion_versions(base_dir=None):
    """Read versions only when a local companion copy exposes them reliably."""
    try:
        if base_dir is None:
            from config import app_base_dir
            base_dir = app_base_dir()
        base = os.fspath(base_dir)
    except (ImportError, TypeError, ValueError, OSError):
        return {}
    layouts = {
        "Cue": ("EasyRealityCue", "EasyRealityCue.exe", "EasyRealityCue/EasyRealityCue.exe"),
        "ERLIB": ("ERLIB曲库分析.exe", "EasyRealityLibrary.exe",
                  "ERLIB/EasyRealityLibrary.exe"),
        "ERSND": ("EasyRealitySend.exe", "EasyReality_音频发送端.exe",
                  "Send/EasyRealitySend.exe"),
        "Tools": ("工具集", "EasyReality_Tools", "EasyReality_Tools.exe"),
    }
    found = {}
    for product, candidates in layouts.items():
        for rel in candidates:
            path = os.path.join(base, rel)
            if not os.path.exists(path):
                continue
            value = _probe_local_version(path, product)
            if value:
                found[product] = value
                break
    return found


class ReleaseCenter(QObject):
    def __init__(self, window, menu):
        super().__init__(window)
        self.window = window
        self.network = None
        self.reply = None
        self.feedback = None
        self.dialog = None
        self.pending = None
        self.manual = False
        self._rows = []
        self._pending_tags = []
        self._asset_rows = []
        self._asset_tag = ""
        self._asset_attempts = 0
        self._asset_errors = 0
        self.action = QAction(self)
        self.action.triggered.connect(lambda: self.check(manual=True))
        self.auto = QAction(self)
        self.auto.setCheckable(True)
        self.auto.setChecked(bool(self.settings.get("auto", True)))
        self.auto.toggled.connect(self._toggle)
        self.report = QAction(self)
        self.report.triggered.connect(self.open_feedback)
        self._translate()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._show_pending)
        self.startup = QTimer(self)
        self.startup.setSingleShot(True)
        self.startup.timeout.connect(self.check)
        if self.auto.isChecked() and not self._offline():
            self.startup.start(3500)

    @property
    def settings(self):
        settings = self.window.cfg.data.get("release_center")
        return settings if isinstance(settings, dict) else {}

    @property
    def skipped(self):
        skip = self.settings.get("skip")
        return skip if isinstance(skip, dict) else {}

    def _save(self, **changes):
        self.window.cfg.data["release_center"] = {**self.settings, **changes}
        self.window.cfg.request_save()

    def _toggle(self, enabled):
        self._save(auto=enabled)
        if not enabled:
            self.startup.stop()
            if not self.manual:
                self.pending = None
                self.timer.stop()

    def _translate(self):
        self.action.setText(T("正在检查更新…") if self.reply else T("检查更新"))
        self.auto.setText(T("启动时检查更新"))
        self.report.setText(T("问题与建议反馈"))

    def about_controls(self, dialog):
        self._translate()
        row = QHBoxLayout()
        def bind(button, action):
            button.setProperty("_i18nDynamic", True)
            action.changed.connect(lambda: button.setText(action.text()))
            button.setText(action.text())
            row.addWidget(button)

        check = QPushButton(dialog)
        bind(check, self.action)
        check.clicked.connect(self.action.trigger)
        auto = QCheckBox(dialog)
        bind(auto, self.auto)
        auto.setChecked(self.auto.isChecked())
        auto.toggled.connect(self.auto.setChecked)
        self.auto.toggled.connect(auto.setChecked)
        row.addStretch()
        feedback = QPushButton(dialog)
        bind(feedback, self.report)
        feedback.clicked.connect(self.report.trigger)
        return row

    def _host(self):
        about = getattr(self.window, "_about_dialog", None)
        return about if about and about.isVisible() else self.window

    def open_feedback(self):
        parent = self._host()
        old = self.feedback
        if old is None or old.language != lang() or old.parentWidget() is not parent:
            self.feedback = FeedbackDialog(parent)
            if old is not None:
                self.feedback.category.setCurrentIndex(old.category.currentIndex())
                self.feedback.content.setPlainText(old.content.toPlainText())
                old.deleteLater()
        self.feedback.show()
        self.feedback.raise_()

    @staticmethod
    def _offline():
        return QGuiApplication.platformName() in ("offscreen", "minimal")

    def check(self, manual=False):
        self.startup.stop()
        if self.reply is not None:
            self.manual |= manual
            return
        self.manual = manual
        self.pending = None
        self.timer.stop()
        if self._offline():
            self._result({}, T("离屏测试不访问更新服务。"))
            return
        if self.network is None:
            self.network = QNetworkAccessManager(self)
        self._rows = []
        self._pending_tags = []
        self._asset_rows = []
        self._asset_tag = ""
        self._asset_attempts = 0
        self._asset_errors = 0
        self._request(ATOM, "application/atom+xml", self._finished_atom)

    def _request(self, url, accept, callback):
        request = QNetworkRequest(QUrl(url))
        request.setRawHeader(b"User-Agent", b"EasyRealityAutoVJ")
        request.setRawHeader(b"Accept", accept.encode("ascii", "ignore"))
        request.setTransferTimeout(REQUEST_TIMEOUT)
        reply = self.reply = self.network.get(request)
        reply.readyRead.connect(lambda: reply.abort() if reply.bytesAvailable() > MAX_BYTES else None)
        reply.finished.connect(callback)
        self._translate()
        return reply

    def _finished_atom(self):
        reply, self.reply = self.reply, None
        self._translate()
        reply.deleteLater()
        if reply.error() != QNetworkReply.NoError:
            self._result({}, T("检查失败，请检查网络后重试。"))
            return
        try:
            raw = bytes(reply.readAll())
            rows = parse_atom_feed(raw)
        except (ValueError, TypeError, RecursionError, ET.ParseError):
            self._result({}, T("更新服务返回的数据无效。"))
            return
        self._rows = rows
        stable = [row for row in rows if _stable_release(row)]
        self._asset_rows = stable[:MAX_RELEASE_TAGS]
        self._pending_tags = [row["tag_name"] for row in self._asset_rows]
        if not self._pending_tags:
            self._result({}, T("未找到带下载文件的稳定版。"))
            return
        self._fetch_next_asset()

    def _fetch_next_asset(self):
        if not self._pending_tags:
            self._translate()
            latest = published_versions(self._rows)
            if latest:
                error = ""
            elif self._asset_attempts and self._asset_errors >= self._asset_attempts:
                error = T("检查失败，请检查网络后重试。")
            else:
                error = T("未找到带下载文件的稳定版。")
            self._result(latest, error)
            return
        tag = self._pending_tags.pop(0)
        self._asset_tag = tag
        self._request(EXPANDED_ASSETS + quote(tag, safe=""), "text/html", self._finished_assets)

    def _finished_assets(self):
        reply, self.reply = self.reply, None
        reply.deleteLater()
        tag = self._asset_tag
        row = next((item for item in self._asset_rows if item.get("tag_name") == tag), None)
        self._asset_attempts += 1
        assets = []
        if reply.error() != QNetworkReply.NoError:
            self._asset_errors += 1
        else:
            try:
                assets = parse_asset_page(bytes(reply.readAll()))
            except (ValueError, TypeError):
                self._asset_errors += 1
        if row is not None:
            row["assets"] = assets
        self._fetch_next_asset()

    def _result(self, latest, error):
        installed = detect_companion_versions()
        extra = getattr(self.window, "companion_versions", None)
        if isinstance(extra, dict):
            for key, value in extra.items():
                if isinstance(key, str) and isinstance(value, str) and value.strip():
                    installed[key] = value.strip()
        installed["AutoVJ"] = APP_VERSION
        updates = available_updates(latest, installed, {} if self.manual else self.skipped)
        if not self.manual and (not updates or not self.auto.isChecked()):
            return
        self.pending = (latest, installed, updates, error)
        self._show_pending()

    def _show_pending(self):
        if not self.pending:
            return
        if getattr(getattr(self.window, "engine", None), "running", False):
            self.timer.start(3000)
            return
        latest, installed, updates, error = self.pending
        self.pending = None
        if self.dialog:
            self.dialog.close()
            self.dialog.deleteLater()
        dialog = self.dialog = QDialog(self._host())
        dialog.setWindowTitle(T("发现新版本") if updates else T("版本信息"))
        layout = QVBoxLayout(dialog)
        status = _label(error)
        if not error:
            for product in PRODUCTS:
                row = QHBoxLayout()
                item = latest.get(product)
                text = Tf("本机 {} · 已发布 {}", installed.get(product) or T("未知"),
                          item.version if item else T("未知"))
                row.addWidget(_label(f"{DISPLAY_NAMES[product]}    {text}"), 1)
                if item:
                    view = QPushButton(T("查看更新"))
                    view.clicked.connect(lambda _, url=item.page: self._open_page(url, status))
                    row.addWidget(view)
                if product in updates:
                    skip = QPushButton(T("跳过此版本"))
                    skip.clicked.connect(lambda _, k=product, v=item.version, b=skip: self._skip(k, v, b))
                    row.addWidget(skip)
                layout.addLayout(row)
            notes = list(dict.fromkeys(item.notes for item in updates.values() if item.notes))
            if notes:
                details = QPlainTextEdit()
                details.setReadOnly(True)
                details.setPlainText("\n\n".join(notes))
                layout.addWidget(details)
        layout.addWidget(status)
        close = QPushButton(T("稍后提醒") if updates else T("关闭"))
        close.clicked.connect(dialog.close)
        layout.addWidget(close)
        dialog.resize(540, dialog.sizeHint().height())
        dialog.show()

    @staticmethod
    def _open_page(page, status):
        if not QDesktopServices.openUrl(QUrl(page)):
            status.setText(T("无法打开浏览器，请检查默认浏览器设置。"))

    def _skip(self, product, version, button):
        self._save(skip={**self.skipped, product: version})
        button.setEnabled(False)


def install(window, menu):
    window.release_center = ReleaseCenter(window, menu)
    return window.release_center
