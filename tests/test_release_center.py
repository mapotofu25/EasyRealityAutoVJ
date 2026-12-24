from types import SimpleNamespace
import json
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from PySide6.QtWidgets import QMenu, QPushButton, QWidget

import release_center as rc


def release(tag, *assets, **extra):
    return dict(tag_name=tag, published_at="2026-12-20", assets=[
        dict(name=name, size=123, state="uploaded") for name in assets], **extra)


def test_version_sort_no_build_dates():
    versions = ["1.5 正式版", "1.5 fix2", "v1.5fix10", "1.6", "1.6 fix", "1.6 fix2", "1.6.1"]
    assert sorted(reversed(versions), key=rc.version_key) == versions
    for value in ("2026.12.01.19", "1.6-rc1", "1.6 beta", "", None):
        assert rc.version_key(value) is None


def test_local_test_edition_upgrades_to_same_stable_version_only():
    local = {"AutoVJ": "1.6 测试版"}
    stable = rc.published_versions([release("v1.6", "AutoVJ_1.6正式版.zip")])
    assert set(rc.available_updates(stable, local, {})) == {"AutoVJ"}
    assert not rc.available_updates(stable, local, {"AutoVJ": "1.6"})
    assert not rc.available_updates(stable, {"AutoVJ": "1.6 正式版"}, {})
    older = rc.published_versions([release("v1.5fix10", "AutoVJ_1.5fix10.zip")])
    assert not rc.available_updates(older, local, {})
    newer = rc.published_versions([release("v1.6fix1", "AutoVJ_1.6fix1.zip")])
    assert rc.available_updates(newer, local, {"AutoVJ": "1.6"})
    assert rc.version_key("1.6 测试版") is None
    assert not rc.published_versions([
        release("v1.6测试版", "AutoVJ_1.6.zip"),
        release("v1.6", "AutoVJ_1.6测试版.zip"),
        release("v1.7", "AutoVJ_1.7.zip", prerelease=True)])


def test_fix_without_a_number_is_newer_than_its_base_version():
    base = rc.published_versions([release("v1.6", "EasyRealityAutoVJ_1.6.zip")])
    fix = rc.published_versions([release("v1.6fix", "EasyRealityAutoVJ_1.6fix.zip")])
    second = rc.published_versions([release("v1.6fix2", "EasyRealityAutoVJ_1.6fix2.zip")])
    assert set(rc.available_updates(fix, {"AutoVJ": "1.6"}, {})) == {"AutoVJ"}
    assert not rc.available_updates(base, {"AutoVJ": "1.6 fix"}, {})
    assert not rc.available_updates(fix, {"AutoVJ": "1.6 fix"}, {})
    assert set(rc.available_updates(second, {"AutoVJ": "1.6 fix"}, {})) == {"AutoVJ"}


def test_renamed_companions_keep_existing_product_keys():
    latest = rc.published_versions([release(
        "v1.6", "EasyRealityLibrary_1.6.exe", "EasyRealitySend_1.6.exe")])
    assert set(latest) == {"ERLIB", "ERSND"}


def test_published_assets_are_independent_by_product():
    latest = rc.published_versions([
        release("v1.6", "EasyRealityAutoVJ_1.6.zip", "EasyRealityCue_1.3正式版.zip",
                "Easy Reality Library_1.5fix2.exe", "EasyReality_音频发送端_1.0.exe",
                "EasyReality_Tools_1.5fix2.zip"),
        release("v1.7", "EasyRealityAutoVJ_1.7.zip", prerelease=True),
        release("v1.8", "EasyRealityAutoVJ_1.8.zip", draft=True),
        release("v1.9", "EasyRealityAutoVJ_1.9-beta.zip", "ERSND.exe"),
        release("v2.0rc1", "AutoVJ_2.0.zip"), release("v2.0"),
        release("v1.5", "AutoVJ_1.5.zip")])
    assert set(latest) == set(rc.PRODUCTS)
    assert latest["ERSND"].version == "1.0"
    assert latest["AutoVJ"].page == rc.HOME + "/releases/tag/v1.6"
    installed = {"AutoVJ": "1.5 fix2", "ERSND": None, "Cue": "1.3 正式版"}
    assert set(rc.available_updates(latest, installed, {})) == {"AutoVJ"}
    assert not rc.available_updates(latest, installed, {"AutoVJ": "v1.6"})
    assert rc.available_updates(latest, installed, {"AutoVJ": "1.5"})


def test_draft_url_escapes_input_and_long_feedback_is_not_truncated():
    body = "中文+ & # hello?\nsecond line"
    url, complete = rc.issue_url("Bug", body)
    assert complete
    assert parse_qs(urlsplit(url).query) == {"title": ["[Bug] 中文+ & # hello?"], "body": [body]}
    url, complete = rc.issue_url("Bug", "长" * 1024)
    assert not complete and "body" not in parse_qs(urlsplit(url).query)
    with pytest.raises(ValueError):
        rc.issue_url("Bug", " ")


