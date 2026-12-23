"""操作バー・設定ダイアログ・OBS 連携ガイド・サンプル表示・エラー整形のテスト。"""
import os
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import bkdata as b  # noqa: E402
import i18n  # noqa: E402
import jiggy_display as jd  # noqa: E402
from hackinfo import HackInfo  # noqa: E402


class _FakeReader:
    def __init__(self, attached=False, state=None, mode=""):
        self.attached, self.state, self.mode = attached, state, mode
        self.exe = None
        self.hint = ""
        self.port = 55355

    def attach(self):
        return self.attached

    def read_state(self):
        return self.state

    def close(self):
        pass


class _FakeWatcher:
    game_dir = None

    def poll(self):
        return HackInfo("", set())


@pytest.fixture
def display(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(jd, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(jd, "ERROR_LOG", tmp_path / "error.log")
    monkeypatch.setattr(jd, "LAYOUT_CACHE", tmp_path / "layout.json")
    monkeypatch.setattr(jd, "EXTRACTED_ICON_DIR", tmp_path / "extracted_icons")
    i18n.set_lang("ja")
    w = jd.Display()
    w.timer.stop()
    w.reader, w.recomp, w.pj64, w.hack_watcher = _FakeReader(), _FakeReader(), _FakeReader(), _FakeWatcher()
    w.retroarch = _FakeReader()
    yield w
    w.close()
    w.deleteLater()
    app.processEvents()


def test_sample_mode_and_auto_disable_on_live_connect(display):
    assert not display.sample_mode
    display.toggle_sample(True)
    assert display.sample_mode
    st = display.display_state()
    assert st is not None and st.source == "sample"
    assert display.state is None  # 実ゲーム状態は汚さない
    # OBS 出力は原寸のまま（ツールバーは含まない）
    img = display.render_overlay()
    assert img.size() == display.content_size()

    # 実ゲームに接続できた瞬間に自動でサンプル解除
    live = b.sample_state()
    live.source = "pj64"
    display.pj64 = _FakeReader(True, live, "TestHack")
    display.poll()
    assert not display.sample_mode
    assert display.state is not None and display.state.source == "pj64"


def test_settings_dialog_realtime_sync_and_batch_stages(display):
    display.open_settings()
    dlg = display._settings_dlg
    assert dlg is not None and dlg.isVisible()

    # レイアウト・拡大率・背景濃さの変更が即時反映される
    dlg.rb_layout["vtuber"].setChecked(True)
    assert display.layout_mode() == "vtuber"

    dlg.slider_zoom.setValue(140)
    assert display.zoom() == pytest.approx(1.4)
    assert dlg.spin_zoom.value() == 140

    dlg.slider_opacity.setValue(50)
    assert display.settings["bg_opacity"] == 50

    # ステージの連続オン/オフと一括操作（ダイアログは閉じない）
    dlg._stage_checks[1].setChecked(False)
    dlg._stage_checks[2].setChecked(False)
    assert 1 not in display.rows() and 2 not in display.rows()
    assert dlg.isVisible()

    dlg.btn_hide_all.click()
    assert display.rows() == []
    dlg.btn_show_all.click()
    assert len(display.rows()) == 11
    dlg.btn_reset_auto.click()
    assert len(display.rows()) == 11

    # 言語切り替え（ja -> en）
    en_idx = dlg.cmb_lang.findData("en")
    dlg.cmb_lang.setCurrentIndex(en_idx)
    assert i18n.current() == "en"
    assert dlg.windowTitle() == i18n.t("settings_title")
    # プロファイル名も英語に変わる
    assert any("Banjo-Kazooie" in label for _, label in display.available_profiles())


def test_settings_dialog_selection_states_and_text_size(display):
    import ui_dialogs

    display.open_settings()
    dlg = display._settings_dlg

    # 濃さのプリセットは今の値だけが選択中。同じものを押し直しても外れない
    presets = dlg._op_presets
    assert list(presets) == [0, 25, 50, 75, 100]
    presets[50].click()
    assert [p for p, b in presets.items() if b.isChecked()] == [50]
    presets[50].click()
    assert presets[50].isChecked()
    presets[75].click()
    assert display.settings["bg_opacity"] == 75
    dlg.slider_opacity.setValue(30)
    assert not any(b.isChecked() for b in presets.values())

    # 表示中の数
    assert dlg.lbl_stage_count.text() == i18n.t("stages_count", shown=11, total=11)
    dlg._stage_checks[1].setChecked(False)
    assert dlg.lbl_stage_count.text() == i18n.t("stages_count", shown=10, total=11)

    # Ctrl+＋ / Ctrl+− / Ctrl+0 で設定画面の文字の大きさが変わり、保存される
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    ctrl = Qt.KeyboardModifier.ControlModifier
    assert ui_dialogs._ui_font_px(display) == ui_dialogs.UI_FONT_DEFAULT
    QTest.keyClick(dlg, Qt.Key.Key_Plus, ctrl)
    QTest.keyClick(dlg, Qt.Key.Key_Semicolon, ctrl)  # 日本語配列の「＋」のキー
    assert display.settings["ui_font_px"] == ui_dialogs.UI_FONT_DEFAULT + 2
    assert f"font-size: {ui_dialogs.UI_FONT_DEFAULT + 2}px" in dlg.styleSheet()
    QTest.keyClick(dlg, Qt.Key.Key_Minus, ctrl)
    assert display.settings["ui_font_px"] == ui_dialogs.UI_FONT_DEFAULT + 1
    display._flush_settings()
    assert jd.load_settings()["ui_font_px"] == ui_dialogs.UI_FONT_DEFAULT + 1
    QTest.keyClick(dlg, Qt.Key.Key_0, ctrl)
    assert display.settings["ui_font_px"] == ui_dialogs.UI_FONT_DEFAULT
    display.settings["ui_font_px"] = 99
    assert ui_dialogs._ui_font_px(display) == ui_dialogs.UI_FONT_MAX
    assert pathlib.Path(ui_dialogs._check_png_path()).is_file()

    # フォーカスの無いスライダーの上でホイールを回しても値は変わらない（ページのスクロールに回る）
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent

    dlg.tabs.setCurrentIndex(0)
    dlg.slider_zoom.clearFocus()
    before = display.zoom()
    pos = QPointF(dlg.slider_zoom.rect().center())
    ev = QWheelEvent(pos, QPointF(dlg.slider_zoom.mapToGlobal(pos.toPoint())), QPoint(0, 0), QPoint(0, 120),
                     Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(dlg.slider_zoom, ev)
    assert display.zoom() == before


def test_obs_guide_dialog_tracks_dimensions_and_sample(display):
    display.open_obs_guide()
    obs = display._obs_dlg
    assert obs is not None and obs.isVisible()

    sz1 = display.content_size()
    assert obs.lbl_w_val.text() == str(sz1.width())
    assert obs.lbl_h_val.text() == str(sz1.height())
    assert obs.edit_html.text().endswith("overlay.html")

    display.choose_layout("tall")
    sz2 = display.content_size()
    assert obs.lbl_w_val.text() == str(sz2.width())
    assert obs.lbl_h_val.text() == str(sz2.height())

    obs.btn_sample.click()
    assert display.sample_mode is True
    obs.btn_sample.click()
    assert display.sample_mode is False


def test_preview_scales_down_but_obs_output_stays_full_size(display, monkeypatch):
    class _SmallScreen:
        def availableGeometry(self):
            return QRect(0, 0, 800, 600)

    monkeypatch.setattr(display, "screen", lambda: _SmallScreen())
    display.choose_layout("tall")
    display.set_zoom(2.0)
    full = display.content_size()
    assert full.height() > 600
    assert display._preview_scale < 1.0
    assert display.height() <= 600
    assert display.render_overlay().size() == full


def test_friendly_error_and_hack_label():
    i18n.set_lang("ja")
    assert "管理者権限" in i18n.friendly_error(OSError("プロセスを開けない（エラー 5）"))
    assert "Lighthouse.pdb" in i18n.friendly_error(OSError("PDB の読み込みに失敗（debug/Lighthouse.pdb）"))
    assert i18n.friendly_error(OSError("custom error")) == "custom error"
    assert i18n.format_hack_label("pj64:BK4") == "LUNA's Project64 — BK4"
    assert i18n.format_hack_label("recomp:nostalgia") == "Banjo Recompiled — nostalgia"
    assert i18n.format_hack_label("cheato") == "Lighthouse — cheato"

    i18n.set_lang("en")
    assert "administrator" in i18n.friendly_error(OSError("プロセスを開けない（エラー 5）")).lower()
    assert "Lighthouse.pdb" in i18n.friendly_error(OSError("PDB の読み込みに失敗"))


def test_all_six_languages_complete_and_os_detection(display):
    assert i18n.LANGS == ("en", "ja", "fr", "es", "pt", "de")
    en_keys = set(i18n.STRINGS["en"])
    for code in i18n.LANGS:
        assert set(i18n.STRINGS[code]) == en_keys, f"Missing or extra keys in {code}"
        i18n.set_lang(code)
        assert i18n.t("obs_server_ok", port=47823)
        assert i18n.t("lbl_obs_size", w=849, h=540)
        assert i18n.t("dlg_port_in_use_body", port=47823)
        assert i18n.friendly_error(OSError("プロセスを開けない（エラー 5）")) != "プロセスを開けない（エラー 5）"

    # Windows LANGID からの自動判定（カナダ英/仏を含む）＋非対応言語は英語へフォールバック
    cases = [
        (0x1009, "en"),  # en-CA
        (0x0409, "en"),  # en-US
        (0x0C0C, "fr"),  # fr-CA (Quebec)
        (0x040C, "fr"),  # fr-FR
        (0x0411, "ja"),  # ja-JP
        (0x080A, "es"),  # es-MX
        (0x0C0A, "es"),  # es-ES
        (0x0416, "pt"),  # pt-BR
        (0x0407, "de"),  # de-DE
        (0x0412, "en"),  # ko-KR -> fallback to English
        (0x0419, "en"),  # ru-RU -> fallback to English
    ]
    for lid, expected in cases:
        assert i18n.detect_lang_from_id(lid) == expected

    display.open_settings()
    display.open_obs_guide()
    for code in i18n.LANGS:
        display.choose_lang(code)
        assert i18n.current() == code
        assert display._settings_dlg.cmb_lang.currentData() == code


def test_bulk_stage_change_can_be_undone_step_by_step(display):
    display.open_settings()
    dlg = display._settings_dlg
    assert not dlg.btn_undo_levels.isEnabled()
    dlg._stage_checks[3].setChecked(False)
    custom = display.rows()
    dlg.btn_hide_all.click()
    dlg.btn_reset_auto.click()  # 隠したのを直そうとして、続けて「自動」を押した場合
    assert len(display.rows()) == 11 and dlg.btn_undo_levels.isEnabled()
    dlg.btn_undo_levels.click()
    assert display.rows() == []
    dlg.btn_undo_levels.click()
    assert display.rows() == custom and not dlg.btn_undo_levels.isEnabled()
    assert jd.load_settings()["hacks"] == {"": {"show": [], "hide": [3]}}


def test_undo_does_not_touch_other_hacks(display, monkeypatch):
    display.settings["hacks"] = {"a": {"show": [], "hide": [1]}, "b": {"show": [], "hide": [2]}}
    monkeypatch.setattr(display, "hack_key", lambda: "a")
    display.set_all_levels(False)
    monkeypatch.setattr(display, "hack_key", lambda: "b")
    assert not display.can_undo_levels()
    display.undo_levels()
    assert display.settings["hacks"]["b"] == {"show": [], "hide": [2]}
    monkeypatch.setattr(display, "hack_key", lambda: "a")
    display.undo_levels()
    assert display.settings["hacks"] == {"a": {"show": [], "hide": [1]}, "b": {"show": [], "hide": [2]}}


def test_save_failure_is_shown_and_retry_recovers(display, tmp_path, monkeypatch):
    good = jd.SETTINGS_FILE
    display.show()
    display.open_settings()
    dlg = display._settings_dlg
    monkeypatch.setattr(jd, "SETTINGS_FILE", tmp_path / "missing" / "settings.json")
    display.choose_layout("tall")
    assert display.save_failed and display.layout_mode() == "tall"  # 変更そのものは生きている
    assert dlg.save_err_frame.isVisible() and display._btn_save_err.isVisible()
    dlg.btn_save_retry.click()
    assert dlg.save_err_frame.isVisible()
    monkeypatch.setattr(jd, "SETTINGS_FILE", good)
    dlg._retry_save()
    assert not display.save_failed
    assert not dlg.save_err_frame.isVisible() and not display._btn_save_err.isVisible()
    assert jd.load_settings()["layout"] == "tall"


def test_settings_window_opens_beside_main_window():
    from ui_dialogs import beside_pos

    avail = QRect(0, 0, 1920, 1040)
    p = beside_pos(QRect(100, 200, 480, 740), 560, 770, avail)
    assert (p.x(), p.y()) == (588, 200)  # 右
    p = beside_pos(QRect(1300, 600, 480, 400), 560, 770, avail)
    assert (p.x(), p.y()) == (732, 270)  # 左。下は画面に収める
    p = beside_pos(QRect(300, 0, 1500, 900), 560, 770, avail)
    assert p.x() == 0  # どちらにも入らなければ、広い側の端
    p = beside_pos(QRect(2020, 100, 480, 740), 560, 770, QRect(1920, 0, 1920, 1040))
    assert p.x() == 2508  # 2枚目の画面


def test_settings_window_keeps_the_place_the_user_chose(display):
    display.show()
    display.open_settings()
    dlg = display._settings_dlg
    dlg.move(dlg.x() + 40, dlg.y() + 30)
    pos = dlg.pos()
    dlg.close()
    display.open_settings()
    assert dlg.pos() == pos


def test_texts_fit_in_every_language_and_text_size(display, monkeypatch):
    from PySide6.QtWidgets import QPushButton

    import ui_dialogs

    class _Screen:  # 試験用の仮想画面は 800px しかなく、窓が広がりきれないため
        def availableGeometry(self):
            return QRect(0, 0, 1920, 1040)

    for cls in (ui_dialogs.SettingsDialog, ui_dialogs.ObsGuideDialog):
        monkeypatch.setattr(cls, "screen", lambda self: _Screen())
    app = QApplication.instance()
    for px in (13, 20):
        display.settings["ui_font_px"] = px
        for code in i18n.LANGS:
            for dlg in (display._settings_dlg, display._obs_dlg):
                if dlg is not None:
                    dlg.close()
            display._settings_dlg = display._obs_dlg = None
            display.choose_lang(code)
            display.open_settings()
            display.open_obs_guide()
            dlg = display._settings_dlg
            assert dlg.edit_game_dir.cursorPosition() == 0
            for page in [*range(dlg.tabs.count()), None]:
                if page is not None:
                    dlg.tabs.setCurrentIndex(page)
                app.processEvents()
                for btn in (dlg if page is not None else display._obs_dlg).findChildren(QPushButton):
                    if btn.isVisible():
                        need = btn.sizeHint()
                        assert btn.width() >= need.width() and btn.height() >= need.height(), (px, code, btn.text())


@pytest.fixture
def big_screen(monkeypatch):
    """試験用の仮想画面は 800px しかなく、窓が広がりきれないため、1920×1040 とみなす。"""
    import ui_dialogs

    class _Screen:
        def availableGeometry(self):
            return QRect(0, 0, 1920, 1040)

    for cls in (jd.Display, ui_dialogs.SettingsDialog, ui_dialogs.ObsGuideDialog):
        monkeypatch.setattr(cls, "screen", lambda self: _Screen())


def test_obs_size_notice_until_both_numbers_are_copied(display):
    display.open_settings()
    display.open_obs_guide()
    dlg, obs = display._settings_dlg, display._obs_dlg

    def noticed():
        return dlg.size_note.currentWidget() is dlg.lbl_obs_changed

    clip = QApplication.clipboard()
    assert not noticed()
    y = dlg.lbl_opacity.mapTo(dlg, dlg.lbl_opacity.rect().topLeft()).y()
    display.set_zoom(1.3)
    QApplication.processEvents()
    assert noticed()
    assert dlg.lbl_opacity.mapTo(dlg, dlg.lbl_opacity.rect().topLeft()).y() == y  # 下がずれない
    display.set_zoom(1.0)
    assert not noticed()  # 元の大きさに戻せば、促さない
    display.set_zoom(1.3)
    dlg.btn_copy_w.click()
    assert clip.text() == str(display.content_size().width()) and noticed()
    dlg.btn_copy_h.click()
    assert clip.text() == str(display.content_size().height()) and not noticed()
    display.choose_layout("tall")
    assert noticed()
    obs.btn_copy_w.click()  # OBS ガイドでコピーしても同じ
    obs.btn_copy_h.click()
    assert not noticed()
    assert "_obs_ref" not in display.settings and "obs_ref" not in display.settings


def test_obs_size_notice_ignores_game_connection_but_keeps_pending(display, monkeypatch):
    monkeypatch.setattr(display, "level_name", lambda level: f"L{level}")
    display._obs_ref = [display.content_size().width(), display.content_size().height()]
    live = b.sample_state()
    live.source = "pj64"
    before = display.content_size()
    display.pj64 = _FakeReader(True, live, "Hack")
    display.poll()
    assert display.content_size() != before and not display.obs_size_changed()
    display.toggle_sample(True)
    assert not display.obs_size_changed()
    display.toggle_sample(False)
    display.set_zoom(1.5)
    display.pj64 = _FakeReader(False, None, "")
    display.poll()
    assert display.obs_size_changed()  # まだ写していない変更は、切断しても残る


def test_autosave_note_never_contradicts_a_save_failure(display, tmp_path, monkeypatch):
    display.open_settings()
    dlg = display._settings_dlg
    good = jd.SETTINGS_FILE
    assert dlg.lbl_autosave.isVisible() and dlg.lbl_autosave.text() == i18n.t("autosave_note")
    monkeypatch.setattr(jd, "SETTINGS_FILE", tmp_path / "missing" / "settings.json")
    display.choose_layout("tall")
    assert not dlg.lbl_autosave.isVisible() and dlg.save_err_frame.isVisible()
    monkeypatch.setattr(jd, "SETTINGS_FILE", good)
    display._save_now()
    assert dlg.lbl_autosave.isVisible() and not dlg.save_err_frame.isVisible()


def test_missing_custom_image_is_named_in_the_icon_list(display, tmp_path):
    from PySide6.QtGui import QColor, QImage

    img = QImage(32, 32, QImage.Format.Format_ARGB32)
    img.fill(QColor("#00ffaa"))
    png = tmp_path / "note.png"
    assert img.save(str(png), "PNG")
    display.set_custom_icon("note", str(png))
    display.open_settings()
    src, reset = display._settings_dlg._icon_rows["note"][2], display._settings_dlg._icon_rows["note"][4]
    assert src.text() == "note.png" and not src.property("warn")
    png.unlink()
    display.reload_icons()  # 次の起動と同じ読み直し
    assert src.text() == i18n.t("icon_src_missing") and src.property("warn")
    assert src.toolTip() == str(png) and reset.isEnabled()
    assert display.custom_icons_map() == {"note": str(png)}  # 設定は消さない
    display.choose_icon_mode("builtin")
    assert src.text() == i18n.t("icon_src_builtin") and not src.property("warn")
    display.choose_icon_mode("custom")
    reset.click()
    assert src.text() == i18n.t("icon_src_fallback") and not src.property("warn")


def test_keyboard_focus_ring_on_tabs(display):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QFocusEvent
    from PySide6.QtTest import QTest

    display.open_settings()
    dlg = display._settings_dlg
    dlg.activateWindow()
    QApplication.processEvents()
    bar = dlg.tabs.tabBar()
    bar.setFocus()
    assert bar.hasFocus() and not bar.keyboard_focus  # 開いた直後やクリックでは出さない
    plain = bar.grab().toImage()
    QApplication.sendEvent(bar, QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.TabFocusReason))
    ring = bar.grab().toImage()
    rect = bar.tabRect(0)
    x, y = rect.center().x(), rect.top() + 4
    assert ring.pixelColor(x, y).lightness() > 240 > plain.pixelColor(x, y).lightness()
    edge = [ring.pixelColor(x, yy) for yy in range(rect.top(), rect.top() + 3)]
    assert edge == [plain.pixelColor(x, yy) for yy in range(rect.top(), rect.top() + 3)]  # 金色の枠は残る
    QTest.keyClick(bar, Qt.Key.Key_Right)
    assert dlg.tabs.currentIndex() == 1 and bar.keyboard_focus
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(0).center())
    assert dlg.tabs.currentIndex() == 0 and not bar.keyboard_focus


def test_copy_button_width_is_fixed_and_follows_language_and_size(display, big_screen):
    import ui_dialogs

    display.open_settings()
    display.open_obs_guide()
    dlg, obs = display._settings_dlg, display._obs_dlg
    app = QApplication.instance()
    seen = set()
    for px in (13, 20):
        ui_dialogs._step_text_size(display, px - ui_dialogs._ui_font_px(display))
        for code in i18n.LANGS:
            display.choose_lang(code)
            app.processEvents()
            for btn in (dlg.btn_copy_w, dlg.btn_copy_h, obs.btn_copy_html, obs.btn_copy_w):
                btn._flash.stop()
                btn.retranslate()
                app.processEvents()
                width = btn.width()
                btn.click()
                app.processEvents()
                assert btn.text() == i18n.t("btn_copied")
                assert btn.width() == width, (px, code)
                display._sync_dialogs()
                assert btn.text() == i18n.t("btn_copied")  # 表示の更新で、すぐ消えない
                btn._flash.stop()
                btn.retranslate()
            seen.add((px, obs.btn_copy_w.sizeHint().width()))
    assert len(seen) > 2


def test_text_size_buttons_and_limits(display):
    import ui_dialogs

    display.open_settings()
    dlg = display._settings_dlg
    dlg.activateWindow()
    QApplication.processEvents()
    small, default, large = dlg.btn_text_smaller, dlg.btn_text_default, dlg.btn_text_larger
    assert default.isChecked() and small.isEnabled() and large.isEnabled()
    default.click()
    assert default.isChecked()  # 標準のまま押しても、選択中の見た目は外れない
    large.setFocus()
    for _ in range(20):
        large.click()
    assert display.settings["ui_font_px"] == ui_dialogs.UI_FONT_MAX
    assert not large.isEnabled() and small.isEnabled() and not default.isChecked()
    assert small.hasFocus()  # 押せなくなっても、フォーカスは隣に残る
    for _ in range(20):
        small.click()
    assert display.settings["ui_font_px"] == ui_dialogs.UI_FONT_MIN
    assert not small.isEnabled() and large.isEnabled()
    default.click()
    assert display.settings["ui_font_px"] == ui_dialogs.UI_FONT_DEFAULT and default.isChecked()


def test_text_size_button_stays_under_the_pointer(display, big_screen):
    from PySide6.QtCore import QPoint

    display.show()
    display.move(20, 50)
    display.open_settings()
    dlg = display._settings_dlg
    app = QApplication.instance()
    app.processEvents()
    btn = dlg.btn_text_larger
    pointer = btn.mapToGlobal(btn.rect().center())
    for _ in range(7):
        assert QRect(btn.mapToGlobal(QPoint(0, 0)), btn.size()).contains(pointer)
        btn.click()
        for _ in range(4):
            app.processEvents()


def test_growing_window_stays_on_the_same_side(display, big_screen):
    display.show()
    display.move(400, 50)
    display.open_settings()
    dlg = display._settings_dlg
    assert dlg.x() > display.x()
    dlg.move(1920 - dlg.width(), dlg.y())
    dlg._auto_pos = dlg.pos()
    width = dlg.width()
    for _ in range(7):
        dlg.btn_text_larger.click()
    assert dlg.width() > width
    assert dlg.x() > display.x() and dlg.x() + dlg.width() <= 1920


def test_display_tab_needs_no_scroll_at_default_text_size(display, big_screen):
    for code in i18n.LANGS:
        display.choose_lang(code)
        display.open_settings()
        display.set_zoom(1.2 if display.zoom() == 1.0 else 1.0)
        QApplication.processEvents()
        area = display._settings_dlg.tabs.widget(0)
        assert area.verticalScrollBar().maximum() == 0, code
        assert area.horizontalScrollBar().maximum() == 0, code


def test_context_menu_marks_current_size_and_opacity(display):
    display.open_settings()

    def sub(title):
        menu = display._build_context_menu()
        acts = next(a.menu() for a in menu.actions() if a.menu() and a.text() == title()).actions()
        return menu, [(a.text(), a.isChecked()) for a in acts]

    def size_title():
        s = display.content_size()
        return i18n.t("menu_zoom", pct=round(display.zoom() * 100), w=s.width(), h=s.height())

    display.set_zoom(1.25)
    menu, items = sub(size_title)
    assert [text for text, on in items if on] == ["125%"]
    menu.deleteLater()
    display.set_zoom(1.1)
    menu, items = sub(size_title)
    assert not any(on for _, on in items)
    menu.deleteLater()

    display.choose_opacity(25)
    menu, items = sub(lambda: i18n.t("menu_opacity", pct=25))
    assert [text for text, on in items if on] == ["25%"]
    assert [text for text, _ in items] == [b.text() for b in display._settings_dlg._op_presets.values()]
    menu.deleteLater()


def test_port_in_use_box_names_the_actions(display):
    for code in i18n.LANGS:
        i18n.set_lang(code)
        box, go = jd.port_in_use_box(display, 47823)
        assert go.text() == i18n.t("btn_continue_window")
        assert box.defaultButton() is not go and box.escapeButton() is not go
        assert box.defaultButton().text() == i18n.t("menu_quit")
        box.deleteLater()


def test_icon_three_modes_and_settings_tab(display, tmp_path):
    from PySide6.QtGui import QColor, QImage
    import icon_extract
    from tests.test_icon_extract import _make_fake_o2r

    # 1. 既定は builtin で 8 種＋_dim すべて揃う
    assert display.icon_mode() == "builtin"
    assert not display.has_extracted_icons()
    for name in icon_extract.ICON_NAMES:
        assert name in display.icons and (name + "_dim") in display.icons
    builtin_jiggy = display.icons["jiggy"].toImage()

    # 2. 設定ダイアログの「アイコン」タブが開き、バージョンも表示される
    display.open_settings()
    dlg = display._settings_dlg
    assert dlg.tabs.count() == 4
    assert dlg.rb_icon_mode["builtin"].isChecked()
    assert jd.APP_VERSION in dlg.lbl_version.text()

    # 3. bk.o2r からローカル抽出すると自動で rom モードへ切り替わる
    fake_o2r = tmp_path / "bk.o2r"
    _make_fake_o2r(fake_o2r)
    res = display.extract_game_icons_from(fake_o2r)
    assert res.source_kind == "o2r"
    assert display.icon_mode() == "rom"
    assert display.has_extracted_icons()
    assert dlg.rb_icon_mode["rom"].isChecked()
    assert display.icons["jiggy"].toImage() != builtin_jiggy

    # 4. カスタム画像を 1 枚設定すると自動で custom モードになり、他は builtin フォールバック
    custom_png = tmp_path / "my_note.png"
    img = QImage(32, 32, QImage.Format.Format_ARGB32)
    img.fill(QColor("#00ffaa"))
    assert img.save(str(custom_png), "PNG")

    display.set_custom_icon("note", str(custom_png))
    assert display.icon_mode() == "custom"
    assert dlg.rb_icon_mode["custom"].isChecked()
    assert display.custom_icons_map()["note"] == str(custom_png)
    # 未設定の jiggy は builtin と同じ絵へフォールバックする
    assert display.icons["jiggy"].toImage() == builtin_jiggy

    # 5. カスタムのリセットとモード保存の永続化
    display.clear_custom_icons()
    assert display.custom_icons_map() == {}
    saved = jd.load_settings()
    assert saved["icon_mode"] == "custom"
    assert saved["custom_icons"] == {}

    display.choose_icon_mode("builtin")
    assert jd.load_settings()["icon_mode"] == "builtin"


def test_async_overlay_server_http11_and_fast_image_ops(display):
    import http.client
    import time
    from PySide6.QtGui import QColor, QImage
    from overlay_server import OverlayServer

    # trimmed(): 透明余白が厳密に切り落とされること
    src = QImage(32, 32, QImage.Format.Format_ARGB32)
    src.fill(QColor(0, 0, 0, 0))
    for y in range(6, 20):
        for x in range(8, 26):
            src.setPixelColor(x, y, QColor(255, 200, 40, 255))
    tr = jd.trimmed(src)
    assert (tr.width(), tr.height()) == (18, 14)

    # dimmed(): 透明部分を維持しつつ不透明部分が暗い灰色になること
    dm = jd.dimmed(src).toImage()
    assert dm.pixelColor(0, 0).alpha() == 0
    c = dm.pixelColor(12, 12)
    assert c.alpha() == 255
    assert c.red() == c.green() == c.blue()
    assert 60 <= c.red() <= 160

    # OverlayServer: publish_async + HTTP/1.1 Keep-Alive 連続取得
    srv = OverlayServer(jd.OVERLAY_HTML, port=0)
    try:
        port = srv.server_address[1]
        display.attach_server(srv)
        display.toggle_sample(True)
        deadline = time.monotonic() + 2.0
        while srv.latest() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert srv.latest() is not None

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2.0)
        for _ in range(3):
            conn.request("GET", "/overlay.png")
            resp = conn.getresponse()
            body = resp.read()
            assert resp.status == 200
            assert body[:8] == b"\x89PNG\r\n\x1a\n"
        conn.close()
    finally:
        display.server = None
        srv.stop()