@pytest.fixture
def center(qtbot, monkeypatch):
    window = QWidget()
    qtbot.addWidget(window)
    window.cfg = SimpleNamespace(data={}, request_save=Mock())
    window.engine = SimpleNamespace(running=False)
    monkeypatch.setattr(rc, "APP_VERSION", "1.5 fix2")
    monkeypatch.setattr(rc.ReleaseCenter, "_offline", staticmethod(lambda: True))
    return rc.install(window, QMenu(window))


@pytest.mark.gui
def test_skipped_manual_check_and_offline(center):
    assert not center.startup.isActive()
    center.auto.setChecked(False)
    assert center.settings["auto"] is False
    center.auto.setChecked(True)
    center.check()
    assert center.network is None and center.dialog is None
    center._result(rc.published_versions([release("v1.6", "AutoVJ_1.6.zip")]), "")
    assert center.dialog.isVisible() and not center.dialog.isModal()
    skip = next(b for b in center.dialog.findChildren(QPushButton) if b.text() == rc.T("跳过此版本"))
    skip.click()
    assert center.skipped == {"AutoVJ": "1.6"}
    center.dialog.close()
    latest = rc.published_versions([release("v1.6", "AutoVJ_1.6.zip")])
    center._result(latest, "")
    assert not center.dialog.isVisible()
    center.manual = True
    center.window.engine.running = True
    center._result(latest, "")
    assert center.timer.isActive() and not center.dialog.isVisible()
    center.window.engine.running = False
    center._show_pending()
    assert center.dialog.isVisible()
    center.check(manual=True)
    assert center.network is None


@pytest.mark.gui
def test_feedback_only_opens_after_confirmation_and_keeps_text(center, monkeypatch):
    browser = Mock(return_value=False)
    monkeypatch.setattr(rc.QDesktopServices, "openUrl", browser)
    center.report.trigger()
    dlg = center.feedback
    assert not dlg.open_button.isEnabled()
    dlg.content.setPlainText("曲目 A\nline & #2")
    browser.assert_not_called()
    dlg.open_button.click()
    browser.assert_called_once()
    assert dlg.content.toPlainText() == "曲目 A\nline & #2"
    query = parse_qs(urlsplit(bytes(browser.call_args.args[0].toEncoded()).decode()).query)
    assert set(query) == {"title", "body"}
    assert query["body"][0] == dlg.content.toPlainText()
    assert dlg.notice.text() == rc.T("无法打开浏览器，请检查默认浏览器设置。")
    browser.return_value = True
    dlg.open_button.click()
    assert dlg.notice.text() == rc.T("已请求打开浏览器，尚未提交。")


ATOM_FEED = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <updated>2026-12-20T00:00:00Z</updated>
    <link rel="alternate" type="text/html" href="https://github.com/mapotofu25/EasyRealityAutoVJ/releases/tag/v2.0"/>
    <title>AutoVJ 2.0</title>
    <content type="html">&lt;p&gt;notes for v2&lt;/p&gt;</content>
  </entry>
  <entry>
    <updated>2026-12-19T00:00:00Z</updated>
    <link rel="alternate" type="text/html" href="https://github.com/mapotofu25/EasyRealityAutoVJ/releases/tag/v1.9-rc1"/>
    <title>RC</title>
  </entry>
</feed>
"""
ASSET_PAGE = (b'<a href="/mapotofu25/EasyRealityAutoVJ/releases/download/v2.0/'
              b'EasyRealityAutoVJ_2.0.zip"><span>EasyRealityAutoVJ_2.0.zip</span></a>')


def _mock_reply(status=rc.QNetworkReply.NoError, data=b""):
    reply = Mock()
    reply.error.return_value = status
    reply.readAll.return_value = data
    return reply


@pytest.mark.gui
def test_atom_and_asset_flow_and_coalescing(center, monkeypatch):
    center.network = Mock()
    center.network.get.side_effect = [_mock_reply(data=ATOM_FEED),
                                       _mock_reply(data=ASSET_PAGE)]
    monkeypatch.setattr(center, "_offline", lambda: False)
    center.check()
    center.check(manual=True)
    assert center.network.get.call_count == 1
    request = center.network.get.call_args.args[0]
    assert request.url().toString() == rc.ATOM
    assert request.transferTimeout() == rc.REQUEST_TIMEOUT
    assert center.dialog is None
    center._finished_atom()
    assert center.network.get.call_count == 2
    asset_request = center.network.get.call_args.args[0]
    assert asset_request.url().toString() == rc.EXPANDED_ASSETS + "v2.0"
    center._finished_assets()
    assert center.reply is None and center.dialog.isVisible()
    assert center.dialog.windowTitle() == rc.T("发现新版本")


@pytest.mark.gui
@pytest.mark.parametrize("atom_reply,asset_page,title", [
    (_mock_reply(rc.QNetworkReply.TimeoutError), None, "版本信息"),
    (_mock_reply(data=b"not-xml"), None, "版本信息"),
    (_mock_reply(data=ATOM_FEED), b"<html>no links</html>", "版本信息"),
])
def test_update_source_errors_show_version_info(center, monkeypatch, atom_reply, asset_page, title):
    center.network = Mock()
    replies = [atom_reply] + ([_mock_reply(data=asset_page)] if asset_page else [])
    center.network.get.side_effect = replies
    monkeypatch.setattr(center, "_offline", lambda: False)
    center.check(manual=True)
    center._finished_atom()
    if asset_page is not None:
        center._finished_assets()
    assert center.reply is None and center.dialog.isVisible()
    assert center.dialog.windowTitle() == rc.T(title)


def test_atom_and_asset_parsers_ignore_prereleases():
    rows = rc.parse_atom_feed(ATOM_FEED)
    assert [r["tag_name"] for r in rows] == ["v2.0", "v1.9-rc1"]
    assert rows[0]["body"] == "notes for v2"
    latest = rc.published_versions([dict(rows[0], assets=rc.parse_asset_page(ASSET_PAGE))])
    assert set(latest) == {"AutoVJ"} and latest["AutoVJ"].version == "2.0"


def test_companion_versions_detected_only_from_reliable_local_metadata(tmp_path):
    cue = tmp_path / "EasyRealityCue"
    cue.mkdir()
    (cue / "使用说明.txt").write_text("版本 1.3 正式版\n", encoding="utf-8")
    (tmp_path / "EasyRealitySend.exe").write_bytes(b"")
    (tmp_path / "version.json").write_text(json.dumps({"ERSND": "1.6 测试版"}), encoding="utf-8")
    found = rc.detect_companion_versions(tmp_path)
    assert found == {"Cue": "1.3 正式版", "ERSND": "1.6 测试版"}


@pytest.mark.gui
def test_about_hosts_actions_and_modal_children(center, qtbot):
    from ui_widgets import AboutDialog
    import i18n
    previous = i18n.lang()
    menu = center.window.findChild(QMenu)
    assert menu is not None and not menu.actions()
    about = center.window._about_dialog = AboutDialog(center.window)
    try:
        for language in ("zh", "en"):
            i18n.set_lang(language)
            about.setModal(True)
            about.show()
            buttons = [b for b in about.findChildren(QPushButton) if b.isVisible()]
            auto = next(c for c in about.findChildren(rc.QCheckBox)
                        if c.text() == rc.T("启动时检查更新"))
            auto.click()
            assert center.settings["auto"] == auto.isChecked()
            next(b for b in buttons if b.text() == rc.T("检查更新")).click()
            assert center.dialog.isVisible() and center.dialog.parentWidget() is about
            center.dialog.close()
            next(b for b in buttons if b.text() == rc.T("问题与建议反馈")).click()
            assert center.feedback.isVisible() and center.feedback.parentWidget() is about
            assert center.feedback.windowTitle() == rc.T("问题与建议反馈")
            center.feedback.close()
            about.close()
    finally:
        i18n.set_lang(previous)


@pytest.mark.gui
def test_optional_diagnostics_preview_local_only(center, monkeypatch, tmp_path):
    browser = Mock(return_value=True)
    clipboard = Mock()
    monkeypatch.setattr(rc.QDesktopServices, "openUrl", browser)
    monkeypatch.setattr(rc.QGuiApplication, "clipboard", lambda: clipboard)
    monkeypatch.setattr(rc, "data_root", lambda: tmp_path)
    monkeypatch.setattr(rc, "runtime_root", lambda: tmp_path)
    folder = tmp_path / "logs"
    folder.mkdir()
    (folder / "error.log").write_text(
        "RuntimeError path=C:/Users/Alice/private.mp4 token=NotPublic 192.168.1.3", encoding="utf8")
    (folder / "unknown.log").write_text("MemoryError", encoding="utf8")
    (tmp_path / "config.json").write_text("TypeError", encoding="utf8")
    center.report.trigger()
    dlg = center.feedback
    dlg.content.setPlainText("Example draft")
    assert not dlg.environment.isChecked() and not dlg.logs.isChecked()
    assert not dlg.preview.isVisible()
    dlg.environment.click()
    assert "AutoVJ" in dlg.preview.toPlainText() and "error.log" not in dlg.preview.toPlainText()
    dlg.logs.click()
    extra = dlg.preview.toPlainText()
    assert "RuntimeError" in extra and "error.log" in extra
    assert not any(x in extra for x in ("Alice", "private", "NotPublic", "192.168", "MemoryError", "TypeError"))
    browser.assert_not_called()
    clipboard.setText.assert_not_called()
    dlg.copy_button.click()
    clipboard.setText.assert_called_once_with("Example draft\n\n" + extra)
    browser.assert_not_called()
    dlg.open_button.click()
    url = browser.call_args.args[0].toString()
    assert url.startswith(rc.HOME + "/issues/new?")
    assert set(parse_qs(urlsplit(url).query)) == {"title"}
    assert "RuntimeError" not in url and "AutoVJ 1.5" not in url
    dlg.close()
    center.report.trigger()
    assert not dlg.logs.isChecked() and not dlg.environment.isChecked()
    assert not dlg.preview.toPlainText() and dlg.content.toPlainText() == "Example draft"