def test_adaptive_polling_interval(display):
    display.timer.start(jd.POLL_MS)
    assert display.timer.interval() == jd.POLL_MS

    # 実ゲーム接続中は POLL_MS_ACTIVE (50ms) に短縮される
    live = b.sample_state()
    live.source = "pj64"
    display.pj64 = _FakeReader(True, live, "Hack")
    display.poll()
    assert display.timer.interval() == jd.POLL_MS_ACTIVE

    # 切断後は POLL_MS (100ms) に戻って省電力
    display.pj64 = _FakeReader(False, None, "")
    display.poll()
    assert display.timer.interval() == jd.POLL_MS
    display.timer.stop()


def _without_tokens(st):
    for ls in st.levels.values():
        ls.token_ids, ls.tokens = [], []
    return st


@pytest.mark.parametrize("layout", jd.LAYOUTS)
def test_counts_only_for_notes_and_tokens_with_one_complete_colour(display, monkeypatch, layout):
    drawn = []
    monkeypatch.setattr(display, "outlined_text",
                        lambda p, x, y, text, font, color="#ffffff", align_right_w=None: drawn.append((text, color)))
    display.settings["layout"] = layout
    display.settings["token_numbers"] = True  # 消した機能の設定が残っていても何も起きない
    display.sample_mode = True
    display.render_overlay()
    # どれも取った数だけ。そろったら黄色、途中は白（上の合計も同じ）
    assert ("10", jd.JIGGY_RGB) in drawn and ("7", "#ffffff") in drawn
    assert ("100", jd.JIGGY_RGB) in drawn and ("84", "#ffffff") in drawn
    assert not any("/" in text or "21–" in text for text, _ in drawn)
    head = drawn[:4]  # 上の合計（マンボトークンは、描く順がモードで違う）
    assert sorted(head) == sorted([("36", "#ffffff"), ("392", "#ffffff"), ("11", "#ffffff"), ("39", "#ffffff")])
    st = display.display_state()
    assert jd.token_label(st.levels[1]) == ("10", True) and jd.token_label(st.levels[2]) == ("7", False)
    assert st.levels[11].token_ids == [] and st.levels[6].token_ids
    assert all(ls.notes is None or ls.notes <= ls.note_limit for ls in st.levels.values())


def test_tokens_add_wide_width_only(display, monkeypatch):
    # 砦の行は名前が長いと2段になる。試験の環境は字の幅が本物と違うので、短い名前にする
    monkeypatch.setattr(display, "level_name", lambda level: f"L{level}")
    st = b.sample_state()
    st.source = "pj64"
    display.pj64 = _FakeReader(True, _without_tokens(st), "Hack")
    display.poll()
    plain = {}
    for mode in jd.LAYOUTS:
        display.choose_layout(mode)
        plain[mode] = display.content_size()
    with_tokens = b.sample_state()
    with_tokens.source = "pj64"
    display.pj64 = _FakeReader(True, with_tokens, "Hack")
    display.poll()
    for mode in jd.LAYOUTS:
        display.choose_layout(mode)
        size = display.content_size()
        assert size.height() == plain[mode].height(), mode
        assert (size.width() > plain[mode].width()) == (mode == "wide"), mode
        assert not display.render_overlay().isNull()


def test_token_icon_in_every_mode_and_honeycomb_padding(display, tmp_path):
    for mode in jd.ICON_MODES:
        assert "token" in jd.load_icons(mode=mode, extracted_dir=tmp_path)
    assert "token" in jd.ICON_NAMES
    ls = b.LevelState(level=1, honeycombs=[True])
    assert jd.honeycomb_icons(ls) == [True]
    ls.honeycomb_limit = 2
    assert jd.honeycomb_icons(ls) == [True, False]
    ls.honeycombs = []  # 割り当てが無いステージには足さない
    assert jd.honeycomb_icons(ls) == []


def test_size_does_not_move_while_notes_and_tokens_go_up(display):
    st = b.sample_state()
    st.source = "pj64"
    ids = list(range(1, 11))
    for ls in st.levels.values():
        if ls.notes is not None:
            ls.note_limit = 125
    st.levels[4].token_ids = ids
    display.pj64 = _FakeReader(True, st, "Hack")
    seen = {}
    for notes, got in ((0, 0), (9, 1), (125, 10)):
        for ls in st.levels.values():
            if ls.notes is not None:
                ls.notes = notes
        st.levels[4].tokens = [i < got for i in range(10)]
        display.poll()
        for mode in jd.LAYOUTS:
            display.choose_layout(mode)
            seen.setdefault(mode, set()).add((display.content_size().width(), display.content_size().height()))
    assert all(len(sizes) == 1 for sizes in seen.values()), seen


def test_settings_tabs_have_no_base_line(display):
    display.open_settings()
    assert not display._settings_dlg.tabs.tabBar().drawBase()
